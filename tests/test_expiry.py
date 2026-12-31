"""Expiry: a version in force on [effective_from, expires_on)."""

from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import ExpiryFallback, Ledger, LedgerError, Lines, MemoryStore
from recensio.chain import version_hash
from recensio.lifecycle import OpType
from recensio.model import Op, Version

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days=1):
        self.t += timedelta(days=days)
        return self.t


async def promo(on_expiry=ExpiryFallback.PREVIOUS):
    """Shipping costs 5 from January; free in March only."""
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, v1 = await ledger.create_document(
        "shipping", "Shipping", "shipping costs 5 euros", effective_from=D(2025, 1, 1)
    )
    clock.advance()
    v2 = await ledger.ingest(
        doc.id,
        "shipping is free",
        effective_from=D(2025, 3, 1),
        expires_on=D(2025, 4, 1),
        on_expiry=on_expiry,
    )
    clock.advance()
    return ledger, clock, doc, v1, v2


async def text(ledger, doc, on, **kw):
    res = await ledger.resolve(doc.id, as_of=on, **kw)
    return None if res is None else " | ".join(s.text for s in res.segments)


async def test_the_previous_version_shows_through_after_an_expiry():
    ledger, _, doc, v1, v2 = await promo()
    assert v2.expires_on == D(2025, 4, 1) and v2.on_expiry == "previous"
    assert await text(ledger, doc, D(2025, 2, 28)) == "shipping costs 5 euros"
    assert await text(ledger, doc, D(2025, 3, 31)) == "shipping is free"
    assert await text(ledger, doc, D(2025, 4, 1)) == "shipping costs 5 euros"


async def test_nothing_is_in_force_after_an_expiry_with_no_fallback():
    ledger, _, doc, *_ = await promo(on_expiry="none")
    assert await text(ledger, doc, D(2025, 3, 31)) == "shipping is free"
    assert await text(ledger, doc, D(2025, 4, 1)) is None
    hits = await ledger.search("shipping", 5, as_of=D(2025, 4, 2), track=False)
    assert hits == []


async def test_a_later_version_takes_over_after_the_expiry():
    ledger, _, doc, *_ = await promo(on_expiry="none")
    await ledger.ingest(doc.id, "shipping costs 6 euros", effective_from=D(2025, 5, 1))
    assert await text(ledger, doc, D(2025, 4, 15)) is None
    assert await text(ledger, doc, D(2025, 5, 1)) == "shipping costs 6 euros"


async def test_records_end_on_the_expiry():
    ledger, _, doc, *_ = await promo()
    spans = sorted(
        (r.text, r.valid_from, r.valid_to) for r in await ledger.records() if r.text
    )
    assert spans == [
        ("shipping costs 5 euros", D(2025, 1, 1), D(2025, 3, 1)),
        ("shipping costs 5 euros", D(2025, 4, 1), None),
        ("shipping is free", D(2025, 3, 1), D(2025, 4, 1)),
    ]


async def test_search_follows_the_expiry():
    ledger, *_ = await promo()

    async def found(on):
        hits = await ledger.search("shipping free euros", 5, as_of=on, track=False)
        return [h.text for h in hits]

    assert await found(D(2025, 3, 15)) == ["shipping is free"]
    assert await found(D(2025, 4, 15)) == ["shipping costs 5 euros"]


async def test_a_fix_to_a_promotion_keeps_its_expiry():
    ledger, _, doc, _, v2 = await promo()
    v3 = await ledger.ingest(
        doc.id, "shipping is free in March", effective_from=D(2025, 3, 15)
    )
    assert v3.expires_on == D(2025, 4, 1) and v3.parents == [v2.id]
    assert await text(ledger, doc, D(2025, 3, 20)) == "shipping is free in March"
    assert await text(ledger, doc, D(2025, 4, 1)) == "shipping costs 5 euros"


async def test_an_expiry_already_passed_is_not_inherited():
    ledger, _, doc, *_ = await promo()
    v3 = await ledger.ingest(
        doc.id, "shipping costs 6 euros", effective_from=D(2025, 4, 1)
    )
    assert v3.expires_on is None
    assert await text(ledger, doc, D(2025, 9, 1)) == "shipping costs 6 euros"


async def test_a_correction_on_the_same_date_does_not_show_through():
    """v3 corrects v1 from v1's own date and expires; v1 was replaced by it,
    so nothing from that date shows after the expiry: only what came before."""
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, v0 = await ledger.create_document(
        "rule", "Rule", "old rule", effective_from=D(2025, 1, 1)
    )
    clock.advance()
    v1 = await ledger.ingest(doc.id, "rule with a typo", effective_from=D(2025, 2, 1))
    clock.advance()
    await ledger.ingest(
        doc.id,
        "rule, corrected",
        effective_from=D(2025, 2, 1),
        expires_on=D(2025, 6, 1),
    )
    assert v1 is not None
    assert await text(ledger, doc, D(2025, 5, 1)) == "rule, corrected"
    assert await text(ledger, doc, D(2025, 6, 1)) == "old rule"


async def test_set_expiry_is_a_new_version_and_the_old_answer_stays_known():
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, v1 = await ledger.create_document(
        "waiver", "Waiver", "late fees waived", effective_from=D(2025, 1, 1)
    )
    clock.advance()
    before = clock()
    clock.advance()
    v2 = await ledger.set_expiry(doc.id, D(2025, 7, 1), on_expiry="none")
    assert v2.parents == [v1.id] and v2.effective_from == v1.effective_from
    assert (v2.added, v2.removed, v2.note) == (0, 0, "expires on 2025-07-01")
    assert await text(ledger, doc, D(2025, 8, 1)) is None
    assert await text(ledger, doc, D(2025, 8, 1), known_at=before) == (
        "late fees waived"
    )
    assert await ledger.set_expiry(doc.id, D(2025, 7, 1), on_expiry="none") is None
    clock.advance()
    v3 = await ledger.set_expiry(doc.id, None)
    assert v3.expires_on is None and v3.note == "no expiry"
    assert await text(ledger, doc, D(2025, 8, 1)) == "late fees waived"


async def test_an_expiry_must_be_after_the_effective_date():
    ledger, _, doc, *_ = await promo()
    with pytest.raises(LedgerError, match="after effective_from"):
        await ledger.ingest(
            doc.id, "x", effective_from=D(2025, 5, 1), expires_on=D(2025, 5, 1)
        )


async def test_the_expiry_dates_are_change_dates():
    ledger, _, doc, *_ = await promo()
    hist = await ledger.history_range(doc.id, D(2025, 1, 1), D(2025, 12, 31))
    on_expiry = [(t.on, t.kind) for t in hist.transitions if t.on == D(2025, 4, 1)]
    assert on_expiry and all(k == "changed" for _, k in on_expiry)


async def test_the_chain_covers_the_expiry_and_old_hashes_stay_valid():
    ledger, _, doc, *_ = await promo()
    await ledger.set_expiry(doc.id, D(2025, 5, 1))
    assert (await ledger.verify_chain()).ok

    base = Version(document_id="d", number=1, effective_from=D(2025, 1, 1))
    ops = [Op(kind=OpType.ADD, segment_id="s", order_key="a")]
    plain = version_hash(base, [], ops, {"s": "t"})
    ending = base.model_copy(update={"expires_on": D(2025, 2, 1)})
    none = ending.model_copy(update={"on_expiry": "none"})
    assert len({plain, version_hash(ending, [], ops, {"s": "t"})}) == 2
    assert version_hash(ending, [], ops, {"s": "t"}) != version_hash(
        none, [], ops, {"s": "t"}
    )
    # a version without an expiry hashes as it did before expiry existed
    assert (
        version_hash(base.model_copy(update={"on_expiry": "none"}), [], ops, {"s": "t"})
        == plain
    )


async def test_an_expiry_survives_a_sql_store(tmp_path):
    pytest.importorskip("aiosqlite")
    from recensio.store.sqlalchemy import SqlAlchemyStore

    url = f"sqlite+aiosqlite:///{tmp_path / 'kb.sqlite'}"
    store = SqlAlchemyStore(url)
    await store.create_all()
    ledger = Ledger(store, segmenter=Lines())
    doc, _ = await ledger.create_document(
        "promo",
        "Promo",
        "ten percent off",
        effective_from=D(2025, 3, 1),
        expires_on=D(2025, 4, 1),
        on_expiry="none",
    )
    await store.engine.dispose()

    store = SqlAlchemyStore(url)
    reopened = Ledger(store, segmenter=Lines())
    v = await reopened.head(doc.id)
    assert (v.expires_on, v.on_expiry) == (D(2025, 4, 1), "none")
    assert await reopened.resolve(doc.id, as_of=D(2025, 4, 1)) is None
    assert (await reopened.verify_chain()).ok
    await store.engine.dispose()
