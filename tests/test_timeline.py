"""Range queries and bisect (recensio.timeline)."""

import random
from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import Ledger, LedgerError, Lines, MemoryStore
from recensio.timeline import Axis, TransitionKind

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days=1):
        self.t += timedelta(days=days)
        return self.t


async def policy():
    """a, b in force from January; b changes in June, c arrives in September,
    a goes in January 2026; each recorded a day after the last."""
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, v1 = await ledger.create_document(
        "policy",
        "Policy",
        "a: refunds in 30 days\nb: shipping is free",
        effective_from=D(2025, 1, 1),
    )
    clock.advance()
    v2 = await ledger.ingest(
        doc.id,
        "a: refunds in 30 days\nb: shipping costs 5 euros",
        effective_from=D(2025, 6, 1),
    )
    clock.advance()
    v3 = await ledger.ingest(
        doc.id,
        "a: refunds in 30 days\nb: shipping costs 5 euros\nc: returns by post",
        effective_from=D(2025, 9, 1),
    )
    clock.advance()
    v4 = await ledger.ingest(
        doc.id,
        "b: shipping costs 5 euros\nc: returns by post",
        effective_from=D(2026, 1, 1),
    )
    clock.advance()
    return ledger, doc, clock, [v1, v2, v3, v4]


async def test_history_range_lists_what_changed_and_when():
    ledger, doc, _, (v1, v2, v3, v4) = await policy()
    h = await ledger.history_range("policy", D(2025, 3, 1), D(2026, 3, 1))
    assert h.initial.version.id == v1.id
    got = [
        (
            t.on,
            t.kind,
            t.before.text if t.before else None,
            t.after.text if t.after else None,
        )
        for t in h.transitions
    ]
    assert got == [
        (D(2025, 6, 1), "changed", "b: shipping is free", "b: shipping costs 5 euros"),
        (D(2025, 9, 1), "added", None, "c: returns by post"),
        (D(2026, 1, 1), "removed", "a: refunds in 30 days", None),
    ]
    assert [t.version_number for t in h.transitions] == [2, 3, 4]
    # the end is exclusive, and nothing before the start is listed
    h = await ledger.history_range("policy", D(2025, 6, 1), D(2025, 9, 1))
    assert h.initial.version.id == v2.id and h.transitions == []
    with pytest.raises(ValueError):
        await ledger.history_range("policy", D(2025, 6, 1), D(2025, 6, 1))


async def test_history_range_as_known_at_a_time():
    ledger, doc, clock, (v1, v2, v3, v4) = await policy()
    h = await ledger.history_range(
        "policy", D(2025, 1, 1), D(2027, 1, 1), known_at=v2.published_at
    )
    assert [t.on for t in h.transitions] == [D(2025, 6, 1)]


async def test_history_range_for_a_scope_overlay():
    ledger, doc, _, (v1, *_) = await policy()
    await ledger.ingest(
        doc.id,
        "a: refunds in 60 days\nb: shipping is free",
        effective_from=D(2025, 2, 1),
        scope="acme",
        parent=v1.id,
        branch=True,
    )
    h = await ledger.history_range("policy", D(2025, 1, 1), D(2025, 3, 1), scope="acme")
    (t,) = h.transitions
    assert (t.on, t.kind) == (D(2025, 2, 1), TransitionKind.CHANGED)
    assert t.after.text == "a: refunds in 60 days"


async def test_search_range_groups_a_segment_with_what_replaced_it():
    ledger, *_ = await policy()
    out = await ledger.search_range("shipping", D(2025, 1, 1), D(2025, 12, 31), k=3)
    top = out[0]
    assert [r.text for r in top.records] == [
        "b: shipping is free",
        "b: shipping costs 5 euros",
    ]
    assert top.records[0].valid_to == top.records[1].valid_from == D(2025, 6, 1)
    # a range inside one version's interval sees only that record
    out = await ledger.search_range("shipping", D(2025, 7, 1), D(2025, 8, 1), k=3)
    assert [r.text for r in out[0].records] == ["b: shipping costs 5 euros"]
    # nothing outside the range: "c" arrives in September
    out = await ledger.search_range("returns", D(2025, 1, 1), D(2025, 6, 1), k=5)
    assert all("returns" not in r.text for g in out for r in g.records)


async def test_bisect_finds_where_a_document_answer_changed():
    ledger, doc, _, (v1, v2, v3, v4) = await policy()
    result = await ledger.bisect(
        lambda r: "free" in r.text, document="policy", start=D(2025, 1, 1)
    )
    assert result.baseline is True
    flip = result.flip
    assert (flip.before, flip.after) == (D(2025, 1, 1), D(2025, 6, 1))
    assert flip.passed_after is False
    assert [v.number for v in flip.versions_before] == [1]
    assert [v.number for v in flip.versions_after] == [2]
    assert [s.text for s in flip.diff.added] == ["b: shipping costs 5 euros"]
    assert result.steps <= result.points


async def test_bisect_over_knowledge_time_finds_the_backdated_correction():
    ledger, doc, clock, (v1, v2, v3, v4) = await policy()
    clock.advance(10)
    fix = await ledger.ingest(
        doc.id,
        "a: refunds in 14 days\nb: shipping costs 5 euros\nc: returns by post",
        effective_from=D(2025, 9, 1),
        parent=v3.id,
        branch=True,
        note="the September text was wrong",
        author="legal",
    )
    clock.advance(10)
    result = await ledger.bisect(
        lambda r: "30 days" in r.text,
        document="policy",
        over="known",
        as_of=D(2025, 10, 1),
    )
    assert result.axis is Axis.KNOWN
    assert result.flip.after == fix.published_at
    (after,) = result.flip.versions_after
    assert (after.author, after.note) == ("legal", "the September text was wrong")
    with pytest.raises(ValueError):
        await ledger.bisect(
            lambda r: True, document="policy", over="known", known_at=clock()
        )


async def test_bisect_a_query_and_exhaustive_flips():
    ledger, doc, _, _ = await policy()
    await ledger.ingest(
        doc.id, "b: shipping is free\nc: returns by post", effective_from=D(2026, 6, 1)
    )

    def free(hits):
        return any("shipping is free" in h.text for h in hits)

    one = await ledger.bisect(free, query="shipping", start=D(2025, 1, 1))
    every = await ledger.bisect(
        free, query="shipping", start=D(2025, 1, 1), exhaustive=True
    )
    # binary search assumes one flip: free, not free, free again ends where it began
    assert one.flips == []
    assert [(f.before, f.after) for f in every.flips] == [
        (D(2025, 1, 1), D(2025, 6, 1)),
        (D(2026, 1, 1), D(2026, 6, 1)),
    ]
    assert {v.number for v in every.flips[0].versions_after} == {2}
    with pytest.raises(ValueError):
        await ledger.bisect(free)


@pytest.mark.parametrize("seed", range(25))
async def test_bisect_agrees_with_an_exhaustive_scan(seed):
    """For a check that flips once, binary search finds the scan's flip."""
    rnd = random.Random(seed)
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, _ = await ledger.create_document("d", "D", "x 0", effective_from=D(2025, 1, 1))
    versions = []
    for n in range(1, rnd.randint(3, 25)):
        clock.advance()
        try:
            v = await ledger.ingest(
                doc.id,
                f"x {n}",
                effective_from=D(2025, 1, 1) + timedelta(days=rnd.randint(0, 400)),
            )
            versions.append(v)
            if rnd.random() < 0.15:
                clock.advance()
                await ledger.withdraw(v.id, "test")
        except LedgerError:
            continue
    threshold = D(2025, 1, 1) + timedelta(days=rnd.randint(0, 400))

    def check(res):  # the in-force version took effect before the threshold
        return res is not None and res.version.effective_from < threshold

    one = await ledger.bisect(check, document="d", start=D(2025, 1, 1))
    every = await ledger.bisect(
        check, document="d", start=D(2025, 1, 1), exhaustive=True
    )
    assert len(every.flips) <= 1
    assert [f.after for f in one.flips] == [f.after for f in every.flips]
    assert one.steps <= every.steps
