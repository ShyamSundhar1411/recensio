"""Impact analysis: what a draft (or any version) would change, before it ships.

    report = await impact(ledger, "refund-policy", draft.id,
                          saved_queries=["refund window", "late returns"])
    print(report.summary())

Read-only. For one version of one document, against its first parent:

- the segments it adds, removes and moves;
- the entities whose defining segments change (and those it only mentions);
- graph neighbours of those entities, one or two hops away, over edges in
  force on the version's `effective_from` (each with the path that reached it);
- pinned versions of the document it would supersede on or after
  `effective_from`, with each pin's reason and ref, so a host can re-check
  the decisions that relied on them;
- for saved queries, the top-k results the day before and the day of
  `effective_from`, and whether they change.

A draft is analysed as if it were published now. Everything here uses the
ledger's public API; nothing is written.
"""

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping, Sequence

from pydantic import BaseModel, Field

from recensio import tracing
from recensio.ledger import Ledger, NotFound
from recensio.lifecycle import VersionStatus
from recensio.links import linking
from recensio.model import Document, Link, SegmentRecord, SegmentView, Version
from recensio.records import Record, record_id
from recensio.resolve import boundaries, choose
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.pipeline import Pipeline, hybrid_graph

DAY = timedelta(days=1)


class SegmentChange(BaseModel):
    segment_id: str
    text: str
    key: str | None = None
    order_key: str = ""


class EntityChange(BaseModel):
    """An entity named by changed segments, and how."""

    entity: str
    defining: bool = Field(
        description="A changed segment defines it (not only mentions it)"
    )
    added: list[str] = Field(
        default_factory=list, description="Added segments that name it"
    )
    removed: list[str] = Field(
        default_factory=list, description="Removed segments that name it"
    )


class Neighbour(BaseModel):
    """A node reached from a changed entity over edges in force on the date."""

    node: str
    kind: str = Field(description='"entity" or "segment"')
    hops: int
    start: str = Field(description="The changed entity the walk started from")
    path: list[tuple[str, str, str]] = Field(default_factory=list)
    document_id: str | None = None
    document_key: str | None = None
    segment_id: str | None = None
    text: str | None = None
    same_document: bool = False


class PinImpact(BaseModel):
    """A pinned version that would stop being in force over some dates."""

    pin_id: str
    version_id: str
    version_number: int
    reason: str
    ref: str | None = None
    pinned_at: datetime
    affected_from: date
    affected_until: date | None = Field(
        None, description="Exclusive; None while open-ended"
    )
    replaced_by: int | None = Field(
        None, description="Version number in force instead on affected_from"
    )


class Dependent(BaseModel):
    """A document that links to the changed one, on the version's effective date."""

    document_id: str
    document_key: str
    version_id: str
    version_number: int
    link: Link
    stale: bool = Field(
        False,
        description="Pinned to a version that this one would take out of force",
    )


class SavedQuery(BaseModel):
    """A query a host cares about. `offset_days` shifts both dates it is run at."""

    text: str
    k: int = 5
    offset_days: int = 0
    name: str | None = None


class HitRef(BaseModel):
    rank: int
    document_id: str
    document_key: str
    segment_id: str
    version_number: int | None = None
    text: str

    @property
    def identity(self) -> tuple[str, str]:
        return (self.document_id, self.segment_id)


class QueryImpact(BaseModel):
    query: str
    name: str | None = None
    before_date: date
    at_date: date
    before: list[HitRef]
    after: list[HitRef]
    changed: bool = Field(description="Membership or order of the top-k differs")
    entered: list[HitRef] = Field(default_factory=list)
    left: list[HitRef] = Field(default_factory=list)


class ImpactReport(BaseModel):
    document_id: str
    document_key: str
    title: str
    version_id: str
    version_number: int
    status: str
    effective_from: date
    scope: str | None = None
    parent_id: str | None = None
    parent_number: int | None = None
    added: list[SegmentChange] = Field(default_factory=list)
    removed: list[SegmentChange] = Field(default_factory=list)
    moved: list[SegmentChange] = Field(default_factory=list)
    entities: list[EntityChange] = Field(
        default_factory=list, description="Entities whose defining segments changed"
    )
    mentioned: list[EntityChange] = Field(
        default_factory=list, description="Entities only mentioned by changed segments"
    )
    neighbours: list[Neighbour] = Field(default_factory=list)
    pins: list[PinImpact] = Field(default_factory=list)
    dependents: list[Dependent] = Field(
        default_factory=list, description="Documents that link to this one"
    )
    queries: list[QueryImpact] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.removed or self.moved)

    def summary(self) -> str:
        parent = f"v{self.parent_number}" if self.parent_number else "nothing"
        lines = [
            f"{self.document_key} v{self.version_number} ({self.status}), "
            f"in force from {self.effective_from.isoformat()}, against {parent}:",
            f"  {len(self.added)} added, {len(self.removed)} removed, "
            f"{len(self.moved)} moved segment(s).",
        ]
        if self.entities:
            lines.append(
                "  Definitions changed: "
                + ", ".join(e.entity for e in self.entities)
                + "."
            )
        if self.mentioned:
            lines.append(
                "  Mentions changed: "
                + ", ".join(e.entity for e in self.mentioned)
                + "."
            )
        if self.neighbours:
            lines.append(f"  {len(self.neighbours)} graph neighbour(s) reached:")
            for n in self.neighbours[:10]:
                where = (
                    f"{n.document_key}#{(n.segment_id or '')[:8]}"
                    if n.kind == "segment"
                    else n.node
                )
                lines.append(f"    - {where} ({n.hops} hop(s) from {n.start})")
            if len(self.neighbours) > 10:
                lines.append(f"    ... and {len(self.neighbours) - 10} more")
        if self.pins:
            lines.append(f"  {len(self.pins)} pinned version(s) superseded:")
            for p in self.pins:
                until = p.affected_until.isoformat() if p.affected_until else "open"
                ref = f" [{p.ref}]" if p.ref else ""
                lines.append(
                    f"    - v{p.version_number}: {p.reason}{ref}, "
                    f"from {p.affected_from.isoformat()} until {until}"
                )
        else:
            lines.append("  No pinned version is superseded.")
        if self.dependents:
            stale = sum(d.stale for d in self.dependents)
            lines.append(
                f"  {len(self.dependents)} document(s) link here"
                + (f", {stale} pinned link(s) made stale:" if stale else ":")
            )
            for d in self.dependents:
                mark = " (stale)" if d.stale else ""
                lines.append(f"    - {d.document_key} {d.link.relation}{mark}")
        for q in self.queries:
            label = q.name or q.query
            if q.changed:
                lines.append(
                    f"  Query {label!r}: top-{len(q.after) or len(q.before)} changes "
                    f"({len(q.entered)} in, {len(q.left)} out) between "
                    f"{q.before_date.isoformat()} and {q.at_date.isoformat()}."
                )
            else:
                lines.append(f"  Query {label!r}: unchanged.")
        return "\n".join(lines)


# -- helpers -----------------------------------------------------------------------


def record_metadata(ledger: Ledger, doc: Document, seg: SegmentRecord) -> dict:
    """The metadata the ledger gives a record of this segment (public attributes)."""
    md: dict[str, Any] = {"kind": doc.kind}
    if doc.metadata.get("entity"):
        md["entity"] = doc.metadata["entity"]
    if doc.metadata.get(ledger.basis_field):
        md[ledger.basis_field] = doc.metadata[ledger.basis_field]
    if ledger.record_metadata is not None:
        md.update(ledger.record_metadata(doc, seg))
    return md


def _change(s: SegmentView) -> SegmentChange:
    return SegmentChange(
        segment_id=s.segment_id, text=s.text, key=s.key, order_key=s.order_key
    )


def _timelines(
    vmap: Mapping[str, Version], target: Version, now: datetime
) -> tuple[dict[str, Version], dict[str, Version]]:
    """The document without the target, and with it published."""
    hidden = target.model_copy(
        update={
            "status": VersionStatus.DRAFT.value,
            "published_at": None,
            "withdrawn_at": None,
        }
    )
    shown = target.model_copy(
        update={
            "status": VersionStatus.PUBLISHED.value,
            "published_at": target.published_at or now,
            "withdrawn_at": None,
        }
    )
    return {**vmap, target.id: hidden}, {**vmap, target.id: shown}


def _boundaries(vmaps: Iterable[Mapping[str, Version]], scope: str | None) -> list:
    return sorted({d for vmap in vmaps for d in boundaries(vmap, scope)})


def _pins_superseded(
    pins: Sequence[Any],
    before: Mapping[str, Version],
    after: Mapping[str, Version],
    target: Version,
    scope: str | None,
) -> list[PinImpact]:
    bounds = _boundaries([before, after], scope)
    spans = [
        (d, bounds[i + 1] if i + 1 < len(bounds) else None)
        for i, d in enumerate(bounds)
    ]
    out = []
    for pin in pins:
        if pin.version_id == target.id or pin.version_id not in before:
            continue
        hit: list[tuple[date, date | None, Version | None]] = []
        for start, end in spans:
            if end is not None and end <= target.effective_from:
                continue
            was = choose(before, start, scope)
            now = choose(after, start, scope)
            if was is None or was.primary.id != pin.version_id:
                continue
            if now is not None and now.primary.id == pin.version_id:
                continue
            hit.append((start, end, now.primary if now else None))
        if not hit:
            continue
        pinned = before[pin.version_id]
        out.append(
            PinImpact(
                pin_id=pin.id,
                version_id=pin.version_id,
                version_number=pinned.number,
                reason=pin.reason,
                ref=pin.ref,
                pinned_at=pin.created_at,
                affected_from=max(hit[0][0], target.effective_from),
                affected_until=hit[-1][1],
                replaced_by=hit[0][2].number if hit[0][2] else None,
            )
        )
    return out


async def _entities(
    ledger: Ledger, doc: Document, added: list[SegmentView], removed: list[SegmentView]
) -> tuple[list[EntityChange], list[EntityChange]]:
    found: dict[str, EntityChange] = {}
    for side, views in (("added", added), ("removed", removed)):
        for s in views:
            seg = SegmentRecord(id=s.segment_id, text=s.text, key=s.key)
            extraction = ledger.extractor.extract(
                s.text, record_metadata(ledger, doc, seg)
            )
            for m in extraction.mentions:
                e = found.setdefault(
                    m.entity, EntityChange(entity=m.entity, defining=False)
                )
                e.defining = e.defining or m.relation == "defines"
                bucket = getattr(e, side)
                if s.segment_id not in bucket:
                    bucket.append(s.segment_id)
    ordered = sorted(found.values(), key=lambda e: e.entity)
    return [e for e in ordered if e.defining], [e for e in ordered if not e.defining]


def _walk(
    corpus: Corpus,
    starts: Sequence[str],
    on: date,
    scope: str | None,
    hops: int,
    document_id: str,
    changed: set[str],
) -> list[Neighbour]:
    graph = corpus.graph
    f = corpus.filter(on, scope)
    cache: dict[str, bool] = {}

    def valid(edge: Any) -> bool:
        ok = cache.get(edge.record_id)
        if ok is None:
            rec = corpus.record(edge.record_id)
            ok = rec is not None and corpus.valid(rec, f)
            cache[edge.record_id] = ok
        return ok

    def label(node: str) -> str:
        if node.startswith("rec:"):
            r = corpus.record(node[4:])
            if r is not None:
                return f"{r.document_key or r.document_id}#{r.segment_id[:8]}"
        return node

    seen: dict[str, Neighbour] = {}
    for start in starts:
        frontier: dict[str, list[tuple[str, str, str]]] = {start: []}
        visited = {start}
        for depth in range(1, hops + 1):
            nxt: dict[str, list[tuple[str, str, str]]] = {}
            for node, path in frontier.items():
                for other, relation, _ in graph.neighbours(node, valid):
                    if other in visited:
                        continue
                    visited.add(other)
                    nxt[other] = path + [(label(node), relation, label(other))]
            for node, path in nxt.items():
                if node in starts or node in seen:
                    continue
                if node.startswith("rec:"):
                    rec = corpus.record(node[4:])
                    if rec is None:
                        continue
                    if rec.document_id == document_id and rec.segment_id in changed:
                        continue
                    seen[node] = Neighbour(
                        node=node,
                        kind="segment",
                        hops=depth,
                        start=start,
                        path=path,
                        document_id=rec.document_id,
                        document_key=rec.document_key,
                        segment_id=rec.segment_id,
                        text=rec.text,
                        same_document=rec.document_id == document_id,
                    )
                else:
                    seen[node] = Neighbour(
                        node=node, kind="entity", hops=depth, start=start, path=path
                    )
            frontier = nxt
    return sorted(seen.values(), key=lambda n: (n.hops, n.kind, n.node))


async def _corpus_at(
    ledger: Ledger,
    doc: Document,
    timeline: Mapping[str, Version],
    on: date,
    scope: str | None,
    others: list[Record],
    overlaid: set[str],
    cache: dict,
) -> Corpus:
    """Every other document as stored, plus this one as the timeline has it on `on`."""
    records = list(others)
    choice = choose(timeline, on, scope)
    if choice is not None:
        version = choice.primary
        views = await ledger.materialise(version.id)
        rec_scope = scope if scope is not None and doc.id in overlaid else None
        for s in views:
            seg = SegmentRecord(id=s.segment_id, text=s.text, key=s.key)
            records.append(
                Record(
                    id=record_id(doc.id, rec_scope, s.segment_id, on),
                    text=s.text,
                    scope=rec_scope,
                    valid_from=on,
                    valid_to=on + DAY,
                    document_id=doc.id,
                    document_key=doc.key,
                    segment_id=s.segment_id,
                    version_id=version.id,
                    version_number=version.number,
                    order_key=s.order_key,
                    metadata=record_metadata(ledger, doc, seg),
                )
            )
    return Corpus(
        records,
        extractor=ledger.extractor,
        overlaid={scope: overlaid} if scope else None,
        basis_field=ledger.basis_field,
        extraction_cache=cache,
        windows=getattr(ledger, "windows", None),
    )


def _saved(q: str | SavedQuery | Mapping[str, Any]) -> SavedQuery:
    if isinstance(q, SavedQuery):
        return q
    if isinstance(q, str):
        return SavedQuery(text=q)
    return SavedQuery.model_validate(q)


async def _queries(
    ledger: Ledger,
    doc: Document,
    after: Mapping[str, Version],
    target: Version,
    scope: str | None,
    queries: Sequence[SavedQuery],
    pipeline: Pipeline,
) -> list[QueryImpact]:
    if not queries:
        return []
    others = [r for r in await ledger.records(scope) if r.document_id != doc.id]
    overlaid = await ledger.overlaid(scope) if scope else set()
    cache: dict = {}
    corpora: dict[date, Corpus] = {}

    async def corpus(on: date) -> Corpus:
        if on not in corpora:
            corpora[on] = await _corpus_at(
                ledger, doc, after, on, scope, others, overlaid, cache
            )
        return corpora[on]

    def refs(hits: Sequence[Any]) -> list[HitRef]:
        return [
            HitRef(
                rank=i + 1,
                document_id=h.document_id,
                document_key=h.document_key,
                segment_id=h.segment_id,
                version_number=h.version_number,
                text=h.text,
            )
            for i, h in enumerate(hits)
        ]

    out = []
    for q in queries:
        at = target.effective_from + timedelta(days=q.offset_days)
        before = at - DAY
        b = refs(
            await pipeline.search(
                q.text, q.k, corpus=await corpus(before), as_of=before, scope=scope
            )
        )
        a = refs(
            await pipeline.search(
                q.text, q.k, corpus=await corpus(at), as_of=at, scope=scope
            )
        )
        b_ids = [r.identity for r in b]
        a_ids = [r.identity for r in a]
        out.append(
            QueryImpact(
                query=q.text,
                name=q.name,
                before_date=before,
                at_date=at,
                before=b,
                after=a,
                changed=b_ids != a_ids,
                entered=[r for r in a if r.identity not in b_ids],
                left=[r for r in b if r.identity not in a_ids],
            )
        )
    return out


# -- entry point --------------------------------------------------------------------


async def impact(
    ledger: Ledger,
    document_id: str,
    draft_or_version_id: str,
    scope: str | None = None,
    saved_queries: Sequence[str | SavedQuery | Mapping[str, Any]] | None = None,
    *,
    hops: int = 2,
    pipeline: Pipeline | None = None,
) -> ImpactReport:
    """What `draft_or_version_id` changes against its first parent. Read-only.

    `document_id` is an id or key. `hops` (1 or 2, or more) bounds the graph
    walk from the entities whose definitions change. `saved_queries` are
    strings or `SavedQuery`s; each runs the day before and the day of the
    version's `effective_from` (shifted by its `offset_days`), with `pipeline`
    (default: `hybrid_graph()`).
    """
    own = getattr(ledger, "telemetry", None)
    with tracing.use(own):
        if not tracing.enabled():
            return await _impact(
                ledger,
                document_id,
                draft_or_version_id,
                scope,
                saved_queries,
                hops,
                pipeline,
            )
        attrs = {
            "document": document_id,
            "version.id": draft_or_version_id,
            "scope": scope,
            "hops": hops,
            "saved_queries": len(saved_queries or ()),
        }
        with tracing.span("recensio.impact", "span", attrs) as s:
            report = await _impact(
                ledger,
                document_id,
                draft_or_version_id,
                scope,
                saved_queries,
                hops,
                pipeline,
            )
            tracing.set_attrs(
                s,
                {
                    "added": len(report.added),
                    "removed": len(report.removed),
                    "moved": len(report.moved),
                    "entities": len(report.entities),
                    "neighbours": len(report.neighbours),
                    "pins": len(report.pins),
                    "queries": len(report.queries),
                },
            )
            return report


async def _impact(
    ledger: Ledger,
    document_id: str,
    draft_or_version_id: str,
    scope: str | None,
    saved_queries: Sequence[str | SavedQuery | Mapping[str, Any]] | None,
    hops: int,
    pipeline: Pipeline | None,
) -> ImpactReport:
    doc = await ledger.get_document(document_id, scope)
    target = await ledger.get_version(draft_or_version_id)
    if target.document_id != doc.id:
        raise NotFound(f"version {draft_or_version_id!r} is not of {doc.key!r}")
    vmap = {v.id: v for v in await ledger.versions(doc.id, scope)}
    vmap[target.id] = target
    parent = vmap.get(target.parents[0]) if target.parents else None
    if parent is None and target.parents:
        parent = await ledger.get_version(target.parents[0])
        vmap[parent.id] = parent

    if parent is not None:
        diff = await ledger.diff(parent.id, target.id)
        added, removed, moved = diff.added, diff.removed, diff.moved
    else:
        added, removed, moved = await ledger.materialise(target.id), [], []

    entities, mentioned = await _entities(ledger, doc, added, removed)
    changed = {s.segment_id for s in added} | {s.segment_id for s in removed}
    neighbours = (
        _walk(
            await ledger.corpus(scope),
            [e.entity for e in entities],
            target.effective_from,
            scope,
            hops,
            doc.id,
            changed,
        )
        if entities and hops > 0
        else []
    )

    before, after = _timelines(vmap, target, ledger.clock())
    pins = _pins_superseded(await ledger.pins(doc.id), before, after, target, scope)
    dependents = await _dependents(ledger, doc, after, target, scope)
    queries = await _queries(
        ledger,
        doc,
        after,
        target,
        scope,
        [_saved(q) for q in saved_queries or ()],
        pipeline or hybrid_graph(),
    )
    return ImpactReport(
        document_id=doc.id,
        document_key=doc.key,
        title=doc.title,
        version_id=target.id,
        version_number=target.number,
        status=target.status,
        effective_from=target.effective_from,
        scope=scope,
        parent_id=parent.id if parent else None,
        parent_number=parent.number if parent else None,
        added=[_change(s) for s in added],
        removed=[_change(s) for s in removed],
        moved=[_change(s) for s in moved],
        entities=entities,
        mentioned=mentioned,
        neighbours=neighbours,
        pins=pins,
        dependents=dependents,
        queries=queries,
    )


async def _dependents(
    ledger: Ledger,
    doc: Document,
    after: Mapping[str, Version],
    target: Version,
    scope: str | None,
) -> list[Dependent]:
    """Documents linking to `doc` on the target's date; a pinned link is
    stale when, with the target published, its pin is not the version in force."""
    on = target.effective_from
    choice = choose(after, on, scope)
    now = choice.primary.id if choice else None
    return [
        Dependent(
            document_id=d.id,
            document_key=d.key,
            version_id=v.id,
            version_number=v.number,
            link=link,
            stale=link.pinned_version is not None and link.pinned_version != now,
        )
        for d, v in await linking(ledger, on, scope, None)
        for link in v.links
        if link.target == doc.key
    ]


__all__ = [
    "Dependent",
    "EntityChange",
    "HitRef",
    "ImpactReport",
    "Neighbour",
    "PinImpact",
    "QueryImpact",
    "SavedQuery",
    "SegmentChange",
    "impact",
]
