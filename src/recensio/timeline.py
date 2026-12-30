"""History over a range, and bisecting where an answer changed.

- `history_range`: how one document changed between two dates, as the
  segments in force at the start and a list of transitions (added, removed,
  changed), each on the date it took effect.
- `search_range`: a search over every record in force at some point in a
  range, grouped by lineage (a segment and what took its place at the same
  position), each lineage's records oldest first.
- `bisect`: the first point where a check over an answer flips, over valid
  time (the dates a document's answer can change, as known at one time) or
  knowledge time (the moments versions were published or withdrawn, as of
  one date). One probe resolves a document or runs a search.

The `Ledger` methods of the same names are the entry points.
"""

import copy
import inspect
import weakref
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Union

from pydantic import BaseModel, Field

from recensio.filters import Cmp, all_of, matches
from recensio.model import Diff, Document, Resolution, SegmentView, Version
from recensio.records import Record, date_int
from recensio.resolve import boundaries
from recensio.retrieval.hit import Hit

if TYPE_CHECKING:  # pragma: no cover
    from recensio.ledger import Ledger
    from recensio.retrieval.corpus import Corpus

Point = Union[date, datetime]


class TransitionKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"  # a segment took another's place (same position)


class Transition(BaseModel):
    on: date = Field(description="The date the change takes effect")
    kind: TransitionKind
    version_id: str | None = Field(
        None, description="The version in force from `on` (None: none is)"
    )
    version_number: int | None = None
    before: SegmentView | None = None
    after: SegmentView | None = None


class RangeHistory(BaseModel):
    document: Document
    start: date
    end: date = Field(description="Exclusive")
    scope: str | None = None
    known_at: datetime | None = None
    initial: Resolution | None = Field(None, description="What was in force on `start`")
    transitions: list[Transition] = Field(default_factory=list)


def _check_range(start: date, end: date) -> None:
    if start >= end:
        raise ValueError(f"start ({start}) must be before end ({end})")


def transitions(
    on: date, before: Resolution | None, after: Resolution | None
) -> list[Transition]:
    """What changed between two resolutions of one document, on `on`."""
    old = {s.segment_id: s for s in before.segments} if before else {}
    new = {s.segment_id: s for s in after.segments} if after else {}
    gone = [s for sid, s in old.items() if sid not in new]
    came = [s for sid, s in new.items() if sid not in old]
    took = {s.order_key: s for s in came}
    out = []
    version = after.version if after else None
    common = {
        "on": on,
        "version_id": version.id if version else None,
        "version_number": version.number if version else None,
    }
    for s in gone:
        successor = took.pop(s.order_key, None)
        kind = TransitionKind.CHANGED if successor else TransitionKind.REMOVED
        out.append(Transition(kind=kind, before=s, after=successor, **common))
    out += [
        Transition(kind=TransitionKind.ADDED, after=s, **common) for s in took.values()
    ]
    return sorted(out, key=lambda t: (t.after or t.before).order_key)  # type: ignore


async def history_range(
    ledger: "Ledger",
    document: str,
    start: date,
    end: date,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> RangeHistory:
    _check_range(start, end)
    doc = await ledger.get_document(document, scope)
    vmap = {v.id: v for v in await ledger.versions(doc.id, scope)}
    prev = await ledger.resolve(doc.id, start, scope, known_at)
    out = RangeHistory(
        document=doc,
        start=start,
        end=end,
        scope=scope,
        known_at=known_at,
        initial=prev,
    )
    for on in boundaries(vmap, scope, known_at):
        if not start < on < end:
            continue
        cur = await ledger.resolve(doc.id, on, scope, known_at)
        out.transitions += transitions(on, prev, cur)
        prev = cur
    return out


# -- search over a range ------------------------------------------------------------


@dataclass
class Lineage:
    """Records at one position of one document, oldest first: a segment and
    what took its place, as far as they were in force inside the range."""

    document_id: str
    document_key: str
    score: float
    records: list[Record] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)


def in_range(start: date, end: date) -> Any:
    """Records in force at some point in [start, end)."""
    return all_of(
        Cmp("rc_valid_from", "lt", date_int(end)),
        Cmp("rc_valid_to", "gt", date_int(start)),
    )


LineageKey = tuple[str, str]

# Each corpus's whole records by lineage, built on first use. A corpus is
# immutable and cached by the ledger, so the index lives as long as it does.
_lineage_index: "weakref.WeakKeyDictionary[Corpus, dict[LineageKey, list[Record]]]"
_lineage_index = weakref.WeakKeyDictionary()


def _lineages(corpus: "Corpus") -> dict[LineageKey, list[Record]]:
    index = _lineage_index.get(corpus)
    if index is None:
        index = {}
        seen: set[str] = set()
        for rec in [*corpus.whole.values(), *corpus.records.values()]:
            if rec.window_of or rec.id in seen:
                continue
            seen.add(rec.id)
            index.setdefault(_lineage_key(rec), []).append(rec)
        _lineage_index[corpus] = index
    return index


def _lineage_key(rec: Record) -> LineageKey:
    return (rec.document_id, rec.order_key or rec.segment_id)


async def search_range(
    ledger: "Ledger",
    query: str,
    start: date,
    end: date,
    k: int = 8,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> list[Lineage]:
    _check_range(start, end)
    corpus = await ledger.corpus(scope, known_at, cached=True)
    keep = all_of(corpus.filter(None, scope), in_range(start, end))

    def whole(record: Record) -> Record:
        return (
            corpus.whole.get(record.window_of, record) if record.window_of else record
        )

    def ok(record: Record) -> bool:
        return (
            record.valid_from is None
            or record.valid_to is None
            or record.valid_from < record.valid_to
        ) and matches(keep, record.flat())

    # No dedupe: it would merge a passage's versions into one hit, and they
    # are what a lineage collects.
    pipe = copy.copy(ledger._default_pipeline())
    pipe.dedupe = None
    groups: dict[LineageKey, Lineage] = {}
    fetch = max(k * 4, 16)
    while True:
        hits = await ledger.search(
            query,
            fetch,
            as_of=None,
            scope=scope,
            known_at=known_at,
            pipeline=pipe,
            track=False,
        )
        for h in hits:
            rec = corpus.record(h.id)
            if rec is None or not ok(rec):
                continue
            rec = whole(rec)
            lineage = groups.setdefault(
                _lineage_key(rec), Lineage(rec.document_id, rec.document_key, h.score)
            )
            lineage.score = max(lineage.score, h.score)
            lineage.hits.append(h)
        if len(groups) >= k or len(hits) < fetch:
            break
        fetch *= 4
    best = sorted(groups.items(), key=lambda kv: -kv[1].score)[:k]
    index = _lineages(corpus)
    out = []
    for key, lineage in best:
        members = [r for r in index.get(key, []) if ok(r)]
        lineage.records = sorted(members, key=lambda r: r.valid_from or date.min)
        out.append(lineage)
    return out


# -- bisect -------------------------------------------------------------------------


class Axis(str, Enum):
    VALID = "valid"  # effective dates, as known at one time
    KNOWN = "known"  # publish and withdraw moments, as of one date


class Probe(BaseModel):
    at: Point
    passed: bool


class Flip(BaseModel):
    """Where the check's result changed: `before` is the last point with the
    earlier result, `after` the first with the new one."""

    before: Point
    after: Point
    passed_after: bool
    versions_before: list[Version] = Field(default_factory=list)
    versions_after: list[Version] = Field(default_factory=list)
    diff: Diff | None = Field(
        None, description="Document bisect: the diff between the two versions"
    )


class BisectResult(BaseModel):
    axis: Axis
    points: int = Field(description="Change points in the range")
    baseline: bool | None = Field(None, description="The check at the first point")
    flips: list[Flip] = Field(default_factory=list)
    probes: list[Probe] = Field(default_factory=list)

    @property
    def flip(self) -> Flip | None:
        return self.flips[0] if self.flips else None

    @property
    def steps(self) -> int:
        return len(self.probes)


Check = Callable[[Any], Union[bool, Awaitable[bool]]]


async def _points(
    ledger: "Ledger",
    axis: Axis,
    doc_ids: list[str],
    scope: str | None,
    start: Point | None,
    end: Point | None,
    known_at: datetime | None,
) -> list[Point]:
    found: set[Point] = set()
    for doc_id in doc_ids:
        versions = await ledger.versions(doc_id, scope)
        if axis is Axis.VALID:
            found |= set(boundaries({v.id: v for v in versions}, scope, known_at))
        else:
            for v in versions:
                found |= {t for t in (v.published_at, v.withdrawn_at) if t}
    points = sorted(found)
    if start is not None:
        points = [start] + [p for p in points if p > start]
    if end is not None:
        points = [p for p in points if p <= end]
    return points


async def bisect(
    ledger: "Ledger",
    check: Check,
    *,
    document: str | None = None,
    query: str | None = None,
    k: int = 8,
    over: Axis | str = Axis.VALID,
    start: Point | None = None,
    end: Point | None = None,
    scope: str | None = None,
    known_at: datetime | None = None,
    as_of: date | None = None,
    exhaustive: bool = False,
) -> BisectResult:
    if (document is None) == (query is None):
        raise ValueError("give exactly one of `document` and `query`")
    axis = Axis(over)
    if axis is Axis.KNOWN and known_at is not None:
        raise ValueError("over knowledge time, give `as_of`, not `known_at`")
    if axis is Axis.VALID and as_of is not None:
        raise ValueError("over valid time, give `known_at`, not `as_of`")
    doc = await ledger.get_document(document, scope) if document else None
    doc_ids = [doc.id] if doc else [d.id for d in await ledger.documents(scope)]
    points = await _points(ledger, axis, doc_ids, scope, start, end, known_at)
    result = BisectResult(axis=axis, points=len(points))
    if not points:
        return result
    answers: dict[int, Any] = {}
    passed: dict[int, bool] = {}

    async def probe(i: int) -> bool:
        if i not in passed:
            at = points[i]
            on, then = (at, known_at) if axis is Axis.VALID else (as_of, at)
            if doc is not None:
                answer = await ledger.resolve(doc.id, on, scope, then)
            else:
                answer = await ledger.search(
                    query, k, as_of=on, scope=scope, known_at=then, track=False
                )
            out = check(answer)
            if inspect.isawaitable(out):
                out = await out
            answers[i], passed[i] = answer, bool(out)
            result.probes.append(Probe(at=at, passed=passed[i]))
        return passed[i]

    result.baseline = await probe(0)
    last = len(points) - 1
    if exhaustive:
        flips = [i for i in range(1, last + 1) if await probe(i) != await probe(i - 1)]
    elif last and await probe(last) != result.baseline:
        lo, hi = 0, last  # probe(lo) == baseline != probe(hi)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if await probe(mid) == result.baseline:
                lo = mid
            else:
                hi = mid
        flips = [hi]
    else:
        flips = []
    for i in flips:
        result.flips.append(
            await _flip(ledger, points, i, passed[i], answers[i - 1], answers[i])
        )
    return result


def _versions_of(answer: Any) -> list[Version]:
    if isinstance(answer, Resolution):
        return [answer.version]
    return []


async def _flip(
    ledger: "Ledger", points: list[Point], i: int, passed: bool, before: Any, after: Any
) -> Flip:
    flip = Flip(before=points[i - 1], after=points[i], passed_after=passed)
    if isinstance(before, Resolution) or isinstance(after, Resolution):
        flip.versions_before = _versions_of(before)
        flip.versions_after = _versions_of(after)
        if (
            before is not None
            and after is not None
            and before.version.id != after.version.id
        ):
            flip.diff = await ledger.diff(before.version.id, after.version.id)
        return flip
    ids_before = list(dict.fromkeys(h.version_id for h in before or [] if h.version_id))
    ids_after = list(dict.fromkeys(h.version_id for h in after or [] if h.version_id))
    flip.versions_before = [await ledger.get_version(v) for v in ids_before]
    flip.versions_after = [await ledger.get_version(v) for v in ids_after]
    return flip


__all__ = [
    "Axis",
    "BisectResult",
    "Flip",
    "Lineage",
    "Probe",
    "RangeHistory",
    "Transition",
    "TransitionKind",
    "bisect",
    "history_range",
    "in_range",
    "search_range",
    "transitions",
]
