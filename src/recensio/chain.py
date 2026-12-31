"""The hash chain: tamper evidence for the stored history.

Two chains, both sha256 over canonical JSON:

- **Version hashes.** A version's `hash` commits to its parents' hashes (in
  order), its document, number, scope, effective date, when it was recorded,
  its author, note, source and metadata, its ops, and a sha256 of the text of
  every segment it adds. Rewriting any of it, or anything it descends from,
  changes the hash. Status (publish, withdraw) is not part of it: those are
  events.
- **Events, one chain per document.** Publishing and withdrawing a version are
  events, each hashed with the one before it: `seq` (0, 1, 2, ... per
  document), kind, version, the version's hash, when, and for a withdrawal
  the reason and who. Knowledge time is then tamper-evident too. An event is
  stored on the version it is about, written in the same store call as the
  version or its status change; compaction moves the events and hashes of
  what it removes into the tombstone, so the chain stays checkable.

A version written while a parent has no hash (history from before the chain)
gets none either, until `Ledger.seal_history()` hashes everything unhashed;
events are never invented for the past. `verify` recomputes both chains and
names every break.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from pydantic import BaseModel, Field
from pydantic_core import to_jsonable_python

from recensio.lifecycle import OpType

FORMAT = 1  # the hashed layout; bumped if what is hashed ever changes
GENESIS = ""  # `prev` of a document's first event


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value: Any) -> str:
    """Canonical JSON: sorted keys, no whitespace, UTF-8 kept as is."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _plain(value: Any) -> Any:
    """An enum's value; anything else as it is."""
    return value.value if isinstance(value, Enum) else value


def _instant(t: datetime) -> str:
    """One spelling per instant, whatever the timezone it was given in."""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds")


class EventKind(str, Enum):
    PUBLISH = "publish"
    WITHDRAW = "withdraw"


class ChainEvent(BaseModel):
    """One link of a document's event chain."""

    model_config = {"frozen": True, "use_enum_values": True}

    seq: int = Field(description="Position in the document's chain, from 0")
    kind: EventKind
    version_id: str
    version_hash: str | None
    at: datetime
    reason: str | None = None
    by: str | None = None
    prev: str = Field(description="The previous event's hash; empty for the first")
    hash: str

    def expected(self, document_id: str) -> str:
        return event_hash(
            document_id,
            self.seq,
            self.kind,
            self.version_id,
            self.version_hash,
            self.at,
            self.prev,
            self.reason,
            self.by,
        )


def version_hash(
    version: Any,
    parent_hashes: Sequence[str],
    ops: Iterable[Any],
    texts: Mapping[str, str],
) -> str:
    """The hash of `version` given its parents' hashes, its ops, and the text
    of every segment an ADD op names (`texts`: segment id -> text)."""
    ops = list(ops)
    added = {o.segment_id for o in ops if o.kind == OpType.ADD}
    missing = added - texts.keys()
    if missing:
        raise KeyError(f"no text for segments {sorted(missing)[:3]}")
    body = {
        "format": FORMAT,
        "document_id": version.document_id,
        "number": version.number,
        "parents": list(parent_hashes),
        "scope": version.scope,
        "effective_from": version.effective_from.isoformat(),
        "recorded_at": _instant(version.recorded_at),
        "author": version.author,
        "note": version.note,
        "source": version.source,
        "metadata": to_jsonable_python(version.metadata),
        "ops": [[_plain(o.kind), o.segment_id, o.order_key] for o in ops],
        "text": {sid: sha256_text(texts[sid]) for sid in sorted(added)},
    }
    # Fields added after the first format are hashed only when set, so every
    # hash computed before them stays valid.
    expires_on = getattr(version, "expires_on", None)
    if expires_on is not None:
        body["expires_on"] = expires_on.isoformat()
        body["on_expiry"] = _plain(version.on_expiry)
    links = getattr(version, "links", None)
    if links:
        body["links"] = [
            [link.target, _plain(link.relation), link.pinned_version] for link in links
        ]
    slots = getattr(version, "slots", None)
    if slots:
        body["slots"] = [
            [
                slot.name,
                _plain(slot.type),
                to_jsonable_python(slot.value),
                slot.unit,
                slot.source,
                slot.expires_on.isoformat() if slot.expires_on else None,
            ]
            for slot in slots
        ]
    return _digest(body)


def event_hash(
    document_id: str,
    seq: int,
    kind: str,
    version_id: str,
    version_hash_: str | None,
    at: datetime,
    prev: str,
    reason: str | None = None,
    by: str | None = None,
) -> str:
    return _digest(
        {
            "format": FORMAT,
            "document_id": document_id,
            "seq": seq,
            "kind": _plain(kind),
            "version_id": version_id,
            "version_hash": version_hash_,
            "at": _instant(at),
            "prev": prev,
            "reason": reason,
            "by": by,
        }
    )


def head(events: Iterable[ChainEvent]) -> ChainEvent | None:
    """The latest event: the highest `seq`."""
    return max(events, key=lambda e: e.seq, default=None)


def next_event(
    document_id: str,
    after: ChainEvent | None,
    kind: EventKind,
    version: Any,
    at: datetime,
    reason: str | None = None,
    by: str | None = None,
) -> ChainEvent:
    """The event that follows `after` (None: the document's first)."""
    seq = after.seq + 1 if after else 0
    prev = after.hash if after else GENESIS
    return ChainEvent(
        seq=seq,
        kind=kind,
        version_id=version.id,
        version_hash=version.hash,
        at=at,
        reason=reason,
        by=by,
        prev=prev,
        hash=event_hash(
            document_id, seq, kind, version.id, version.hash, at, prev, reason, by
        ),
    )


# -- verification -----------------------------------------------------------------


class BreakKind(str, Enum):
    VERSION_HASH = "version hash"  # content, ops, text or parents changed
    PARENT_MISSING = "parent missing"  # a parent is neither stored nor tombstoned
    EVENT_HASH = "event hash"  # an event's fields changed
    EVENT_LINK = "event link"  # an event is missing, or does not follow the last
    FORK = "fork"  # two events took the same place (concurrent writers)
    EVENT_VERSION = "event version"  # an event names a hash the version lacks
    STATUS = "status"  # the version's status or times disagree with its events
    ARCHIVE = "archive"  # a compacted version disagrees with the archive


class Break(BaseModel):
    kind: BreakKind
    document_id: str
    version_id: str | None = None
    seq: int | None = None
    detail: str


class DocumentChain(BaseModel):
    document_id: str
    key: str = ""
    versions: int = 0
    checked: int = Field(0, description="Versions whose hash was recomputed")
    unsealed: int = Field(0, description="Versions without a hash yet")
    compacted: int = Field(
        0, description="Compacted versions not checked (no archive given)"
    )
    archived: int = Field(0, description="Compacted versions checked in the archive")
    events: int = 0
    before_chain: int = Field(
        0, description="Versions published before the document's first event"
    )
    breaks: list[Break] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.breaks


class ChainReport(BaseModel):
    documents: list[DocumentChain] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(d.ok for d in self.documents)

    @property
    def breaks(self) -> list[Break]:
        return [b for d in self.documents for b in d.breaks]

    @property
    def first_break(self) -> Break | None:
        return next(iter(self.breaks), None)

    def total(self, field: str) -> int:
        return sum(getattr(d, field) for d in self.documents)

    def summary(self) -> str:
        parts = [
            f"{len(self.documents)} documents",
            f"{self.total('checked')} versions checked",
            f"{self.total('events')} events",
        ]
        for name, label in (
            ("unsealed", "unsealed"),
            ("compacted", "compacted, not checked"),
            ("archived", "checked in the archive"),
        ):
            if self.total(name):
                parts.append(f"{self.total(name)} {label}")
        verdict = "ok" if self.ok else f"{len(self.breaks)} breaks"
        return f"{verdict}: " + ", ".join(parts)


@dataclass(frozen=True)
class Archived:
    """A version as a compaction archive first recorded it, with its ops."""

    version: Any
    ops: list[Any]


@dataclass
class ArchiveIndex:
    """What a compaction archive holds, for checking compacted history:
    each version's earliest archived state, and the archived segment texts."""

    versions: dict[str, Archived] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)


def check_document(
    document_id: str,
    versions: Sequence[Any],
    ops: Mapping[str, Sequence[Any]],
    texts: Mapping[str, str],
    tombstones: Sequence[Any] = (),
    archive: ArchiveIndex | None = None,
    key: str = "",
) -> DocumentChain:
    """Recompute one document's version hashes and event chain.

    `versions` are the stored ones, `ops` their ops, `texts` the text of every
    segment their ops add, `tombstones` what compaction removed; `archive`,
    if given, lets compacted versions be checked too."""
    report = DocumentChain(document_id=document_id, key=key, versions=len(versions))

    def broke(kind: BreakKind, detail: str, version: Any = None, seq: Any = None):
        report.breaks.append(
            Break(
                kind=kind,
                document_id=document_id,
                version_id=getattr(version, "id", version),
                seq=seq,
                detail=detail,
            )
        )

    known: dict[str, str | None] = {}
    for t in tombstones:
        known.update(t.hashes)
    known.update({v.id: v.hash for v in versions})
    if archive is not None:
        texts = {**archive.texts, **texts}

    def parent_hashes(parents: Sequence[str]) -> list[str | None] | None:
        out = []
        for p in parents:
            if p in known:
                out.append(known[p])
            elif archive is not None and p in archive.versions:
                out.append(archive.versions[p].version.hash)
            else:
                return None
        return out

    def recheck(v: Any, v_ops: Sequence[Any], want: str, kind: BreakKind) -> bool:
        hashes = parent_hashes(v.parents)
        label = f"v{v.number}"
        if hashes is None:
            broke(BreakKind.PARENT_MISSING, f"{label}: a parent is gone", v)
            return False
        if any(h is None for h in hashes):
            broke(kind, f"{label} has a hash but a parent has none", v)
            return False
        try:
            got = version_hash(v, hashes, v_ops, texts)  # type: ignore[arg-type]
        except KeyError:
            broke(kind, f"{label}: the text of a segment it adds is gone", v)
            return False
        if got != want:
            broke(kind, f"{label} differs from what was hashed", v)
            return False
        return True

    for v in sorted(versions, key=lambda v: v.number):
        if v.hash is None:
            report.unsealed += 1
        elif v.compacted:
            original = archive.versions.get(v.id) if archive else None
            if original is None:
                report.compacted += 1
            # the archived original must give the stored hash, and so must the
            # stored version's own fields with the original's ops and parents
            elif recheck(
                original.version, original.ops, v.hash, BreakKind.ARCHIVE
            ) and recheck(
                v.model_copy(update={"parents": original.version.parents}),
                original.ops,
                v.hash,
                BreakKind.ARCHIVE,
            ):
                report.archived += 1
        elif recheck(v, ops.get(v.id, ()), v.hash, BreakKind.VERSION_HASH):
            report.checked += 1
    if archive is not None:
        for t in tombstones:
            for vid, want in t.hashes.items():
                gone = archive.versions.get(vid)
                if want is None or gone is None:
                    continue
                if recheck(gone.version, gone.ops, want, BreakKind.ARCHIVE):
                    report.archived += 1

    _check_events(document_id, versions, tombstones, known, report, broke)
    return report


def _check_events(document_id, versions, tombstones, known, report, broke) -> None:
    held = [(e, v) for v in versions for e in v.events]
    held += [(e, None) for t in tombstones for e in t.events]
    report.events = len(held)
    by_seq: dict[int, list[ChainEvent]] = {}
    for e, owner in held:
        if owner is not None and e.version_id != owner.id:
            broke(BreakKind.STATUS, "an event is stored on another version", owner)
        if e.expected(document_id) != e.hash:
            broke(BreakKind.EVENT_HASH, f"event {e.seq} was altered", e.version_id)
        by_seq.setdefault(e.seq, []).append(e)
    prev, want_seq = GENESIS, 0
    for seq in sorted(by_seq):
        group = by_seq[seq]
        e = group[0]
        if len(group) > 1:
            broke(
                BreakKind.FORK,
                f"{len(group)} events took place {seq} (concurrent writers?)",
                e.version_id,
                seq,
            )
        if seq != want_seq:
            broke(
                BreakKind.EVENT_LINK,
                f"events {want_seq} to {seq - 1} are missing",
                e.version_id,
                seq,
            )
        elif e.prev != prev and len(group) == 1:
            broke(
                BreakKind.EVENT_LINK,
                f"event {seq} does not follow event {seq - 1}",
                e.version_id,
                seq,
            )
        prev, want_seq = e.hash, seq + 1
        stored = known.get(e.version_id)
        if e.version_hash is not None and stored not in (None, e.version_hash):
            broke(
                BreakKind.EVENT_VERSION,
                f"event {seq} names a hash the version does not have",
                e.version_id,
                seq,
            )

    first = min((_instant(e.at) for e, _ in held), default=None)
    for v in versions:
        _check_status(v, first, report, broke)


def _check_status(v, first, report, broke) -> None:
    label = f"v{v.number}"
    for kind, at, extra in (
        (EventKind.PUBLISH, v.published_at, ()),
        (
            EventKind.WITHDRAW,
            v.withdrawn_at,
            (("reason", v.withdrawn_reason), ("by", v.withdrawn_by)),
        ),
    ):
        mine = [e for e in v.events if e.kind == kind.value]
        word = "published" if kind is EventKind.PUBLISH else "withdrawn"
        if len(mine) > 1:
            broke(BreakKind.STATUS, f"{label} has {len(mine)} {kind.value} events", v)
        if at is None:
            if mine:
                broke(BreakKind.STATUS, f"{label} has a {kind.value} event", v)
            continue
        if not mine:
            if first is None or _instant(at) < first:
                if kind is EventKind.PUBLISH:
                    report.before_chain += 1
            else:
                broke(BreakKind.STATUS, f"{label} was {word} with no event", v)
            continue
        e = mine[0]
        if _instant(e.at) != _instant(at) or any(
            getattr(e, name) != value for name, value in extra
        ):
            broke(BreakKind.STATUS, f"{label}: {word} differs from its event", v)


__all__ = [
    "ArchiveIndex",
    "Archived",
    "Break",
    "BreakKind",
    "ChainEvent",
    "ChainReport",
    "DocumentChain",
    "EventKind",
    "canonical",
    "check_document",
    "event_hash",
    "head",
    "next_event",
    "sha256_text",
    "version_hash",
]
