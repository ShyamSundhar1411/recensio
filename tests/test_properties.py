"""Property-based tests of the bitemporal guarantees.

Random histories (documents, revisions with effective dates, backdated
corrections recorded later, withdrawals, expiries) are checked against the oracle,
`Ledger.resolve(doc, as_of=..., known_at=...)`: every hit a search returns
comes from the version in force at `as_of` as known at `known_at`, nothing
recorded after `known_at` is returned, and a wrapped store that returns
everything misses none of the in-force text.
"""

import asyncio
import contextlib
from datetime import date, timedelta

from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from recensio import LedgerError, Lines, MemoryStore
from recensio.filters import matches
from recensio.ledger import Ledger
from recensio.records import OPEN_END, date_int

BASE = date(2026, 1, 1)
DOCS = ("d0", "d1", "d2")
SETTINGS = settings(
    max_examples=150,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


def day(n: int) -> date:
    return BASE + timedelta(days=5 * n)


def text(doc: str, content: dict[int, int]) -> str:
    # distinct tokens per line, so no two lines of a snapshot are (near) repeats
    return "\n".join(f"{doc} clause{i} rev{r} body" for i, r in sorted(content.items()))


contents = st.dictionaries(st.integers(0, 3), st.integers(0, 2), min_size=1, max_size=4)
ops = st.one_of(
    st.tuples(st.just("ingest"), st.sampled_from(DOCS), contents, st.integers(0, 12)),
    st.tuples(
        st.just("withdraw"), st.sampled_from(DOCS), st.integers(0, 5), st.booleans()
    ),
    # set or clear the head's expiry: days after its effective date (None:
    # clear), and whether nothing (True) or the previous version shows after
    st.tuples(
        st.just("expire"),
        st.sampled_from(DOCS),
        st.one_of(st.none(), st.integers(1, 10)),
        st.booleans(),
    ),
)
histories = st.tuples(
    st.lists(
        st.tuples(st.sampled_from(DOCS), contents, st.integers(0, 12)),
        min_size=1,
        max_size=3,
    ),
    st.lists(ops, max_size=8),
)
# (as_of day, index of the known_at instant; None: known now)
queries = st.lists(
    st.tuples(st.integers(-1, 14), st.one_of(st.none(), st.integers(0, 20))),
    min_size=1,
    max_size=4,
)


class SinkStore:
    """A host store fed by the ledger's change sets, as `ChromaSink` keeps one:
    added records upserted, closed records get their `rc_valid_to` set, a
    rewritten interval is closed to nothing; nothing is deleted. `search`
    returns every record it holds (with `where`, those matching it)."""

    def __init__(self):
        self.rows: dict[str, tuple[str, dict]] = {}

    async def apply(self, change) -> None:
        for r in change.added:
            self.rows[r.id] = (r.text, r.flat())
        for rid, valid_to in change.updated:
            if rid in self.rows:
                self.rows[rid][1]["rc_valid_to"] = date_int(valid_to, OPEN_END)
        for rid in change.removed:
            if rid in self.rows:
                self.rows[rid][1]["rc_valid_to"] = 0

    def _rows(self, k, where=None):
        out = [
            {"id": rid, "text": t, "score": 1.0, "metadata": dict(md)}
            for rid, (t, md) in sorted(self.rows.items())
            if where is None or matches(where, md)
        ]
        return out[:k]


class Plain:
    """No `where`: can only be post-filtered."""

    def __init__(self, store):
        self.store = store

    async def search(self, query, k):
        return self.store._rows(k)


class Filtering(Plain):
    """Takes `where` (a `recensio.filters` tree) but declares no translator."""

    async def search(self, query, k, where=None):
        return self.store._rows(k, where)


class Declaring(Filtering):
    recensio_translate = "recensio"


def wraps(ledger, store):
    for cls in (Plain, Filtering, Declaring):
        for pushdown in ("auto", False, True):
            if pushdown is True and cls is Plain:
                continue
            for fused in (False, True):
                label = f"{cls.__name__}/pushdown={pushdown}/fused={fused}"
                yield label, ledger.wrap(
                    cls(store), with_ledger=fused, pushdown=pushdown
                )


async def build(history):
    creates, steps = history
    store = SinkStore()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[store])
    ids: dict[str, str] = {}
    versions: dict[str, list[str]] = {}
    latest: dict[str, date] = {}
    instants = [ledger.now()]
    for key, content, eff in creates:
        if key in ids:
            continue
        doc, v = await ledger.create_document(
            key, key, text(key, content), effective_from=day(eff)
        )
        ids[key], versions[key], latest[key] = doc.id, [v.id], day(eff)
        instants.append(ledger.now())
    for op in steps:
        key = op[1]
        if key not in ids:
            continue
        try:
            if op[0] == "ingest":
                v = await ledger.ingest(
                    ids[key], text(key, op[2]), effective_from=day(op[3])
                )
                if v is None:
                    continue  # nothing changed: no version, nothing recorded
                if day(op[3]) < latest[key]:
                    event("backdated correction")
                latest[key] = max(latest[key], day(op[3]))
                versions[key].append(v.id)
            elif op[0] == "expire":
                head = await ledger.head(ids[key])
                if head is None:
                    continue
                until = (
                    None
                    if op[2] is None
                    else head.effective_from + timedelta(days=5 * op[2])
                )
                v = await ledger.set_expiry(
                    ids[key], until, on_expiry="none" if op[3] else "previous"
                )
                if v is None:
                    continue
                event("expiry set" if until else "expiry cleared")
                versions[key].append(v.id)
            else:
                vs = versions[key]
                await ledger.withdraw(vs[op[2] % len(vs)], "test", cascade=op[3])
                event("withdrawal")
        except LedgerError:
            continue  # refused (already withdrawn, live descendants, ...)
        instants.append(ledger.now())
    return ledger, store, ids, instants


async def expected(ledger, ids, as_of, known_at):
    """doc id -> {segment id: text} in force at as_of, as known at known_at."""
    out = {}
    for doc_id in ids.values():
        res = await ledger.resolve(doc_id, as_of=as_of, known_at=known_at)
        out[doc_id] = (
            {} if res is None else {s.segment_id: s.text for s in res.segments}
        )
    return out


def assert_sound(hits, want, where):
    for h in hits:
        segs = want.get(h.document_id)
        assert segs is not None, f"{where}: hit from an unknown document {h.id}"
        assert h.segment_id in segs, (
            f"{where}: {h.text!r} ({h.id}) is not in force as known then; "
            f"expected one of {sorted(segs.values())}"
        )
        assert h.text == segs[h.segment_id], f"{where}: text differs for {h.id}"


async def check(history, qs):
    ledger, store, ids, instants = await build(history)
    query = " ".join(
        f"{d} clause{i} rev{r} body" for d in DOCS for i in range(4) for r in range(3)
    )
    k = len(store.rows) + 5
    for as_of_n, known_n in qs:
        as_of = day(as_of_n)
        known_at = None if known_n is None else instants[known_n % len(instants)]
        want = await expected(ledger, ids, as_of, known_at)
        where = f"as_of={as_of} known_at={known_n}"
        hits = await ledger.search(
            query, k, as_of=as_of, known_at=known_at, track=False
        )
        assert_sound(hits, want, f"Ledger.search {where}")
        for label, wrapped in wraps(ledger, store):
            hits = await wrapped.search(query, k, as_of=as_of, known_at=known_at)
            assert_sound(hits, want, f"wrap {label} {where}")
            got = {(h.document_id, h.segment_id) for h in hits}
            missing = [
                text
                for doc_id, segs in want.items()
                for sid, text in segs.items()
                if (doc_id, sid) not in got
            ]
            assert not missing, f"wrap {label} {where}: missing {missing}"
    return ledger, ids, instants


@SETTINGS
@given(histories, queries)
def test_every_hit_is_in_force_as_known_then_and_none_is_missing(history, qs):
    asyncio.run(check(history, qs))


async def consistency(history, qs):
    ledger, _, ids, instants = await build(history)
    now = ledger.now()
    for as_of_n, _ in qs:
        as_of = day(as_of_n)
        for doc_id in ids.values():
            latest = await ledger.resolve(doc_id, as_of=as_of)
            at_now = await ledger.resolve(doc_id, as_of=as_of, known_at=now)
            at_last = await ledger.resolve(doc_id, as_of=as_of, known_at=instants[-1])
            before = await ledger.resolve(doc_id, as_of=as_of, known_at=instants[0])
            assert before is None  # nothing was known before the first document
            views = [
                None
                if r is None
                else (r.version.id, [s.segment_id for s in r.segments])
                for r in (latest, at_now, at_last)
            ]
            assert views[0] == views[1] == views[2]


@SETTINGS
@given(histories, queries)
def test_known_at_none_is_known_now_and_the_past_is_fixed(history, qs):
    asyncio.run(consistency(history, qs))


async def past_is_stable(history, qs):
    """What was known at an instant does not change when more is recorded."""
    ledger, _, ids, instants = await build(history)
    answers = {}
    for as_of_n, known_n in qs:
        if known_n is None:
            continue
        t = instants[known_n % len(instants)]
        for doc_id in ids.values():
            r = await ledger.resolve(doc_id, as_of=day(as_of_n), known_at=t)
            answers[(as_of_n, t, doc_id)] = None if r is None else r.version.id
    # record more on every document, backdated to the earliest date
    for key, doc_id in ids.items():
        with contextlib.suppress(LedgerError):  # e.g. every version withdrawn
            await ledger.ingest(doc_id, text(key, {9: 9}), effective_from=day(-1))
    for (as_of_n, t, doc_id), version in answers.items():
        r = await ledger.resolve(doc_id, as_of=day(as_of_n), known_at=t)
        assert (None if r is None else r.version.id) == version


@SETTINGS
@given(histories, queries)
def test_what_was_known_then_does_not_change_later(history, qs):
    asyncio.run(past_is_stable(history, qs))
