"""Golden queries derived from a ledger's own version history (nothing invented).

For every published version, each changed segment becomes a query (its own
text, cut to `query_words` words) asked twice:

- on `effective_from`: the new segment is expected, from that version; the
  segments it replaced (same order key) or removed must not come back;
- the day before: the replaced segment is expected, from the version that
  was in force then; the new one must not come back (it is not yet valid).

A first version has nothing before it: its day-before probe only checks that
none of its segments leak in early. A removal is probed with the removed
text: expected the day before, forbidden on the day. Probes are skipped when
the version is not the one in force on its own effective date (a later
version with the same date won the tie, or it was withdrawn).

Tags: "temporal", "temporal:on" or "temporal:before", and
"temporal:initial", "temporal:revision" or "temporal:removal".
"""

from datetime import date, timedelta
from typing import Any, Iterable

from recensio.eval.golden import GoldenQuery, Target
from recensio.lifecycle import is_published
from recensio.records import Record


def _words(text: str, n: int) -> str:
    words = text.split()
    return " ".join(words[:n])


def _record_index(records: Iterable[Record]) -> dict[tuple[str, str], list[Record]]:
    out: dict[tuple[str, str], list[Record]] = {}
    for r in records:
        out.setdefault((r.document_id, r.segment_id), []).append(r)
    return out


def _in_force(
    index: dict[tuple[str, str], list[Record]], doc_id: str, seg: str, on: date
) -> Record | None:
    for r in index.get((doc_id, seg), ()):
        if (r.valid_from is None or r.valid_from <= on) and (
            r.valid_to is None or r.valid_to > on
        ):
            return r
    return None


def _pick(views: list[Any], n: int) -> list[Any]:
    """The `n` most distinctive segments: longest text first, then by id."""
    return sorted(views, key=lambda s: (-len(s.text), s.segment_id))[:n]


async def temporal_probes(
    ledger: Any,
    *,
    scope: str | None = None,
    documents: Iterable[str] | None = None,
    include_initial: bool = True,
    initial_segments: int = 1,
    max_segments: int = 3,
    query_words: int = 24,
    min_words: int = 3,
    prefix: str = "tp",
) -> list[GoldenQuery]:
    records = await ledger.records(scope)
    index = _record_index(records)
    wanted = set(documents) if documents is not None else None
    out: list[GoldenQuery] = []
    for doc in await ledger.documents(scope):
        if wanted is not None and doc.key not in wanted and doc.id not in wanted:
            continue
        for v in await ledger.versions(doc.id, scope):
            if not is_published(v):
                continue
            resolved = await ledger.resolve(doc.id, v.effective_from, scope)
            if resolved is None or resolved.version.id != v.id:
                continue
            out += await _version_probes(
                ledger,
                doc,
                v,
                index,
                scope=scope,
                include_initial=include_initial,
                initial_segments=initial_segments,
                max_segments=max_segments,
                query_words=query_words,
                min_words=min_words,
                prefix=prefix,
            )
    return out


async def _version_probes(
    ledger: Any,
    doc: Any,
    v: Any,
    index: dict[tuple[str, str], list[Record]],
    *,
    scope: str | None,
    include_initial: bool,
    initial_segments: int,
    max_segments: int,
    query_words: int,
    min_words: int,
    prefix: str,
) -> list[GoldenQuery]:
    on = v.effective_from
    before = on - timedelta(days=1)
    if v.parents:
        d = await ledger.diff(v.parents[0], v.id)
        added, removed, kind = d.added, d.removed, "revision"
    elif include_initial:
        added, removed, kind = await ledger.materialise(v.id), [], "initial"
    else:
        return []
    usable = [s for s in added if len(s.text.split()) >= min_words]
    added_pick = _pick(usable, initial_segments if kind == "initial" else max_segments)
    replaced = {s.order_key: s for s in removed}
    out: list[GoldenQuery] = []
    base = {
        "scope": scope,
        "source": f"version history: {doc.key} v{v.number} effective {on}",
        "metadata": {"document": doc.key, "version": v.number},
    }
    for seg in added_pick:
        query = _words(seg.text, query_words)
        old = replaced.get(seg.order_key)
        new_t = Target(segment=seg.segment_id, document=doc.key)
        now_rec = _in_force(index, doc.id, seg.segment_id, on)
        expected_on = [
            Target(
                segment=seg.segment_id,
                document=doc.key,
                version=now_rec.version_number if now_rec else v.number,
            )
        ]
        must_not_on = (
            [Target(segment=old.segment_id, document=doc.key)]
            if old is not None and _in_force(index, doc.id, old.segment_id, on) is None
            else []
        )
        sid = seg.segment_id[:10]
        out.append(
            GoldenQuery(
                id=f"{prefix}:{doc.key}:v{v.number}:{sid}:on",
                query=query,
                as_of=on,
                expected=expected_on,
                must_not=must_not_on,
                tags=["temporal", "temporal:on", f"temporal:{kind}"],
                **base,
            )
        )
        expected_before: list[Target] = []
        if old is not None:
            rec = _in_force(index, doc.id, old.segment_id, before)
            if rec is not None:
                expected_before.append(
                    Target(
                        segment=old.segment_id,
                        document=doc.key,
                        version=rec.version_number,
                    )
                )
        leaks = _in_force(index, doc.id, seg.segment_id, before) is None
        out.append(
            GoldenQuery(
                id=f"{prefix}:{doc.key}:v{v.number}:{sid}:before",
                query=query,
                as_of=before,
                expected=expected_before,
                must_not=[new_t] if leaks else [],
                tags=["temporal", "temporal:before", f"temporal:{kind}"],
                **base,
            )
        )
    if kind == "revision":
        paired = {s.order_key for s in added}
        gone = [
            s
            for s in removed
            if s.order_key not in paired and len(s.text.split()) >= min_words
        ]
        for seg in _pick(gone, max_segments):
            query = _words(seg.text, query_words)
            sid = seg.segment_id[:10]
            rec = _in_force(index, doc.id, seg.segment_id, before)
            gone_t = Target(segment=seg.segment_id, document=doc.key)
            still = _in_force(index, doc.id, seg.segment_id, on) is not None
            out.append(
                GoldenQuery(
                    id=f"{prefix}:{doc.key}:v{v.number}:{sid}:removed:on",
                    query=query,
                    as_of=on,
                    must_not=[] if still else [gone_t],
                    tags=["temporal", "temporal:on", "temporal:removal"],
                    **base,
                )
            )
            if rec is not None:
                out.append(
                    GoldenQuery(
                        id=f"{prefix}:{doc.key}:v{v.number}:{sid}:removed:before",
                        query=query,
                        as_of=before,
                        expected=[
                            Target(
                                segment=seg.segment_id,
                                document=doc.key,
                                version=rec.version_number,
                            )
                        ],
                        tags=["temporal", "temporal:before", "temporal:removal"],
                        **base,
                    )
                )
    return out
