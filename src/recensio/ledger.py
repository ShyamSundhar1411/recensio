"""The Ledger: the one object a host talks to.

    ledger = Ledger(MemoryStore())
    doc, v1 = await ledger.create_document("policy", "Policy", text, effective_from=d1)
    v2 = await ledger.ingest(doc.id, revised_text, effective_from=d2)  # diff only
    answer = await ledger.resolve(doc.id, as_of=some_date)              # in force then
    hits = await ledger.search("refund window", as_of=some_date)        # point in time

Write side: every publish or withdrawal emits ChangeSets to the sinks.
Read side: `resolve`, `search`, `corpus`, and for retrievers you already run,
`filter_for` (push a filter down), `post_filter` (filter what came back) and
`wrap` (both, plus fusion with the ledger's own channels).
"""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Literal, Mapping, Sequence

from pydantic import ValidationError

from recensio import chain
from recensio import links as linkmod
from recensio import timeline, tracing
from recensio.archive import ArchiveSink, read_archive
from recensio.changes import ChangeSet, ChangeSink, apply_all
from recensio.clock import Clock, as_clock
from recensio.dag import (
    InvalidOps,
    LedgerError,
    Materialiser,
    MergeConflict,
    apply_ops,
    descendants,
    diff_states,
    lowest_common_ancestor,
    ops_between,
    ordered,
    three_way,
)
from recensio.defaults import DEFAULTS, Defaults
from recensio.diff import set_difference
from recensio.extract import EntityExtractor, Extraction
from recensio.filters import AsOf, Filter, as_of_for, point_in_time
from recensio.graph import Edge, edges_for, supersedes_edges
from recensio.keys import key_between
from recensio.lifecycle import (
    ChangeType,
    ExpiryFallback,
    OpType,
    VersionStatus,
    check_transition,
    initial_status,
    is_draft,
    is_live,
    is_published,
    status_of,
    transition,
)
from recensio.lint import Finding, TimelineRule
from recensio.lint import lint as lint_timeline
from recensio.logging import log_extra
from recensio.model import (
    Diff,
    Document,
    Link,
    Op,
    Pin,
    Placed,
    Resolution,
    SegmentRecord,
    SegmentView,
    Slot,
    SlotChange,
    State,
    Tombstone,
    Version,
)
from recensio.plan import CacheUse, Identity, Plan, PlanContext, execute, make_plan
from recensio.plan import resolve as resolve_optimizer
from recensio.records import Record, record_id
from recensio.resolve import Choice, boundaries, choose, in_compacted_range, visible
from recensio.retention import (
    OP_BYTES,
    AlertHook,
    CompactionPlan,
    DocumentStats,
    LedgerStats,
    PurgeCounts,
    RetentionPolicy,
    SquashItem,
    StorageAlert,
    StorageThresholds,
)
from recensio.retrieval.channels import Context, Searchable, to_hit
from recensio.retrieval.corpus import DEFAULT_WINDOWS, Corpus
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import Pipeline, PointInTime, external
from recensio.segment import (
    Normaliser,
    Piece,
    Segment,
    Segmenter,
    Windows,
    hash_pieces,
    segment_id,
)
from recensio.slots import (
    SlotExtractor,
    SlotLexicon,
    SlotSchema,
    apply_slot_changes,
    diff_slots,
    live_slots,
    merge_slots,
)
from recensio.store.base import LedgerStore, WriteConflict
from recensio.store.traced import TracedStore
from recensio.tracing import Telemetry, traced

EPSILON = timedelta(microseconds=1)
logger = logging.getLogger(__name__)


class NotFound(LedgerError):
    pass


class DocumentExists(LedgerError):
    pass


_WRITE_ATTEMPTS = 8


class HeadConflict(LedgerError):
    """The parent is not the head of its line, and `branch` was not asked for."""

    def __init__(self, head: Version | None) -> None:
        super().__init__(
            f"parent is not the head (v{head.number})" if head else "no head"
        )
        self.head = head


@dataclass(frozen=True)
class Edit:
    """An edit against a parent version, as an API client sends it.

    Edits apply in order. add: `text` directly after segment `after` (None:
    at the top), so a run of inserts after one anchor is sent in reverse
    order; remove: `segment_id`; edit: replace `segment_id` with `text` at
    the same position (same order key).
    """

    op: Literal["add", "remove", "edit"]
    text: str | None = None
    segment_id: str | None = None
    after: str | None = None
    key: str | None = None


CORPORA_KEPT = 8  # corpora cached per ledger (scope x known_at) at one epoch

RecordMetadata = Callable[[Document, SegmentRecord], Mapping[str, Any]]


class Ledger:
    def __init__(
        self,
        store: LedgerStore,
        *,
        normaliser: Normaliser | None = None,
        segmenter: Segmenter | None = None,
        extractor: EntityExtractor | None = None,
        sinks: Iterable[ChangeSink] = (),
        snapshot_every: int = 50,
        snapshot_ops: int = 2000,
        record_metadata: RecordMetadata | None = None,
        basis_field: str = "basis",
        thresholds: StorageThresholds | None = None,
        on_alert: AlertHook | None = None,
        clock: Clock | Callable[[], datetime] | None = None,
        usage_batch: int = 500,
        windows: Windows | None = DEFAULT_WINDOWS,
        optimizer: Any = None,
        telemetry: Telemetry | None = None,
        defaults: Defaults | None = None,
        slot_schemas: Mapping[str, SlotSchema] | None = None,
        slot_extractor: SlotExtractor | None = None,
        slot_lexicon: SlotLexicon | Mapping[str, str] | None = None,
    ) -> None:
        # Collaborators not passed come from `defaults` (recensio.defaults).
        d = self.defaults = defaults or DEFAULTS
        self.store = store  # a LedgerStore; calls go through a TracedStore
        # Tracing for this ledger's calls; None uses the process-wide one
        # (`tracing.instrument`).
        self.telemetry = telemetry if telemetry is not None else d.telemetry
        self.normaliser = normaliser or d.normaliser()
        self.segmenter = segmenter or d.segmenter()
        self.extractor = extractor or d.extractor()
        self.sinks: list[ChangeSink] = list(sinks)
        self.snapshot_every = snapshot_every
        self.snapshot_ops = snapshot_ops
        self.record_metadata = record_metadata
        self.basis_field = basis_field
        self.thresholds = thresholds or StorageThresholds()
        self.on_alert = on_alert
        self.clock = clock if clock is not None else d.clock  # see the property
        self.usage_batch = usage_batch
        self.windows = windows
        # default optimizer for search(); None runs the pipeline as given
        self.optimizer = optimizer
        # typed fact slots (recensio.slots): a schema per document kind, and
        # what reads slots from the text a write adds
        self.slot_schemas: dict[str, SlotSchema] = dict(slot_schemas or {})
        self.slot_extractor = slot_extractor
        # phrases that name slots in a question (search answers them first)
        self.slot_lexicon = (
            slot_lexicon
            if isinstance(slot_lexicon, SlotLexicon)
            else SlotLexicon(dict(slot_lexicon or {}))
        )
        # slot name -> ids of documents with a version that has it (lazy)
        self._slot_index: dict[str, set[str]] | None = None
        self._corpora: dict[tuple, Corpus] = {}
        self._last: datetime | None = None
        self._generation = 0
        self._records_cache: dict[tuple, tuple[list[Record], list[Edge]]] = {}
        self._extractions: dict[str, Extraction] = {}
        self._usage: dict[str, tuple[datetime, int]] = {}
        self._lock = asyncio.Lock()

    # -- time ------------------------------------------------------------------

    @property
    def store(self) -> LedgerStore:
        """The storage backend, as given."""
        return self._store.inner

    @store.setter
    def store(self, value: LedgerStore) -> None:
        self._store = TracedStore(value)

    @property
    def clock(self) -> Clock:
        """Where the ledger reads time (`recensio.clock`). Assigning a plain
        `Callable[[], datetime]` wraps it in a `Clock`."""
        return self._clock

    @clock.setter
    def clock(self, value: Clock | Callable[[], datetime] | None) -> None:
        self._clock = as_clock(value)

    def now(self) -> datetime:
        """Strictly increasing transaction time, so every event is ordered."""
        t = self.clock()
        if self._last is not None and t <= self._last:
            t = self._last + EPSILON
        self._last = t
        return t

    def add_sink(self, sink: ChangeSink) -> None:
        self.sinks.append(sink)

    def _changed(self) -> None:
        self._generation += 1
        self._records_cache.clear()

    # -- documents -------------------------------------------------------------

    async def get_document(self, ref: str, scope: str | None = None) -> Document:
        """By id or key; a scope sees global documents and its own."""
        doc = await self._store.get_document(ref)
        if doc is None and scope is not None:
            doc = await self._store.find_document(ref, scope)
        if doc is None:
            doc = await self._store.find_document(ref, None)
        if doc is None or (doc.scope is not None and doc.scope != scope):
            raise NotFound(f"no document {ref!r}")
        return doc

    async def documents(
        self, scope: str | None = None, kind: str | None = None, q: str | None = None
    ) -> list[Document]:
        needle = q.lower() if q else None
        out = [
            d
            for d in await self._store.list_documents()
            if (d.scope is None or d.scope == scope)
            and (kind is None or d.kind == kind)
            and (needle is None or needle in d.key.lower() or needle in d.title.lower())
        ]
        return sorted(out, key=lambda d: d.key)

    @tracing.traced_write("create", "content", 2)
    async def create_document(
        self,
        key: str,
        title: str,
        content: Any,
        *,
        effective_from: date,
        kind: str = "document",
        scope: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        segmenter: Segmenter | None = None,
        author: str = "system",
        note: str = "",
        source: str = "",
        draft: bool = False,
        version_metadata: Mapping[str, Any] | None = None,
        expires_on: date | None = None,
        on_expiry: ExpiryFallback | str | None = None,
        links: Sequence[Link | Mapping[str, Any]] | None = None,
        slots: Mapping[str, Any] | None = None,
    ) -> tuple[Document, Version]:
        await self._check_new_key(key, scope)
        doc = Document(
            key=key, title=title, kind=kind, scope=scope, metadata=dict(metadata or {})
        )
        segments = self.segments(content, segmenter)
        version = await self._write(
            doc,
            {},
            [],
            set_difference([], segments),
            segments,
            effective_from=effective_from,
            scope=scope,
            author=author,
            note=note or "created",
            source=source,
            draft=draft,
            metadata=version_metadata,
            create=True,
            expires_on=expires_on,
            on_expiry=on_expiry,
            links=links,
            slots=slots,
        )
        return doc, version

    async def _check_new_key(self, key: str, scope: str | None) -> None:
        if await self._store.find_document(key, scope) or (
            scope is not None and await self._store.find_document(key, None)
        ):
            raise DocumentExists(f"document {key!r} exists")

    async def update_document(self, doc: Document) -> None:
        await self._store.update_document(doc)
        self._changed()

    def segments(
        self, content: Any, segmenter: Segmenter | None = None
    ) -> list[Segment]:
        seg = segmenter or self.segmenter
        if not tracing.enabled():
            return hash_pieces(seg.split(content), self.normaliser)
        with tracing.span(
            "recensio.segment", "span", {"segmenter": type(seg).__name__}
        ) as s:
            out = hash_pieces(seg.split(content), self.normaliser)
            tracing.set_attrs(s, {"segments": len(out)})
            return out

    # -- versions --------------------------------------------------------------

    async def _vmap(self, document_id: str) -> dict[str, Version]:
        return {v.id: v for v in await self._store.list_versions(document_id)}

    async def versions(self, document: str, scope: str | None = None) -> list[Version]:
        doc = await self.get_document(document, scope)
        return sorted(
            (
                v
                for v in await self._store.list_versions(doc.id)
                if v.scope is None or v.scope == scope
            ),
            key=lambda v: v.number,
        )

    @staticmethod
    def _head(vmap: Mapping[str, Version], scope: str | None) -> Version | None:
        """The latest published version with no published child in its line."""

        def line(s: str | None) -> list[Version]:
            live = [v for v in vmap.values() if v.scope == s and is_published(v)]
            parents = {p for v in live for p in v.parents}
            return [v for v in live if v.id not in parents]

        own = line(scope) if scope is not None else []
        return max(own or line(None), key=lambda v: v.number, default=None)

    async def head(self, document: str, scope: str | None = None) -> Version | None:
        doc = await self.get_document(document, scope)
        return self._head(await self._vmap(doc.id), scope)

    async def get_version(self, version_id: str) -> Version:
        v = await self._store.get_version(version_id)
        if v is None:
            raise NotFound(f"no version {version_id!r}")
        return v

    async def _states(
        self, document_id: str, vmap: Mapping[str, Version], targets: Sequence[str]
    ) -> dict[str, State]:
        targets = list(dict.fromkeys(targets))
        if not targets:
            return {}
        snap_ids = await self._store.snapshot_ids(document_id)
        m = Materialiser(vmap, snap_ids)
        needed = m.required(targets)
        snaps = await self._store.get_snapshots([v for v in needed if v in snap_ids])
        ops = await self._store.get_ops([v for v in needed if v not in snaps])
        return m.states(
            targets,
            ops,
            {v: {p.segment_id: p for p in placed} for v, placed in snaps.items()},
        )

    async def _views(
        self, document_id: str, state: State, vmap: Mapping[str, Version]
    ) -> list[SegmentView]:
        placed = ordered(state)
        texts = await self._store.get_segments(p.segment_id for p in placed)
        absorbed = {}
        if any(p.since not in vmap for p in placed):
            for t in await self._store.list_tombstones(document_id):
                for vid in t.version_ids:
                    absorbed[vid] = t.into
        views = []
        for p in placed:
            since = vmap.get(p.since) or vmap.get(absorbed.get(p.since) or "")
            seg = texts.get(p.segment_id)
            views.append(
                SegmentView(
                    segment_id=p.segment_id,
                    text=seg.text if seg else "",
                    key=seg.key if seg else None,
                    order_key=p.order_key,
                    since_version_id=since.id if since else p.since,
                    since_number=since.number if since else None,
                    since_effective_from=since.effective_from if since else None,
                )
            )
        return views

    async def materialise(self, version_id: str) -> list[SegmentView]:
        v = await self.get_version(version_id)
        vmap = await self._vmap(v.document_id)
        state = (await self._states(v.document_id, vmap, [v.id]))[v.id]
        return await self._views(v.document_id, state, vmap)

    async def _choice_state(
        self, document_id: str, vmap: Mapping[str, Version], choice: Choice
    ) -> tuple[State, bool]:
        if choice.other is None:
            return (await self._states(document_id, vmap, [choice.primary.id]))[
                choice.primary.id
            ], False
        g, f = sorted((choice.primary, choice.other), key=lambda v: v.scope is not None)
        base = lowest_common_ancestor(vmap, g.id, f.id)
        states = await self._states(
            document_id, vmap, [g.id, f.id] + ([base] if base else [])
        )
        try:
            return (
                three_way(states[base] if base else {}, states[g.id], states[f.id]),
                False,
            )
        except MergeConflict:
            return states[choice.primary.id], True

    @tracing.scoped
    async def resolve(
        self,
        document: str,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> Resolution | None:
        """The version in force on `as_of` (None: the latest) for `scope`."""
        if not tracing.enabled():
            return await self._resolve(document, as_of, scope, known_at)
        attrs = {
            "document": document,
            "as_of": as_of,
            "scope": scope,
            "known_at": known_at,
        }
        with tracing.span("recensio.resolve", "span", attrs, attrs) as s:
            res = await self._resolve(document, as_of, scope, known_at)
            tracing.set_attrs(s, _resolution_attrs(res))
            out: dict[str, Any] = {"found": res is not None}
            if res is not None:
                out = {
                    "version": res.version.number,
                    "version_id": res.version.id,
                    "effective_from": res.version.effective_from,
                    "merged_with": res.merged_with.number if res.merged_with else None,
                    "conflict": res.conflict,
                    "segments": len(res.segments),
                }
                if tracing.captures("all"):
                    out["text"] = tracing.clip(
                        "\n".join(seg.text for seg in res.segments)
                    )
            tracing.set_io(s, "output", out)
            return res

    async def _resolve(
        self,
        document: str,
        as_of: date | None,
        scope: str | None,
        known_at: datetime | None,
    ) -> Resolution | None:
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        choice = choose(vmap, as_of, scope, known_at)
        if choice is None:
            return None
        state, conflict = await self._choice_state(doc.id, vmap, choice)
        tombstones = await self._store.list_tombstones(doc.id)
        return Resolution(
            document=doc,
            version=choice.primary,
            segments=await self._views(doc.id, state, vmap),
            as_of=as_of,
            scope=scope,
            known_at=known_at,
            merged_with=choice.other,
            conflict=conflict,
            compacted=in_compacted_range(tombstones, known_at),
        )

    @traced(
        "recensio.diff",
        attrs=lambda self, a, b: {"from": a, "to": b},
        result=lambda d: {"segments": len(getattr(d, "segments", ()) or ())},
    )
    async def diff(self, a: str, b: str) -> Diff:
        va, vb = await self.get_version(a), await self.get_version(b)
        if va.document_id != vb.document_id:
            raise LedgerError("versions of different documents")
        vmap = await self._vmap(va.document_id)
        states = await self._states(va.document_id, vmap, [a, b])
        added, removed, moved = diff_states(states[a], states[b])
        views_b = {
            s.segment_id: s for s in await self._views(va.document_id, states[b], vmap)
        }
        views_a = {
            s.segment_id: s for s in await self._views(va.document_id, states[a], vmap)
        }
        return Diff(
            added=[views_b[p.segment_id] for p in added],
            removed=[views_a[p.segment_id] for p in removed],
            moved=[views_b[p.segment_id] for p in moved],
            unchanged=len(set(states[a]) & set(states[b])) - len(moved),
            slots=diff_slots(va.slots, vb.slots),
        )

    def _check_parent(
        self,
        vmap: Mapping[str, Version],
        parent: str | None,
        scope: str | None,
        branch: bool,
    ) -> Version | None:
        head = self._head(vmap, scope)
        if parent is None:
            return head
        if parent not in vmap:
            raise NotFound(f"no version {parent!r} in this document")
        p = vmap[parent]
        if p.scope is not None and p.scope != scope:
            raise NotFound(f"no version {parent!r} in this document")
        if not branch and (head is None or head.id != parent):
            raise HeadConflict(head)
        return p

    @tracing.traced_write("ingest", "content", 1)
    async def ingest(
        self,
        document: str,
        content: Any,
        *,
        effective_from: date | None = None,
        scope: str | None = None,
        parent: str | None = None,
        branch: bool = False,
        since: str | None = None,
        segmenter: Segmenter | None = None,
        author: str = "system",
        note: str = "",
        source: str = "",
        draft: bool = False,
        metadata: Mapping[str, Any] | None = None,
        expires_on: date | None = None,
        on_expiry: ExpiryFallback | str | None = None,
        links: Sequence[Link | Mapping[str, Any]] | None = None,
        slots: Mapping[str, Any] | None = None,
    ) -> Version | None:
        """Store only the set difference between the head and a revised text.

        Returns None when nothing changed (after normalisation). Without
        `expires_on` the version keeps its parent's expiry if that is still
        ahead of it (a fix to a promotion ends with the promotion); use
        `set_expiry` to change or remove one. `links` likewise: None keeps the
        parent's, a list (even empty) replaces them. `slots` sets or clears
        (None) slots by name; the rest are the parent's, plus what the
        ledger's `slot_extractor` reads from the new text. With `since`
        (a version the text was revised from, e.g. the last one synced from
        an upstream file), the change is the text against `since`, applied
        onto the head with a three-way merge: edits made in the ledger since
        then are kept, and a clash raises MergeConflict.
        """
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        p = self._check_parent(vmap, parent, scope, branch)
        new = self.segments(content, segmenter)
        targets = ([p.id] if p else []) + ([since] if since else [])
        states = await self._states(doc.id, vmap, targets)
        head_state = states[p.id] if p else {}
        keys = await self._keys(head_state)
        if since:
            base = states[since]
            revised = apply_ops(
                dict(base),
                set_difference(ordered(base), new, await self._keys(base)),
                "_",
            )
            merged = three_way(base, head_state, revised)
            ops = ops_between(head_state, merged)
        else:
            ops = set_difference(ordered(head_state), new, keys)
        same_links = links is None or (p is not None and _norm_links(links) == p.links)
        same_slots = not slots or (
            p is not None and self._slots_for(doc, p.slots, slots, new) == p.slots
        )
        if not ops and same_links and same_slots:
            return None
        return await self._write(
            doc,
            vmap,
            [p.id] if p else [],
            ops,
            new,
            effective_from=effective_from
            or (p.effective_from if p else self.clock.today()),
            scope=scope,
            author=author,
            note=note,
            source=source,
            draft=draft,
            metadata=metadata,
            expect_head=not branch,
            expires_on=expires_on,
            on_expiry=on_expiry,
            links=links,
            slots=slots,
        )

    async def _keys(self, state: State) -> dict[str, str | None]:
        segs = await self._store.get_segments(state)
        return {i: s.key for i, s in segs.items()}

    @tracing.traced_write("edit", "edits", 1)
    async def edit(
        self,
        document: str,
        edits: Sequence[Edit],
        *,
        parent: str | None = None,
        effective_from: date | None = None,
        scope: str | None = None,
        branch: bool = False,
        author: str = "system",
        note: str = "",
        source: str = "",
        draft: bool = False,
        metadata: Mapping[str, Any] | None = None,
        expires_on: date | None = None,
        on_expiry: ExpiryFallback | str | None = None,
        links: Sequence[Link | Mapping[str, Any]] | None = None,
        slots: Mapping[str, Any] | None = None,
    ) -> Version:
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        p = self._check_parent(vmap, parent, scope, branch)
        state = dict((await self._states(doc.id, vmap, [p.id]))[p.id]) if p else {}
        if not edits:
            raise InvalidOps("no edits")
        ops: list[Op] = []
        new: list[Segment] = []

        def fresh(text: str, key: str | None) -> Segment:
            seg = hash_pieces([Piece(text, key)], self.normaliser)
            if not seg:
                raise InvalidOps("empty text")
            occurrence = 1
            s = seg[0]
            while s.id in state:
                occurrence += 1
                s = Segment(
                    segment_id(self.normaliser(text), key, occurrence), text, key
                )
            return s

        for e in edits:
            if e.op in ("remove", "edit"):
                if e.segment_id not in state:
                    raise InvalidOps(f"no segment {e.segment_id} in the parent")
                old = state.pop(e.segment_id)
                ops.append(Op(kind=OpType.REMOVE, segment_id=old.segment_id))
                if e.op == "edit":
                    seg = fresh(e.text or "", e.key)
                    state[seg.id] = Placed(seg.id, old.order_key, "_")
                    ops.append(
                        Op(kind=OpType.ADD, segment_id=seg.id, order_key=old.order_key)
                    )
                    new.append(seg)
            elif e.op == "add":
                seg = fresh(e.text or "", e.key)
                order = ordered(state)
                if e.after is not None and e.after not in state:
                    raise InvalidOps(f"no segment {e.after} to add after")
                lo = state[e.after].order_key if e.after is not None else None
                later = [o.order_key for o in order if lo is None or o.order_key > lo]
                key = key_between(lo, later[0] if later else None)
                state[seg.id] = Placed(seg.id, key, "_")
                ops.append(Op(kind=OpType.ADD, segment_id=seg.id, order_key=key))
                new.append(seg)
            else:
                raise InvalidOps(f"unknown op {e.op!r}")
        return await self._write(
            doc,
            vmap,
            [p.id] if p else [],
            ops,
            new,
            effective_from=effective_from
            or (p.effective_from if p else self.clock.today()),
            scope=scope,
            author=author,
            note=note,
            source=source,
            draft=draft,
            metadata=metadata,
            expect_head=not branch,
            expires_on=expires_on,
            on_expiry=on_expiry,
            links=links,
            slots=slots,
        )

    @tracing.traced_write("merge")
    async def merge(
        self,
        document: str,
        parents: Sequence[str],
        *,
        effective_from: date | None = None,
        scope: str | None = None,
        resolution: Sequence[Op] = (),
        author: str = "system",
        note: str = "",
        source: str = "",
        slots: Mapping[str, Any] | None = None,
    ) -> Version:
        """A merge version: the three-way merge of `parents` (see recensio.dag).

        Raises MergeConflict unless `resolution` ops are given that apply on
        top of the clean part; an explicit conflict resolution is a later edit.
        Slots merge per slot the same way; `slots` sets (or clears) the ones
        both sides changed, and any others.
        """
        if len(parents) < 2:
            raise InvalidOps("a merge needs two or more parents")
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        for pid in parents:
            if pid not in vmap:
                raise NotFound(f"no version {pid!r} in this document")
        probe = Version(
            id="_merge",
            document_id=doc.id,
            number=max(v.number for v in vmap.values()) + 1,
            parents=list(parents),
            effective_from=date.max,
        )
        trial = {**vmap, probe.id: probe}
        await self._states(doc.id, trial, [probe.id])  # raises MergeConflict
        merged = list(vmap[parents[0]].slots)
        for pid in parents[1:]:
            base = lowest_common_ancestor(vmap, parents[0], pid)
            merged = merge_slots(
                vmap[base].slots if base else [],
                merged,
                vmap[pid].slots,
                resolved=(slots or {}).keys(),
            )
        merged = self._slots_for(doc, merged, slots, [])
        return await self._write(
            doc,
            vmap,
            list(parents),
            list(resolution),
            [],
            effective_from=effective_from
            or max(vmap[p].effective_from for p in parents),
            scope=scope,
            author=author,
            note=note or "merge",
            source=source,
            draft=False,
            metadata=None,
            slot_list=merged,
        )

    async def _write(
        self,
        doc: Document,
        vmap: dict[str, Version],
        parents: list[str],
        ops: list[Op],
        new: Sequence[Segment],
        *,
        effective_from: date,
        scope: str | None,
        author: str,
        note: str,
        source: str,
        draft: bool,
        metadata: Mapping[str, Any] | None,
        expect_head: bool = False,
        create: bool = False,
        expires_on: date | None = None,
        on_expiry: ExpiryFallback | str | None = None,
        set_expiry: bool = False,
        links: Sequence[Link | Mapping[str, Any]] | None = None,
        slots: Mapping[str, Any] | None = None,
        slot_list: Sequence[Slot] | None = None,
    ) -> Version:
        """Write a version under the lock, from a fresh read of the document.

        Expiry: `expires_on` and `on_expiry` as given; when no date is given
        the first parent's expiry carries over if it is after
        `effective_from`, unless `set_expiry` (a date of None then clears it).
        `links`: None keeps the first parent's; a list replaces them.
        `slots`: changes on the first parent's slots, after what the slot
        extractor reads from `new`; `slot_list` instead gives them all.

        `vmap` is what the caller computed the ops against. With
        `expect_head`, the first parent must still be the head of its line,
        or HeadConflict is raised: a concurrent write would otherwise be
        silently forked off. With `create`, `doc` is new and is written in
        the same transaction as its first version. The store rejects a
        version number or key another process took first (WriteConflict):
        the write is then re-read and retried, or refused.
        """
        for _ in range(_WRITE_ATTEMPTS):
            async with self._lock:
                if create:
                    await self._check_new_key(doc.key, doc.scope)
                    vmap = {}
                else:
                    vmap = await self._vmap(doc.id)
                head = self._head(vmap, scope)
                if expect_head and (head.id if head else None) != (
                    parents[0] if parents else None
                ):
                    raise HeadConflict(head)
                for pid in parents:
                    if pid not in vmap:
                        raise NotFound(f"no version {pid!r} in this document")
                    if vmap[pid].effective_from > effective_from:
                        raise InvalidOps(
                            "effective_from must be on or after the parent's "
                            f"({vmap[pid].effective_from.isoformat()})"
                        )
                if doc.scope is not None and scope != doc.scope:
                    raise InvalidOps("a scope's own document takes only its versions")
                now = self.now()
                first = vmap[parents[0]] if parents else None
                expiry = _expiry(
                    first, effective_from, expires_on, on_expiry, explicit=set_expiry
                )
                if links is None:
                    version_links = list(first.links) if first else []
                else:
                    version_links = _norm_links(links)
                    await self._check_links(doc, version_links)
                version_slots = (
                    list(slot_list)
                    if slot_list is not None
                    else self._slots_for(doc, first.slots if first else [], slots, new)
                )
                needed = {op.segment_id for op in ops if op.kind == OpType.ADD}
                records = [
                    SegmentRecord(id=s.id, text=s.text, key=s.key)
                    for s in new
                    if s.id in needed
                ]
                version = Version(
                    document_id=doc.id,
                    number=max((v.number for v in vmap.values()), default=0) + 1,
                    parents=list(parents),
                    effective_from=effective_from,
                    expires_on=expiry[0],
                    on_expiry=expiry[1],
                    links=version_links,
                    slots=version_slots,
                    recorded_at=now,
                    published_at=None if draft else now,
                    author=author,
                    note=note,
                    source=source,
                    status=initial_status(draft).value,
                    scope=scope,
                    added=sum(op.kind == OpType.ADD for op in ops),
                    removed=sum(op.kind == OpType.REMOVE for op in ops),
                    moved=sum(op.kind == OpType.MOVE for op in ops),
                    metadata=dict(metadata or {}),
                    depth=(first.depth + 1) if first else 1,
                    ops_since_snapshot=(first.ops_since_snapshot if first else 0)
                    + len(ops),
                )
                snapshot = (
                    version.depth >= self.snapshot_every
                    or version.ops_since_snapshot >= self.snapshot_ops
                )
                if snapshot:
                    version.depth, version.ops_since_snapshot = 0, 0
                version.hash = await self._version_hash(
                    version, vmap, ops, {s.id: s.text for s in new}
                )
                if not draft:
                    after = None if create else await self._chain_head(doc.id, vmap)
                    version.events = [
                        chain.next_event(
                            doc.id, after, chain.EventKind.PUBLISH, version, now
                        )
                    ]
                try:
                    if create:
                        await self._store.add_version(
                            version, ops, records, document=doc
                        )
                    else:
                        await self._store.add_version(version, ops, records)
                except WriteConflict:
                    if create:
                        raise DocumentExists(f"document {doc.key!r} exists")
                    logger.debug(
                        "write conflict, re-reading the document",
                        extra=log_extra(
                            document_id=doc.id, version_number=version.number
                        ),
                    )
                    continue
                vmap = {**vmap, version.id: version}
                if self._slot_index is not None:
                    for slot in version.slots:
                        self._slot_index.setdefault(slot.name, set()).add(doc.id)
                if snapshot:
                    state = (await self._states(doc.id, vmap, [version.id]))[version.id]
                    await self._store.put_snapshot(version.id, doc.id, ordered(state))
                self._changed()
                break
        else:
            raise HeadConflict(self._head(await self._vmap(doc.id), scope))
        logger.debug(
            "version written",
            extra=log_extra(
                document_id=doc.id,
                version_id=version.id,
                version_number=version.number,
                status=version.status,
                scope=scope,
                added=version.added,
                removed=version.removed,
                moved=version.moved,
            ),
        )
        if not draft:
            await self._emit(doc, ChangeType.PUBLISH.value, version, now)
        return version

    async def _version_hash(
        self,
        version: Version,
        vmap: Mapping[str, Version],
        ops: list[Op],
        texts: Mapping[str, str],
    ) -> str | None:
        """`version`'s chain hash; None while a parent has none (history from
        before the chain, until `seal_history`)."""
        parents = [vmap[p].hash for p in version.parents]
        if any(h is None for h in parents):
            return None
        added = {o.segment_id for o in ops if o.kind == OpType.ADD}
        missing = added - texts.keys()
        if missing:
            stored = await self._store.get_segments(missing)
            texts = {**texts, **{i: s.text for i, s in stored.items()}}
        return chain.version_hash(version, parents, ops, texts)  # type: ignore[arg-type]

    async def _chain_events(
        self, document_id: str, vmap: Mapping[str, Version] | None = None
    ) -> list[chain.ChainEvent]:
        """Every event of the document's chain, compacted versions' included."""
        if vmap is None:
            vmap = await self._vmap(document_id)
        events = [e for v in vmap.values() for e in v.events]
        for t in await self._store.list_tombstones(document_id):
            events += t.events
        return events

    async def _chain_head(
        self, document_id: str, vmap: Mapping[str, Version]
    ) -> chain.ChainEvent | None:
        """The document's latest event."""
        return chain.head(await self._chain_events(document_id, vmap))

    @tracing.traced_write("publish")
    async def publish(self, version_id: str) -> Version:
        async with self._lock:
            v = await self.get_version(version_id)
            check_transition(status_of(v), VersionStatus.PUBLISHED)
            now = self.now()
            after = await self._chain_head(
                v.document_id, await self._vmap(v.document_id)
            )
            event = chain.next_event(
                v.document_id, after, chain.EventKind.PUBLISH, v, now
            )
            v = transition(
                v, VersionStatus.PUBLISHED, published_at=now, events=[*v.events, event]
            )
            await self._store.update_version(v)
        self._changed()
        await self._emit(
            await self.get_document_by_id(v.document_id),
            ChangeType.PUBLISH.value,
            v,
            now,
        )
        return v

    async def get_document_by_id(self, document_id: str) -> Document:
        doc = await self._store.get_document(document_id)
        if doc is None:
            raise NotFound(document_id)
        return doc

    @tracing.traced_write("set_expiry")
    async def set_expiry(
        self,
        document: str,
        expires_on: date | None,
        *,
        on_expiry: ExpiryFallback | str | None = None,
        scope: str | None = None,
        author: str = "system",
        note: str = "",
        source: str = "",
    ) -> Version | None:
        """End the head version on `expires_on` (None: never), as a new version.

        The new version has the head's text and effective date and is known
        from now, so what was known about the expiry before stays readable
        with `known_at`. `on_expiry` (default PREVIOUS) says what is in force
        once it ends. Returns None when the expiry is already that.
        """
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        head = self._head(vmap, scope)
        if head is None:
            raise NotFound(f"no published version of {document!r}")
        fallback = ExpiryFallback(on_expiry or ExpiryFallback.PREVIOUS)
        if head.expires_on == expires_on and (
            expires_on is None or head.on_expiry == fallback
        ):
            return None
        default_note = (
            f"expires on {expires_on.isoformat()}" if expires_on else "no expiry"
        )
        return await self._restate(
            doc,
            vmap,
            head,
            scope=scope,
            author=author,
            note=note or default_note,
            source=source,
            expires_on=expires_on,
            on_expiry=fallback,
            set_expiry=True,
        )

    @tracing.traced_write("set_links")
    async def set_links(
        self,
        document: str,
        links: Sequence[Link | Mapping[str, Any]],
        *,
        scope: str | None = None,
        author: str = "system",
        note: str = "",
        source: str = "",
    ) -> Version | None:
        """Replace the head version's links, as a new version with the same
        text and effective date, known from now. Returns None when the links
        are already those."""
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        head = self._head(vmap, scope)
        if head is None:
            raise NotFound(f"no published version of {document!r}")
        wanted = _norm_links(links)
        if wanted == head.links:
            return None
        return await self._restate(
            doc,
            vmap,
            head,
            scope=scope,
            author=author,
            note=note or f"{len(wanted)} link(s)",
            source=source,
            links=wanted,
        )

    @tracing.traced_write("set_slots")
    async def set_slots(
        self,
        document: str,
        slots: Mapping[str, Any],
        *,
        scope: str | None = None,
        author: str = "system",
        note: str = "",
        source: str = "",
    ) -> Version | None:
        """Set or clear (None) slots on the head version, as a new version
        with the same text and effective date, known from now. Returns None
        when nothing changes."""
        doc = await self.get_document(document, scope)
        vmap = await self._vmap(doc.id)
        head = self._head(vmap, scope)
        if head is None:
            raise NotFound(f"no published version of {document!r}")
        wanted = self._slots_for(doc, head.slots, slots, [])
        if wanted == head.slots:
            return None
        changed = ", ".join(c.name for c in diff_slots(head.slots, wanted))
        return await self._restate(
            doc,
            vmap,
            head,
            scope=scope,
            author=author,
            note=note or f"slots: {changed}",
            source=source,
            slot_list=wanted,
        )

    def _slots_for(
        self,
        doc: Document,
        base: Sequence[Slot],
        changes: Mapping[str, Any] | None,
        new: Sequence[Segment],
    ) -> list[Slot]:
        """`base` with what the slot extractor reads from `new`, then
        `changes`, checked against the schema for the document's kind."""
        extracted = (
            self.slot_extractor.extract(new) if self.slot_extractor and new else None
        )
        try:
            return apply_slot_changes(
                base, changes, extracted, self.slot_schemas.get(doc.kind)
            )
        except ValidationError as exc:
            raise InvalidOps(exc.errors()[0]["msg"].removeprefix("Value error, "))
        except ValueError as exc:
            raise InvalidOps(str(exc)) from None

    async def _slots_at(
        self,
        doc: Document,
        as_of: date | None,
        scope: str | None,
        known_at: datetime | None,
    ) -> list[Slot]:
        return _slots_in(await self._vmap(doc.id), as_of, scope, known_at)

    async def slots(
        self,
        document: str,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> dict[str, Slot]:
        """The slots in force on `as_of` (None: the latest), as known at
        `known_at`, by name. An expired slot is left out."""
        doc = await self.get_document(document, scope)
        return {s.name: s for s in await self._slots_at(doc, as_of, scope, known_at)}

    async def get_slot(
        self,
        document: str,
        name: str,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> Slot | None:
        """One slot in force on `as_of`, or None."""
        return (await self.slots(document, as_of, scope, known_at)).get(name)

    async def diff_slots(self, a: str, b: str) -> list[SlotChange]:
        """The slots set, changed or cleared from version `a` to version `b`."""
        va, vb = await self.get_version(a), await self.get_version(b)
        if va.document_id != vb.document_id:
            raise LedgerError("versions of different documents")
        return diff_slots(va.slots, vb.slots)

    async def _restate(
        self,
        doc: Document,
        vmap: dict[str, Version],
        head: Version,
        *,
        scope: str | None,
        author: str,
        note: str,
        source: str,
        **changes: Any,
    ) -> Version:
        """A version that changes no text: the head's, from its effective
        date, with `changes` (expiry, links) applied; known from now."""
        return await self._write(
            doc,
            vmap,
            [head.id],
            [],
            [],
            effective_from=head.effective_from,
            scope=scope,
            author=author,
            note=note,
            source=source,
            draft=False,
            metadata=None,
            expect_head=True,
            **changes,
        )

    async def _check_links(self, doc: Document, links: Sequence[Link]) -> None:
        for link in links:
            if link.target == doc.key:
                raise InvalidOps(f"{doc.key!r} cannot link to itself")
            if link.pinned_version is None:
                continue
            pinned = await self._store.get_version(link.pinned_version)
            target = pinned and await self._store.get_document(pinned.document_id)
            if target is None or target.key != link.target:
                raise InvalidOps(
                    f"version {link.pinned_version!r} is not a version of "
                    f"{link.target!r}"
                )

    @traced(
        "recensio.withdraw",
        attrs=lambda self, version_id, *a, **kw: {
            "version.id": version_id,
            "cascade": kw.get("cascade"),
        },
        result=lambda out: {"withdrawn": len(out)},
    )
    async def withdraw(
        self, version_id: str, reason: str, by: str = "system", cascade: bool = False
    ) -> list[Version]:
        """Withdraw a version: it no longer resolves (as known from now on).

        A version with live descendants is refused unless `cascade`, which
        withdraws them too. Withdrawal is bitemporal: asked "as known at" an
        earlier time, the version still answers.
        """
        async with self._lock:
            out, now = await self._withdraw(version_id, reason, by, cascade)
        self._changed()
        doc = await self.get_document_by_id(out[0].document_id)
        for target in out:
            await self._emit(doc, ChangeType.WITHDRAW.value, target, now)
        return out

    async def _withdraw(
        self, version_id: str, reason: str, by: str, cascade: bool
    ) -> tuple[list[Version], datetime]:
        v = await self.get_version(version_id)
        check_transition(status_of(v), VersionStatus.WITHDRAWN)
        vmap = await self._vmap(v.document_id)
        live = [vmap[d] for d in descendants(vmap, v.id) if is_live(vmap[d])]
        if live and not cascade:
            raise InvalidOps(
                "later versions build on it: "
                + ", ".join(
                    f"v{d.number}" for d in sorted(live, key=lambda d: d.number)
                )
                + " (withdraw with cascade)"
            )
        now = self.now()
        after = await self._chain_head(v.document_id, vmap)
        out = []
        for target in [v, *live]:
            after = chain.next_event(
                v.document_id,
                after,
                chain.EventKind.WITHDRAW,
                target,
                now,
                reason=reason,
                by=by,
            )
            updated = transition(
                target,
                VersionStatus.WITHDRAWN,
                withdrawn_at=now,
                withdrawn_reason=reason,
                withdrawn_by=by,
                events=[*target.events, after],
            )
            await self._store.update_version(updated)
            out.append(updated)
        return out, now

    @traced(
        "recensio.pin",
        attrs=lambda self, version_id, *a, **kw: {"version.id": version_id},
        result=lambda p: {"pin.id": p.id},
    )
    async def pin(self, version_id: str, reason: str, ref: str | None = None) -> Pin:
        """Record that a decision relied on a version: it is never compacted."""
        v = await self.get_version(version_id)
        pin = Pin(
            version_id=v.id,
            document_id=v.document_id,
            reason=reason,
            ref=ref,
            created_at=self.clock(),
        )
        await self._store.add_pin(pin)
        return pin

    async def pins(self, document_id: str | None = None) -> list[Pin]:
        return await self._store.list_pins(document_id)

    # -- records: the read side --------------------------------------------------

    def _metadata(self, doc: Document, seg: SegmentRecord | None) -> dict[str, Any]:
        md: dict[str, Any] = {"kind": doc.kind}
        if doc.metadata.get("entity"):
            md["entity"] = doc.metadata["entity"]
        if doc.metadata.get(self.basis_field):
            md[self.basis_field] = doc.metadata[self.basis_field]
        if self.record_metadata and seg is not None:
            md.update(self.record_metadata(doc, seg))
        return md

    @staticmethod
    def _has_overlay(
        vmap: Mapping[str, Version], scope: str | None, known_at: datetime | None
    ) -> bool:
        return scope is not None and any(
            v.scope == scope and visible(v, scope, known_at) for v in vmap.values()
        )

    async def _doc_records(
        self,
        doc: Document,
        vmap: Mapping[str, Version],
        scope: str | None,
        known_at: datetime | None,
    ) -> tuple[list[Record], list[Edge]]:
        cache_key = (doc.id, scope, known_at, self._generation)
        cached = self._records_cache.get(cache_key)
        if cached is not None:
            return cached
        bounds = boundaries(vmap, scope, known_at)
        intervals: list[tuple[date, Version | None, State]] = []
        for d in bounds:
            choice = choose(vmap, d, scope, known_at)
            if choice is None:
                # nothing in force (before the first version, or after an
                # expiry with nothing to fall back to): every run ends here
                if intervals:
                    intervals.append((d, None, {}))
                continue
            state, _ = await self._choice_state(doc.id, vmap, choice)
            intervals.append((d, choice.primary, state))
        all_ids = {sid for _, _, st in intervals for sid in st}
        texts = await self._store.get_segments(all_ids)
        records: list[Record] = []
        edges: list[Edge] = []
        open_runs: dict[str, tuple[date, Version, Placed]] = {}

        def close(sid: str, end: date | None) -> Record:
            start, version, placed = open_runs.pop(sid)
            seg = texts.get(sid)
            rec = Record(
                id=record_id(doc.id, scope, sid, start),
                text=seg.text if seg else "",
                scope=scope,
                valid_from=start,
                valid_to=end,
                document_id=doc.id,
                document_key=doc.key,
                segment_id=sid,
                version_id=version.id,
                version_number=version.number,
                order_key=placed.order_key,
                metadata=self._metadata(doc, seg),
            )
            records.append(rec)
            return rec

        for d, version, state in intervals:
            ended = {sid: close(sid, d) for sid in list(open_runs) if sid not in state}
            started_ids = [sid for sid in state if sid not in open_runs]
            for sid in started_ids:
                open_runs[sid] = (d, version, state[sid])  # type: ignore[assignment]
            if ended and started_ids:
                started = {
                    sid: Record(
                        id=record_id(doc.id, scope, sid, d),
                        text="",
                        scope=scope,
                        valid_from=d,
                        document_id=doc.id,
                        segment_id=sid,
                        order_key=state[sid].order_key,
                    )
                    for sid in started_ids
                }
                edges.extend(supersedes_edges(ended, started))
        for sid in list(open_runs):
            close(sid, None)
        by_id = {r.id: r for r in records}
        edges = [
            Edge(
                e.src,
                e.relation,
                e.dst,
                e.record_id,
                e.scope,
                by_id[e.record_id].valid_from,
                by_id[e.record_id].valid_to,
            )
            for e in edges
            if e.record_id in by_id
        ]
        records.sort(key=lambda r: (r.order_key, r.valid_from or date.min))
        self._records_cache[cache_key] = (records, edges)
        return records, edges

    async def _scoped_records(
        self, scope: str | None, known_at: datetime | None
    ) -> tuple[list[Record], list[Edge], set[str]]:
        records: list[Record] = []
        edges: list[Edge] = []
        overlaid: set[str] = set()
        for doc in await self.documents(scope):
            vmap = await self._vmap(doc.id)
            use = scope if self._has_overlay(vmap, scope, known_at) else None
            if use is not None and doc.scope is None:
                overlaid.add(doc.id)
            r, e = await self._doc_records(doc, vmap, use, known_at)
            records.extend(r)
            edges.extend(e)
        return records, edges, overlaid

    async def records(
        self, scope: str | None = None, known_at: datetime | None = None
    ) -> list[Record]:
        """Every record (segment x validity interval) visible to the scope."""
        return (await self._scoped_records(scope, known_at))[0]

    async def overlaid(
        self, scope: str | None, known_at: datetime | None = None
    ) -> set[str]:
        """Global documents the scope overlays with versions of its own."""
        return (await self._scoped_records(scope, known_at))[2]

    @property
    def epoch(self) -> int:
        """Changes whenever anything the read side sees changes; caches key on it."""
        return self._generation

    async def corpus(
        self,
        scope: str | None = None,
        known_at: datetime | None = None,
        *,
        cached: bool = False,
    ) -> Corpus:
        """The corpus a scope sees. With `cached`, reuse the one built at this
        epoch (its indexes and masks too)."""
        if cached:
            corpus, _ = await self._cached_corpus(scope, known_at)
            return corpus
        records, edges, overlaid = await self._scoped_records(scope, known_at)
        return Corpus(
            records,
            extractor=self.extractor,
            overlaid={scope: overlaid} if scope else None,
            extra_edges=edges,
            basis_field=self.basis_field,
            extraction_cache=self._extractions,
            windows=self.windows,
        )

    async def _cached_corpus(
        self, scope: str | None, known_at: datetime | None
    ) -> tuple[Corpus, bool]:
        key = (self.epoch, scope, known_at)
        corpus = self._corpora.get(key)
        if corpus is not None:
            return corpus, True
        corpus = await self.corpus(scope, known_at)
        self._corpora = {k: v for k, v in self._corpora.items() if k[0] == self.epoch}
        if len(self._corpora) >= CORPORA_KEPT:
            self._corpora.pop(next(iter(self._corpora)))
        self._corpora[key] = corpus
        return corpus, False

    async def filter_for(
        self, as_of: AsOf, scope: str | None = None, known_at: datetime | None = None
    ) -> Filter:
        """A backend-neutral filter: push it down into your own index."""
        overlaid = await self.overlaid(scope, known_at) if scope else set()
        return point_in_time(as_of, scope, overlaid, self.basis_field)

    async def post_filter(
        self,
        hits: Iterable[Any],
        as_of: AsOf,
        scope: str | None = None,
        unknown: str = "keep",
    ) -> list[Hit]:
        """Drop hits (ids or metadata from any retriever) not in force at `as_of`."""
        corpus = await self.corpus(scope, cached=True)
        ctx = Context(
            corpus=corpus,
            as_of=as_of,
            scope=scope,
            basis_field=self.basis_field,
            overlaid=(
                frozenset(corpus.overlaid.get(scope, ())) if scope else frozenset()
            ),
        )
        keep = PointInTime(unknown)
        out = []
        for rank, item in enumerate(hits):
            hit = to_hit(item, rank)
            known = corpus.record(hit.id)
            if known is not None:
                hit = hit.with_provenance(known)
            if keep.keep(hit, ctx):
                out.append(hit)
        return out

    @tracing.scoped
    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        pipeline: Pipeline | None = None,
        track: bool = True,
        optimizer: Any = None,
        slots: bool = True,
    ) -> list[Hit]:
        """Point-in-time retrieval over the ledger (default: hybrid_graph()).

        `optimizer` (a name such as "rule", "cost", "balanced", or an
        optimizer) plans the search first; see `recensio.plan`. None (the
        default, unless the ledger was given one) runs the pipeline as is.

        With `slots`, a question that names a slot (see `SlotLexicon`) is
        answered from it first: each document's slot in force at `as_of`
        becomes a hit pinned at the top, on the segment it was read from
        (`why` "slot", `hit.slot` the value)."""
        opt = resolve_optimizer(optimizer if optimizer is not None else self.optimizer)
        pipe = pipeline or self._default_pipeline()
        names = await self._slots_asked(query) if slots else []
        # a slot question searches deeper, to rank the documents that have it
        depth = max(k, SLOT_DEPTH) if names else k
        if opt is None:
            corpus = await self.corpus(scope, known_at, cached=True)
            hits = await pipe.search(
                query, depth, corpus=corpus, as_of=as_of, scope=scope, known_at=known_at
            )
        else:
            ctx = await self.plan_context(pipe, as_of, scope, known_at)
            plan = await make_plan(opt, query, depth, ctx)
            hits = await execute(plan, ctx, observe=getattr(opt, "observe", None))
        if names:
            hits = await self._with_slots(names, hits, as_of, scope, known_at)
        hits = hits[:k]
        if track:
            self.touch(h.segment_id for h in hits if h.segment_id)
        return hits

    async def _slot_names(self) -> dict[str, set[str]]:
        if self._slot_index is None:
            index: dict[str, set[str]] = {}
            for v in await self._store.list_all_versions():
                for slot in v.slots:
                    index.setdefault(slot.name, set()).add(v.document_id)
            self._slot_index = index
        return self._slot_index

    async def _slots_asked(self, query: str) -> list[str]:
        """The slot names `query` asks about, by the lexicon."""
        index = await self._slot_names()
        return self.slot_lexicon.match(query, index) if index else []

    async def _with_slots(
        self,
        names: list[str],
        hits: list[Hit],
        as_of: AsOf,
        scope: str | None,
        known_at: datetime | None,
    ) -> list[Hit]:
        """`hits` with the slots `names` pinned first.

        The text hits say which documents the question is about: slots of
        documents among them come first, in the order of their best hit. Only
        when none of them has the slot are the others used, by id."""
        index = await self._slot_names()
        rank: dict[str, int] = {}
        for i, h in enumerate(hits):
            if h.document_id:
                rank.setdefault(h.document_id, i)
        corpus = await self.corpus(scope, known_at, cached=True)
        ctx = Context(
            corpus=corpus,
            as_of=as_of,
            scope=scope,
            basis_field=self.basis_field,
            overlaid=(
                frozenset(corpus.overlaid.get(scope, ())) if scope else frozenset()
            ),
        )
        found: list[tuple[int, int, Hit]] = []
        for n, name in enumerate(names):
            holders = index[name]
            ranked = [d for d in holders if d in rank]
            for doc_id in ranked or sorted(holders):
                doc = await self.get_document_by_id(doc_id)
                if doc.scope is not None and doc.scope != scope:
                    continue
                on = as_of_for(as_of, doc.metadata, self.basis_field)
                vmap = await self._vmap(doc.id)
                slot = next(
                    (x for x in _slots_in(vmap, on, scope, known_at) if x.name == name),
                    None,
                )
                if slot is not None:
                    hit = _slot_hit(doc, slot, vmap, on, scope, known_at, ctx)
                    found.append((rank.get(doc_id, len(hits)), n, hit))
        if not found:
            return hits
        found.sort(key=lambda t: (t[0], t[1]))
        pinned: dict[str, Hit] = {}
        for _, _, h in found:
            pinned.setdefault(h.id, h)
        rest = []
        for h in hits:
            if h.id in pinned:
                pinned[h.id].why.extend(w for w in h.why if w not in pinned[h.id].why)
            else:
                rest.append(h)
        return list(pinned.values()) + rest

    async def plan_context(
        self,
        pipeline: Pipeline | None = None,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> PlanContext:
        corpus, hit = await self._cached_corpus(scope, known_at)
        return PlanContext(
            base=pipeline or self._default_pipeline(),
            corpus=corpus,
            as_of=as_of,
            scope=scope,
            known_at=known_at,
            epoch=self.epoch,
            caches=[CacheUse("corpus", f"epoch {self.epoch}", hit)],
        )

    @traced(
        "recensio.explain",
        attrs=lambda self, query, k=8, **kw: {
            "k": k,
            "analyze": kw.get("analyze", False),
        },
    )
    async def explain(
        self,
        query: str,
        k: int = 8,
        *,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        pipeline: Pipeline | None = None,
        optimizer: Any = None,
        analyze: bool = False,
    ) -> "Plan":
        """The plan a search would run (`optimizer=None`: the pipeline as given).
        With `analyze`, run it and attach what it did; `plan.hits` are its hits."""
        opt = resolve_optimizer(optimizer if optimizer is not None else self.optimizer)
        ctx = await self.plan_context(pipeline, as_of, scope, known_at)
        plan = await make_plan(opt or Identity(), query, k, ctx)
        if not analyze:
            return plan
        return await execute(plan, ctx, analyze=True)

    def _default_pipeline(self) -> Pipeline:
        pipe = getattr(self, "_pipeline", None)
        if pipe is None:
            pipe = self._pipeline = self.defaults.pipeline()
        return pipe

    def wrap(
        self,
        retriever: Searchable,
        *,
        with_ledger: bool = False,
        oversample: int = 4,
        unknown: str = "keep",
        pushdown: bool | str = "auto",
        translate: Any = None,
    ) -> "WrappedRetriever":
        """Make any `async search(query, k)` retriever point-in-time.

        By default the retriever's own ranking is kept and only records in
        force are returned, so the result is never worse than filtering the
        store by date yourself. How the filter runs (`pushdown`):

        - `"auto"` (default): passed to the retriever as `where=` when its
          `search` accepts `where` and a translator is known: `translate`
          (a callable such as `recensio.filters.to_chroma`, or a dialect name:
          "chroma", "elasticsearch", "qdrant", "recensio") or the retriever's
          own `recensio_translate` attribute. Otherwise (or if the store
          refuses the filter) `k * oversample` candidates are asked for and
          those not in force dropped.
        - `True`: always passed as `where=` (raises if `search` takes no
          `where`); `False`: always filtered afterwards.

        Every hit is checked afterwards either way, and a `known_at` search
        is always filtered afterwards (the store holds validity as known now).
        `with_ledger=True` also fuses the ledger's exact and BM25 channels by
        RRF: it can help (identifiers, rare terms) or hurt (near-identical
        versions); measure it on your data. `describe()` says what runs."""
        return WrappedRetriever(
            self, retriever, with_ledger, oversample, unknown, pushdown, translate
        )

    # -- change sets -------------------------------------------------------------

    async def _changesets(
        self, doc: Document, kind: str, version: Version, at: datetime
    ) -> list[ChangeSet]:
        vmap = await self._vmap(doc.id)
        scopes = sorted({v.scope for v in vmap.values() if v.scope is not None})
        affected = [version.scope] if version.scope is not None else [None, *scopes]
        out = []
        for scope in affected:
            before_t, after_t = at - EPSILON, at
            before = (
                (await self._doc_records(doc, vmap, scope, before_t))
                if scope is None or self._has_overlay(vmap, scope, before_t)
                else ([], [])
            )
            after = (
                (await self._doc_records(doc, vmap, scope, after_t))
                if scope is None or self._has_overlay(vmap, scope, after_t)
                else ([], [])
            )
            on = version.effective_from
            slot_changes = diff_slots(
                _slots_in(vmap, on, scope, before_t),
                _slots_in(vmap, on, scope, after_t),
            )
            out.append(
                self._changeset(doc, kind, version, scope, before, after, slot_changes)
            )
        return out

    def _changeset(
        self,
        doc: Document,
        kind: str,
        version: Version,
        scope: str | None,
        before: tuple[list[Record], list[Edge]],
        after: tuple[list[Record], list[Edge]],
        slot_changes: list[SlotChange] | None = None,
    ) -> ChangeSet:
        b = {r.id: r for r in before[0]}
        a = {r.id: r for r in after[0]}
        cs = ChangeSet(
            id=f"{kind}:{version.id}:{scope or '__global__'}",
            kind=kind,  # type: ignore[arg-type]
            document_id=doc.id,
            document_key=doc.key,
            version_id=version.id,
            version_number=version.number,
            scope=scope,
            valid_from=version.effective_from,
        )
        cs.added = [r for i, r in a.items() if i not in b]
        cs.slots = slot_changes or []
        cs.removed = [i for i in b if i not in a]
        cs.updated = [
            (i, r.valid_to)
            for i, r in a.items()
            if i in b and b[i].valid_to != r.valid_to
        ]
        be = {e.id: e for e in self._edges(b.values()) + before[1]}
        ae = {e.id: e for e in self._edges(a.values()) + after[1]}
        cs.edges_added = [e for i, e in ae.items() if i not in be]
        cs.edges_removed = [i for i in be if i not in ae]
        cs.edges_updated = [
            (i, e.valid_to)
            for i, e in ae.items()
            if i in be and be[i].valid_to != e.valid_to
        ]
        return cs

    def _edges(self, records: Iterable[Record]) -> list[Edge]:
        records = list(records)
        todo = [
            r
            for r in records
            if f"{r.document_id}:{r.segment_id}" not in self._extractions
        ]
        if todo:
            attrs = {"extractor": type(self.extractor).__name__, "records": len(todo)}
            with tracing.span("recensio.extract", "span", attrs) as s:
                mentions = 0
                for r in todo:
                    found = self.extractor.extract(r.text, dict(r.metadata))
                    self._extractions[f"{r.document_id}:{r.segment_id}"] = found
                    mentions += len(getattr(found, "mentions", ()) or ())
                tracing.set_attrs(s, {"mentions": mentions})
        out: list[Edge] = []
        for r in records:
            out.extend(
                edges_for(r, self._extractions[f"{r.document_id}:{r.segment_id}"])
            )
        return out

    async def _emit(
        self, doc: Document, kind: str, version: Version, at: datetime
    ) -> None:
        if self.sinks:
            await apply_all(self.sinks, await self._changesets(doc, kind, version, at))

    @traced(
        "recensio.replay",
        attrs=lambda self, sink, since=None: {
            "sink": type(sink).__name__,
            "since": since,
        },
        result=lambda n: {"changes": n},
    )
    async def replay(self, sink: ChangeSink, since: str | None = None) -> int:
        """Re-emit history to a sink, oldest first (after version `since`, if given).

        Backfills a new index or rebuilds a damaged one. Returns the number of
        change sets applied.
        """
        events: list[tuple[datetime, str, Version]] = []
        for v in await self._store.list_all_versions():
            if v.published_at is not None:
                events.append((v.published_at, ChangeType.PUBLISH.value, v))
            if v.withdrawn_at is not None:
                events.append((v.withdrawn_at, ChangeType.WITHDRAW.value, v))
        events.sort(key=lambda e: (e[0], e[1]))
        if since is not None:
            idx = next(
                (
                    i
                    for i, e in enumerate(events)
                    if e[2].id == since and e[1] == ChangeType.PUBLISH
                ),
                None,
            )
            if idx is None:
                raise NotFound(f"no version {since!r}")
            events = events[idx + 1 :]
        docs: dict[str, Document] = {}
        applied = 0
        for at, kind, v in events:
            doc = docs.get(v.document_id) or await self.get_document_by_id(
                v.document_id
            )
            docs[doc.id] = doc
            for cs in await self._changesets(doc, kind, v, at):
                if not cs.is_empty():
                    await sink.apply(cs)
                    applied += 1
        logger.debug(
            "sink replayed", extra=log_extra(sink=type(sink).__name__, changes=applied)
        )
        return applied

    # -- usage -------------------------------------------------------------------

    def touch(self, segment_ids: Iterable[str], cited: bool = False) -> None:
        """Count retrievals (and citations); written in batches by flush_usage."""
        now = self.clock()
        for sid in segment_ids:
            last, cites = self._usage.get(sid, (now, 0))
            self._usage[sid] = (max(last, now), cites + (1 if cited else 0))

    async def flush_usage(self) -> int:
        usage, self._usage = self._usage, {}
        if usage:
            await self._store.record_usage(usage)
        return len(usage)

    # -- storage: stats, compaction, archive ----------------------------------------

    @traced(
        "recensio.stats",
        result=lambda st: {
            "documents": st.documents,
            "versions": st.versions,
            "bytes": st.bytes,
            "alerts": len(st.alerts),
        },
    )
    async def stats(self) -> LedgerStats:
        docs = await self._store.list_documents()
        versions = await self._store.list_all_versions()
        ops = await self._store.get_ops([v.id for v in versions])
        pins = await self._store.list_pins()
        snaps = await self._store.snapshot_sizes()
        seg_ids = await self._store.all_segment_ids()
        segs = await self._store.get_segments(seg_ids)
        seg_bytes = {i: len(s.text.encode()) for i, s in segs.items()}
        by_doc: dict[str, list[Version]] = defaultdict(list)
        for v in versions:
            by_doc[v.document_id].append(v)
        pinned_versions = {p.version_id for p in pins}
        rows = []
        for d in docs:
            vs = by_doc.get(d.id, [])
            doc_segs = {op.segment_id for v in vs for op in ops.get(v.id, ())}
            doc_snaps = [b for (doc_id, b) in snaps.values() if doc_id == d.id]
            rows.append(
                DocumentStats(
                    id=d.id,
                    key=d.key,
                    versions=len(vs),
                    segments=len(doc_segs),
                    snapshots=len(doc_snaps),
                    bytes=sum(len(ops.get(v.id, ())) for v in vs) * OP_BYTES
                    + sum(seg_bytes.get(s, 0) for s in doc_segs)
                    + sum(doc_snaps),
                    pinned=sum(v.id in pinned_versions for v in vs),
                )
            )
        total = (
            sum(len(o) for o in ops.values()) * OP_BYTES
            + sum(seg_bytes.values())
            + sum(b for _, b in snaps.values())
        )
        cutoff = self.clock() - timedelta(days=28)
        recent = [v for v in versions if v.recorded_at >= cutoff]
        growth = (
            sum(
                len(ops.get(v.id, ())) * OP_BYTES
                + sum(
                    seg_bytes.get(op.segment_id, 0)
                    for op in ops.get(v.id, ())
                    if op.kind == OpType.ADD
                )
                for v in recent
            )
            // 4
        )
        alerts: list[StorageAlert] = []
        t = self.thresholds
        for row in rows:
            if row.versions > t.max_versions_per_document:
                alerts.append(
                    StorageAlert(
                        document=row.key,
                        kind="versions",
                        detail=f"{row.versions} versions (limit {t.max_versions_per_document}); compact",
                    )
                )
        if total > t.max_bytes:
            alerts.append(
                StorageAlert(
                    kind="bytes", detail=f"{total} bytes (limit {t.max_bytes})"
                )
            )
        if growth > t.max_growth_per_week:
            alerts.append(
                StorageAlert(
                    kind="growth",
                    detail=f"{growth} bytes a week (limit {t.max_growth_per_week})",
                )
            )
        for a in alerts:
            logger.warning(
                "storage alert: %s",
                a.kind,
                extra=log_extra(alert=a.kind, bytes=total, documents=len(docs)),
            )
        if self.on_alert:
            for a in alerts:
                self.on_alert(a)
        return LedgerStats(
            documents=len(docs),
            versions=len(versions),
            segments=len(seg_ids),
            snapshots=len(snaps),
            bytes=total,
            pinned=len(pinned_versions & {v.id for v in versions}),
            growth_per_week=growth,
            alerts=alerts,
            by_document=sorted(rows, key=lambda r: -r.bytes),
        )

    def _plan_document(
        self,
        doc: Document,
        vmap: dict[str, Version],
        pinned: set[str],
        policy: RetentionPolicy,
        now: datetime,
    ) -> tuple[list[tuple[list[Version], Version]], list[Version]]:
        """(squash groups as (absorbed, into), leaves to remove)."""
        children: dict[str, list[str]] = defaultdict(list)
        for v in vmap.values():
            for p in v.parents:
                children[p].append(v.id)
        squash_cut = now - timedelta(days=policy.squash_after_days)
        withdrawn_cut = now - timedelta(days=policy.withdrawn_after_days)
        draft_cut = policy.drafts_before(now)

        def stale_invisible(v: Version) -> bool:
            if is_draft(v):
                return v.recorded_at <= draft_cut
            return v.withdrawn_at is not None and v.withdrawn_at <= withdrawn_cut

        def absorbable(p: Version) -> Version | None:
            kids = children.get(p.id, [])
            if p.id in pinned or len(kids) != 1 or len(p.parents) > 1:
                return None
            c = vmap[kids[0]]
            if c.parents != [p.id] or c.scope != p.scope or stale_invisible(c):
                return None
            if stale_invisible(p) and not is_draft(c):
                return c
            same_date = p.effective_from == c.effective_from
            live = is_live(p) and is_live(c)
            settled = (p.published_at or now) <= squash_cut and (
                c.published_at or now
            ) <= squash_cut
            return c if same_date and live and settled else None

        into_of = {p.id: c for p in vmap.values() if (c := absorbable(p)) is not None}
        absorbed_ids = set(into_of)
        groups: list[tuple[list[Version], Version]] = []
        starts = [v for v in vmap.values() if v.id in absorbed_ids]
        starts = [
            v
            for v in starts
            if not any(into_of.get(p) and into_of[p].id == v.id for p in v.parents)
        ]
        for start in sorted(starts, key=lambda v: v.number):
            run = [start]
            target = into_of[start.id]
            while target.id in into_of:
                run.append(target)
                target = into_of[target.id]
            groups.append((run, target))
        leaves = [
            v
            for v in vmap.values()
            if v.id not in pinned
            and not children.get(v.id)
            and v.id not in absorbed_ids
            and stale_invisible(v)
        ]
        return groups, sorted(leaves, key=lambda v: v.number)

    @traced(
        "recensio.compact",
        attrs=lambda self, policy=None, **kw: {"dry_run": kw.get("dry_run", True)},
        result=lambda plan: {
            "squashed": len(plan.squash),
            "evicted": len(plan.evict),
            "bytes_freed": plan.bytes_freed,
            "applied": plan.applied,
        },
    )
    async def compact(
        self,
        policy: RetentionPolicy | None = None,
        *,
        dry_run: bool = True,
        archive: ArchiveSink | str | Path | None = None,
    ) -> CompactionPlan:
        """Plan (and unless dry_run, apply) compaction. See recensio.retention."""
        policy = policy or RetentionPolicy()
        now = self.clock()
        pinned = {p.version_id for p in await self._store.list_pins()}
        plan = CompactionPlan(policy=policy)
        work: list[tuple[Document, dict[str, Version], list, list]] = []
        all_versions = await self._store.list_all_versions()
        ops_all = await self._store.get_ops([v.id for v in all_versions])
        for doc in await self._store.list_documents():
            vmap = await self._vmap(doc.id)
            groups, leaves = self._plan_document(doc, vmap, pinned, policy, now)
            for absorbed, into in groups:
                item = SquashItem(
                    document_id=doc.id,
                    document_key=doc.key,
                    versions=[v.number for v in absorbed],
                    version_ids=[v.id for v in absorbed],
                    into=into.number,
                    into_id=into.id,
                    reason=(
                        "squashed into a later version"
                        if all(is_live(v) for v in absorbed)
                        else "stale draft or withdrawn version absorbed"
                    ),
                )
                plan.squash.append(item)
                plan.archive.append(item)
            for leaf in leaves:
                plan.archive.append(
                    SquashItem(
                        document_id=doc.id,
                        document_key=doc.key,
                        versions=[leaf.number],
                        version_ids=[leaf.id],
                        reason="stale draft" if is_draft(leaf) else "withdrawn",
                    )
                )
            if groups or leaves:
                work.append((doc, vmap, groups, leaves))

        # Simulate the ops after compaction to count what is freed.
        new_ops: dict[str, list[Op]] = {}
        new_snaps: dict[str, list[Placed]] = {}
        deleted: set[str] = set()
        for doc, vmap, groups, leaves in work:
            for absorbed, into in groups:
                first = absorbed[0]
                targets = [into.id] + ([first.parents[0]] if first.parents else [])
                states = await self._states(doc.id, vmap, targets)
                base = states[first.parents[0]] if first.parents else {}
                new_ops[into.id] = ops_between(base, states[into.id])
                new_snaps[into.id] = ordered(states[into.id])
                deleted.update(v.id for v in absorbed)
            deleted.update(v.id for v in leaves)
        kept_ops = {
            vid: new_ops.get(vid, o) for vid, o in ops_all.items() if vid not in deleted
        }
        snaps = await self._store.snapshot_sizes()
        referenced = {op.segment_id for o in kept_ops.values() for op in o}
        snap_states = await self._store.get_snapshots(
            [v for v in snaps if v not in deleted and v not in new_snaps]
        )
        for st in list(snap_states.values()) + list(new_snaps.values()):
            referenced.update(p.segment_id for p in st)
        all_segs = await self._store.all_segment_ids()
        orphans = all_segs - referenced
        seg_texts = await self._store.get_segments(orphans)
        old_rows = sum(len(ops_all.get(v, ())) for v in deleted) + sum(
            len(ops_all.get(v, ())) for v in new_ops
        )
        new_rows = sum(len(o) for o in new_ops.values())
        plan.rows_freed = max(0, old_rows - new_rows) + len(orphans)
        plan.bytes_freed = (
            max(0, old_rows - new_rows) * OP_BYTES
            + sum(len(s.text.encode()) for s in seg_texts.values())
            + sum(b for v, (_, b) in snaps.items() if v in deleted)
        )

        # Stale retirement from the hot index.
        evict, evict_edges = await self._stale_records(policy, now)
        plan.evict = evict
        orphan_edges = len(
            [
                e
                for r in await self.records()
                if r.segment_id in orphans
                for e in self._edges([r])
            ]
        )
        plan.purge = PurgeCounts(
            segments=len(orphans), edges=evict_edges + orphan_edges, vectors=len(evict)
        )
        if dry_run:
            return plan

        sink = ArchiveSink(archive) if isinstance(archive, (str, Path)) else archive
        async with self._lock:
            for doc, _vmap, groups, leaves in work:
                for absorbed, into in groups:
                    await self._squash(
                        doc,
                        absorbed,
                        into,
                        new_ops[into.id],
                        new_snaps[into.id],
                        ops_all,
                        sink,
                    )
                for leaf in leaves:
                    await self._remove_leaf(doc, leaf, ops_all, sink)
            if orphans:
                await self._store.delete_segments(orphans)
            self._changed()
        if orphans and self.sinks:
            await apply_all(
                self.sinks,
                [
                    ChangeSet(
                        id=f"purge:{now.isoformat()}",
                        kind=ChangeType.PURGE.value,
                        purged_segments=sorted(orphans),
                    )
                ],
            )
        if evict and self.sinks:
            await apply_all(
                self.sinks,
                [
                    ChangeSet(
                        id=f"evict:{now.isoformat()}",
                        kind=ChangeType.EVICT.value,
                        removed=evict,
                    )
                ],
            )
        plan.applied = True
        logger.debug(
            "compaction applied",
            extra=log_extra(
                squashed=len(plan.squash),
                evicted=len(plan.evict),
                bytes_freed=plan.bytes_freed,
                rows_freed=plan.rows_freed,
            ),
        )
        return plan

    async def _stale_records(
        self, policy: RetentionPolicy, now: datetime
    ) -> tuple[list[str], int]:
        usage = await self._store.get_usage()
        usage.update(self._usage)
        closed_before = (
            now - timedelta(days=policy.retire_superseded_after_days)
        ).date()
        idle_before = now - timedelta(days=policy.retire_idle_days)
        scopes = sorted(
            {
                v.scope
                for v in await self._store.list_all_versions()
                if v.scope is not None
            }
        )
        out: list[str] = []
        edges = 0
        for scope in [None, *scopes]:
            for r in await self.records(scope):
                if r.valid_to is None or r.valid_to > closed_before or r.id in out:
                    continue
                last, cites = usage.get(r.segment_id, (None, 0))
                if cites or (last is not None and last > idle_before):
                    continue
                out.append(r.id)
                edges += len(self._edges([r]))
        return out, edges

    def _archive_entry(
        self,
        kind: str,
        doc: Document,
        versions: list[Version],
        ops_all,
        into=None,
        into_ops=None,
    ) -> dict[str, Any]:
        return {
            "kind": kind,
            "document": doc.model_dump(mode="json"),
            "versions": [
                {
                    "version": v.model_dump(mode="json"),
                    "ops": [o.model_dump() for o in ops_all.get(v.id, [])],
                }
                for v in versions
            ],
            "into": (
                {
                    "version": into.model_dump(mode="json"),
                    "ops": [o.model_dump() for o in into_ops],
                }
                if into is not None
                else None
            ),
        }

    async def _squash(
        self,
        doc: Document,
        absorbed: list[Version],
        into: Version,
        ops: list[Op],
        state: list[Placed],
        ops_all: Mapping[str, list[Op]],
        sink: ArchiveSink | None,
    ) -> None:
        if sink is not None:
            entry = self._archive_entry(
                "squash", doc, absorbed, ops_all, into, ops_all.get(into.id, [])
            )
            entry["segments"] = await self._segment_dump(absorbed, ops_all)
            sink.write(entry)
        recorded = [v.published_at or v.recorded_at for v in absorbed] + [
            into.published_at or into.recorded_at
        ]
        recorded += [v.withdrawn_at for v in absorbed if v.withdrawn_at]
        info = {
            "numbers": [v.number for v in absorbed]
            + list((into.compacted or {}).get("numbers", [])),
            "recorded_from": min(recorded).isoformat(),
            "recorded_to": max(recorded).isoformat(),
        }
        updated = into.model_copy(
            update={
                "parents": list(absorbed[0].parents),
                "compacted": info,
                "added": sum(o.kind == OpType.ADD for o in ops),
                "removed": sum(o.kind == OpType.REMOVE for o in ops),
                "moved": sum(o.kind == OpType.MOVE for o in ops),
                "depth": 0,
                "ops_since_snapshot": 0,
            }
        )
        await self._store.replace_ops(into.id, ops)
        await self._store.update_version(updated)
        await self._store.put_snapshot(into.id, doc.id, state)
        await self._store.delete_versions([v.id for v in absorbed])
        await self._store.add_tombstone(
            Tombstone(
                document_id=doc.id,
                into=into.id,
                numbers=[v.number for v in absorbed],
                version_ids=[v.id for v in absorbed],
                recorded_from=min(recorded),
                recorded_to=max(recorded),
                reason="squashed",
                hashes={v.id: v.hash for v in absorbed},
                events=[e for v in absorbed for e in v.events],
            )
        )

    async def _remove_leaf(
        self,
        doc: Document,
        leaf: Version,
        ops_all: Mapping[str, list[Op]],
        sink: ArchiveSink | None,
    ) -> None:
        if sink is not None:
            entry = self._archive_entry("remove", doc, [leaf], ops_all)
            entry["segments"] = await self._segment_dump([leaf], ops_all)
            sink.write(entry)
        start = leaf.published_at or leaf.recorded_at
        await self._store.delete_versions([leaf.id])
        await self._store.add_tombstone(
            Tombstone(
                document_id=doc.id,
                into=None,
                numbers=[leaf.number],
                version_ids=[leaf.id],
                recorded_from=start,
                recorded_to=leaf.withdrawn_at or start,
                reason=leaf.status,
                hashes={leaf.id: leaf.hash},
                events=list(leaf.events),
            )
        )

    async def _segment_dump(
        self, versions: list[Version], ops_all: Mapping[str, list[Op]]
    ) -> list[dict[str, Any]]:
        ids = {op.segment_id for v in versions for op in ops_all.get(v.id, ())}
        segs = await self._store.get_segments(ids)
        return [s.model_dump() for s in segs.values()]

    # -- ranges and bisect ----------------------------------------------------------

    @traced(
        "recensio.history_range",
        attrs=lambda self, document, start, end, **kw: {
            "document": document,
            "start": start,
            "end": end,
            "scope": kw.get("scope"),
        },
        result=lambda h: {"transitions": len(h.transitions)},
    )
    async def history_range(
        self,
        document: str,
        start: date,
        end: date,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> timeline.RangeHistory:
        """How `document` changed from `start` to `end` (exclusive): what was
        in force on `start`, then each transition (added, removed, changed)
        on the date it took effect. See `recensio.timeline`."""
        return await timeline.history_range(self, document, start, end, scope, known_at)

    @traced(
        "recensio.search_range",
        attrs=lambda self, query, start, end, k=8, **kw: {
            "start": start,
            "end": end,
            "k": k,
            "scope": kw.get("scope"),
        },
        result=lambda out: {"lineages": len(out)},
    )
    async def search_range(
        self,
        query: str,
        start: date,
        end: date,
        k: int = 8,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> list[timeline.Lineage]:
        """Search everything in force at some point from `start` to `end`
        (exclusive), grouped by lineage: a segment and what took its place,
        oldest first. The `k` best lineages."""
        return await timeline.search_range(self, query, start, end, k, scope, known_at)

    async def links(
        self,
        document: str,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> list[Link]:
        """The links of `document`'s version in force on `as_of` (None: the
        latest), as known at `known_at`."""
        return await linkmod.links(self, document, as_of, scope, known_at)

    async def backlinks(
        self,
        document: str,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> list[linkmod.Backlink]:
        """Documents whose version in force on `as_of` links to `document`."""
        return await linkmod.backlinks(self, document, as_of, scope, known_at)

    @traced(
        "recensio.stale",
        attrs=lambda self, as_of=None, scope=None, known_at=None: {
            "as_of": as_of,
            "scope": scope,
        },
        result=lambda out: {"stale": len(out)},
    )
    async def stale(
        self,
        as_of: date | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> list[linkmod.StaleLink]:
        """Links pinned to a version of their target that is no longer the
        one in force on `as_of`, as known at `known_at`."""
        return await linkmod.stale(self, as_of, scope, known_at)

    @traced(
        "recensio.bisect",
        attrs=lambda self, check, **kw: {
            "document": kw.get("document"),
            "over": str(kw.get("over", "valid")),
            "exhaustive": kw.get("exhaustive", False),
        },
        result=lambda r: {"points": r.points, "steps": r.steps, "flips": len(r.flips)},
    )
    async def bisect(
        self,
        check: timeline.Check,
        *,
        document: str | None = None,
        query: str | None = None,
        k: int = 8,
        over: timeline.Axis | str = timeline.Axis.VALID,
        start: timeline.Point | None = None,
        end: timeline.Point | None = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        as_of: date | None = None,
        exhaustive: bool = False,
    ) -> timeline.BisectResult:
        """The first point where `check(answer)` changes.

        The answer is `resolve(document)` or `search(query, k)` at each
        point. `over="valid"`: the dates the answer can change, as known at
        `known_at`. `over="known"`: the moments versions were published or
        withdrawn, as of `as_of`. Binary search assumes the result flips
        once in the range; `exhaustive=True` checks every point and returns
        every flip. See `recensio.timeline`."""
        return await timeline.bisect(
            self,
            check,
            document=document,
            query=query,
            k=k,
            over=over,
            start=start,
            end=end,
            scope=scope,
            known_at=known_at,
            as_of=as_of,
            exhaustive=exhaustive,
        )

    @traced(
        "recensio.lint",
        attrs=lambda self, scope=None, **kw: {
            "scope": scope,
            "document": kw.get("document"),
        },
        result=lambda out: {"findings": len(out)},
    )
    async def lint(
        self,
        scope: str | None = None,
        *,
        document: str | None = None,
        rules: Iterable[str | TimelineRule | type[TimelineRule]] | None = None,
        policy: RetentionPolicy | None = None,
    ) -> list[Finding]:
        """Check the timeline of every document `scope` sees (or one
        `document`): same-date versions where neither corrects the other,
        versions that never apply, pins on withdrawn versions, drafts older
        than `policy` keeps them. `rules` are names, instances or classes;
        default every registered rule. Errors first. See `recensio.lint`."""
        return await lint_timeline(
            self, scope, document=document, rules=rules, policy=policy
        )

    # -- the hash chain -------------------------------------------------------------

    @traced("recensio.seal_history", result=lambda n: {"sealed": n})
    async def seal_history(self) -> int:
        """Hash every version that has no hash yet (history written before the
        chain, or since, on top of it), parents first. Returns how many.

        Events are never invented for the past: versions published before a
        document's first event are counted as `before_chain` by
        `verify_chain`, not given events now."""
        sealed = 0
        async with self._lock:
            for doc in await self._store.list_documents():
                vmap = await self._vmap(doc.id)
                todo = sorted(
                    (v for v in vmap.values() if v.hash is None),
                    key=lambda v: v.number,
                )
                if not todo:
                    continue
                ops = await self._store.get_ops([v.id for v in todo])
                texts = await self._added_texts(ops)
                for v in todo:
                    if any(p not in vmap for p in v.parents):
                        continue
                    h = await self._version_hash(v, vmap, ops.get(v.id, []), texts)
                    if h is None:
                        continue
                    vmap[v.id] = v.model_copy(update={"hash": h})
                    await self._store.update_version(vmap[v.id])
                    sealed += 1
        logger.debug("history sealed", extra=log_extra(versions=sealed))
        return sealed

    async def _added_texts(self, ops: Mapping[str, list[Op]]) -> dict[str, str]:
        added = {
            o.segment_id for vops in ops.values() for o in vops if o.kind == OpType.ADD
        }
        stored = await self._store.get_segments(added)
        return {i: s.text for i, s in stored.items()}

    @traced(
        "recensio.verify_chain",
        result=lambda r: {"ok": r.ok, "breaks": len(r.breaks)},
    )
    async def verify_chain(
        self,
        document: str | None = None,
        scope: str | None = None,
        archive: str | Path | None = None,
    ) -> chain.ChainReport:
        """Recompute the hash chain: every version's hash and every
        document's event chain. `document` (a key or id) checks one;
        `archive`, the compaction archive, lets compacted versions be checked
        too. The report names every break; `report.ok` is True when none."""
        index = _archive_index(archive) if archive is not None else None
        docs = (
            [await self.get_document(document, scope)]
            if document is not None
            else await self._store.list_documents()
        )
        report = chain.ChainReport()
        for doc in docs:
            versions = await self._store.list_versions(doc.id)
            ops = await self._store.get_ops([v.id for v in versions])
            report.documents.append(
                chain.check_document(
                    doc.id,
                    versions,
                    ops,
                    await self._added_texts(ops),
                    await self._store.list_tombstones(doc.id),
                    index,
                    key=doc.key,
                )
            )
        return report

    @traced("recensio.restore", result=lambda n: {"versions": n})
    async def restore(self, archive: str | Path) -> int:
        """Put archived versions back (verifying the hash chain). Returns how many."""
        restored = 0
        tombstones = await self._store.list_tombstones()
        async with self._lock:
            for line in read_archive(archive):
                entry = line["entry"]
                await self._store.add_segments(
                    SegmentRecord(**s) for s in entry.get("segments", [])
                )
                if await self._store.get_document(entry["document"]["id"]) is None:
                    await self._store.add_document(Document(**entry["document"]))
                ids = []
                for item in entry["versions"]:
                    v = Version(**item["version"])
                    ids.append(v.id)
                    if await self._store.get_version(v.id) is None:
                        await self._store.add_version(
                            v, [Op(**o) for o in item["ops"]], []
                        )
                        restored += 1
                if entry.get("into"):
                    into = Version(**entry["into"]["version"])
                    # keep the events it gained after the squash: the chain
                    # runs on from them
                    now_into = await self._store.get_version(into.id)
                    if now_into is not None:
                        seen = {e.seq for e in into.events}
                        into.events += [e for e in now_into.events if e.seq not in seen]
                    await self._store.update_version(into)
                    await self._store.replace_ops(
                        into.id, [Op(**o) for o in entry["into"]["ops"]]
                    )
                    await self._store.delete_snapshots([into.id])
                for t in tombstones:
                    if set(t.version_ids) == set(ids):
                        await self._store.delete_tombstone(t.id)
            self._changed()
        logger.debug("archive restored", extra=log_extra(versions=restored))
        return restored


def _archive_index(path: str | Path) -> chain.ArchiveIndex:
    """A compaction archive's versions (each as first archived) and texts."""
    index = chain.ArchiveIndex()
    for line in read_archive(path):
        entry = line["entry"]
        for seg in entry.get("segments", []):
            index.texts.setdefault(seg["id"], seg["text"])
        items = list(entry.get("versions", []))
        if entry.get("into"):
            items.append(entry["into"])
        for item in items:
            v = Version(**item["version"])
            index.versions.setdefault(
                v.id, chain.Archived(v, [Op(**o) for o in item["ops"]])
            )
    return index


def _resolution_attrs(res: "Resolution | None") -> dict[str, Any]:
    if res is None:
        return {"found": False}
    return {
        "found": True,
        "document_id": res.document.id,
        "version.id": res.version.id,
        "version.number": res.version.number,
        "version.effective_from": res.version.effective_from,
        "merged_with": res.merged_with.number if res.merged_with else None,
        "conflict": bool(res.conflict),
        "compacted": res.compacted,
        "segments": len(res.segments),
    }


class WrappedRetriever:
    """Any retriever, made point-in-time and version-aware by the ledger."""

    def __init__(
        self,
        ledger: Ledger,
        retriever: Searchable,
        with_ledger: bool = False,
        oversample: int = 4,
        unknown: str = "keep",
        pushdown: bool | str = "auto",
        translate: Any = None,
    ) -> None:
        self.ledger = ledger
        self.with_ledger = with_ledger
        self.pipeline = external(
            retriever,
            with_ledger=with_ledger,
            pushdown=pushdown,
            translate=translate,
            oversample=oversample,
            filter=PointInTime(unknown),
        )

    def describe(self) -> dict[str, Any]:
        """What a search runs: the channels, whether they are fused, and where
        the point-in-time filter runs (`filter`)."""
        channel = self.pipeline.channels[0]
        return {
            "mode": "fusion (rrf)" if self.with_ledger else "retriever only",
            "channels": [c.name for c in self.pipeline.channels],
            "filter": channel.mode(),
            "oversample": self.pipeline.oversample,
        }

    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> list[Hit]:
        corpus = await self.ledger.corpus(scope, known_at, cached=True)
        return await self.pipeline.search(
            query, k, corpus=corpus, as_of=as_of, scope=scope, known_at=known_at
        )


def _expiry(
    first: Version | None,
    effective_from: date,
    expires_on: date | None,
    on_expiry: ExpiryFallback | str | None,
    *,
    explicit: bool,
) -> tuple[date | None, str]:
    """(expires_on, on_expiry) for a new version; see `Ledger._write`."""
    fallback = ExpiryFallback(on_expiry) if on_expiry is not None else None
    inherits = (
        expires_on is None
        and not explicit
        and first is not None
        and first.expires_on is not None
        and first.expires_on > effective_from
    )
    if inherits:
        expires_on = first.expires_on  # type: ignore[union-attr]
        fallback = fallback or ExpiryFallback(first.on_expiry)  # type: ignore[union-attr]
    if expires_on is not None and expires_on <= effective_from:
        raise InvalidOps(
            f"expires_on ({expires_on.isoformat()}) must be after effective_from "
            f"({effective_from.isoformat()})"
        )
    return expires_on, (fallback or ExpiryFallback.PREVIOUS).value


def _norm_links(links: Sequence[Link | Mapping[str, Any]]) -> list[Link]:
    """Links as `Link`s, sorted, without duplicates."""
    parsed = [x if isinstance(x, Link) else Link.model_validate(x) for x in links]
    return sorted({x.sort_key(): x for x in parsed}.values(), key=Link.sort_key)


def _slots_in(
    vmap: Mapping[str, Version],
    as_of: date | None,
    scope: str | None,
    known_at: datetime | None,
) -> list[Slot]:
    """The slots in force on `as_of` as known at `known_at`, expired ones left out."""
    choice = choose(vmap, as_of, scope, known_at)
    if choice is None:
        return []
    out = choice.primary.slots
    if choice.other is not None:
        # an overlay on a newer global version: per slot, the overlay's
        # changes over the newer global slots (the overlay wins a clash)
        base = lowest_common_ancestor(vmap, choice.primary.id, choice.other.id)
        out = merge_slots(
            vmap[base].slots if base else [],
            choice.primary.slots,
            choice.other.slots,
            resolved=[s.name for s in choice.primary.slots]
            + [s.name for s in choice.other.slots],
        )
    return live_slots(out, as_of)


# how many text hits a slot question looks at to rank documents
SLOT_DEPTH = 20


def _slot_hit(
    doc: Document,
    slot: Slot,
    vmap: Mapping[str, Version],
    on: date | None,
    scope: str | None,
    known_at: datetime | None,
    ctx: Context,
) -> Hit:
    """A hit for `slot`: the record of the segment it was read from, when that
    is in force, else the slot on its own."""
    if slot.source and ctx.corpus is not None:
        for rec in ctx.corpus.records.values():
            if (
                rec.document_id == doc.id
                and rec.segment_id == slot.source
                and ctx.record_valid(rec)
            ):
                hit = Hit.from_record(rec, 1.0, "slot")
                hit.slot = slot
                return hit
    choice = choose(vmap, on, scope, known_at)
    version = choice.primary if choice else None
    unit = f" {slot.unit}" if slot.unit else ""
    return Hit(
        id=f"slot:{doc.id}:{slot.name}",
        text=f"{slot.name}: {slot.value}{unit}",
        score=1.0,
        why=["slot"],
        channel_scores={"slot": 1.0},
        document_id=doc.id,
        document_key=doc.key,
        version_id=version.id if version else "",
        version_number=version.number if version else None,
        valid_from=version.effective_from if version else None,
        scope=version.scope if version else None,
        slot=slot,
    )
