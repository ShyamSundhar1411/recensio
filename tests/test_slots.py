"""Typed fact slots: exact values on versions, read at any date."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from recensio import (
    Ledger,
    LedgerError,
    Lines,
    MemoryStore,
    RegexSlotExtractor,
    Slot,
    SlotPattern,
    SlotSchema,
    SlotSpec,
)
from recensio.dag import MergeConflict

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days=1):
        self.t += timedelta(days=days)
        return self.t


def make(**kw):
    clock = Clock()
    return Ledger(MemoryStore(), segmenter=Lines(), clock=clock, **kw), clock


async def policy(ledger, clock):
    doc, v1 = await ledger.create_document(
        "refunds",
        "Refunds",
        "Refunds within 30 days.",
        effective_from=D(2025, 1, 1),
        slots={
            "refund_window_days": 30,
            "fee": Slot(name="fee", value="4.90", type="money", unit="EUR"),
        },
    )
    clock.advance()
    return doc, v1


async def test_slots_are_read_at_any_date():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    v2 = await ledger.ingest(
        doc.id,
        "Refunds within 14 days.",
        effective_from=D(2025, 6, 1),
        slots={"refund_window_days": 14},
    )
    assert v2.slots[0].name == "fee"  # carried over, sorted by name
    assert (
        await ledger.get_slot("refunds", "refund_window_days", D(2025, 5, 31))
    ).value == 30
    assert (
        await ledger.get_slot("refunds", "refund_window_days", D(2025, 6, 1))
    ).value == 14
    fee = await ledger.get_slot("refunds", "fee", D(2025, 7, 1))
    assert (fee.value, fee.type, fee.unit) == ("4.90", "money", "EUR")
    assert await ledger.get_slot("refunds", "fee", D(2024, 12, 31)) is None


async def test_a_text_change_keeps_slots_and_none_clears_one():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    v2 = await ledger.ingest(doc.id, "Refunds within 30 days, no questions asked.")
    assert v2.slots == v1.slots
    v3 = await ledger.ingest(doc.id, "Refunds within 30 days.", slots={"fee": None})
    assert [s.name for s in v3.slots] == ["refund_window_days"]


async def test_a_slot_only_change_is_a_version_and_a_repeat_is_not():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    v2 = await ledger.ingest(
        doc.id, "Refunds within 30 days.", slots={"fee": Decimal("5.50")}
    )
    assert v2 is not None and (v2.added, v2.removed) == (0, 0)
    assert (
        await ledger.ingest(
            doc.id, "Refunds within 30 days.", slots={"fee": Decimal("5.50")}
        )
        is None
    )


async def test_set_slots_is_bitemporal():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    before = clock.advance()
    clock.advance()
    v2 = await ledger.set_slots("refunds", {"refund_window_days": 45})
    assert (v2.note, v2.effective_from, v2.parents) == (
        "slots: refund_window_days",
        v1.effective_from,
        [v1.id],
    )
    assert (await ledger.get_slot("refunds", "refund_window_days")).value == 45
    old = await ledger.get_slot("refunds", "refund_window_days", known_at=before)
    assert old.value == 30
    assert await ledger.set_slots("refunds", {"refund_window_days": 45}) is None


async def test_the_extractor_reads_slots_from_new_text():
    extractor = RegexSlotExtractor(
        {"refund_window_days": SlotPattern(r"refunds within (\d+) days", "duration")}
    )
    ledger, clock = make(slot_extractor=extractor)
    doc, v1 = await ledger.create_document(
        "refunds",
        "Refunds",
        "Intro.\nRefunds within 30 days.",
        effective_from=D(2025, 1, 1),
    )
    slot = v1.slots[0]
    assert (slot.value, slot.type, slot.unit) == (30, "duration", "days")
    res = await ledger.resolve("refunds")
    assert slot.source == res.segments[1].segment_id
    v2 = await ledger.ingest(
        doc.id, "Intro.\nRefunds within 14 days.", effective_from=D(2025, 6, 1)
    )
    assert v2.slots[0].value == 14
    # what the caller passes wins over what is extracted
    v3 = await ledger.ingest(
        doc.id, "Intro.\nRefunds within 7 days.", slots={"refund_window_days": 10}
    )
    assert v3.slots[0].value == 10


async def test_a_schema_checks_names_types_and_units():
    schema = SlotSchema(
        {
            "refund_window_days": SlotSpec("duration", "days"),
            "fee": SlotSpec("money", "EUR"),
        }
    )
    ledger, clock = make(slot_schemas={"policy": schema})
    doc, v1 = await ledger.create_document(
        "refunds",
        "Refunds",
        "x",
        effective_from=D(2025, 1, 1),
        kind="policy",
        slots={"refund_window_days": 30, "fee": "4.90"},
    )
    assert {s.name: (s.type, s.unit) for s in v1.slots} == {
        "fee": ("money", "EUR"),
        "refund_window_days": ("duration", "days"),
    }
    with pytest.raises(LedgerError, match="not in the schema"):
        await ledger.set_slots("refunds", {"colour": "red"})
    with pytest.raises(LedgerError, match="is not a valid money"):
        await ledger.set_slots("refunds", {"fee": "cheap"})
    with pytest.raises(LedgerError, match="unit"):
        await ledger.set_slots(
            "refunds", {"fee": Slot(name="fee", value="5", type="money", unit="USD")}
        )
    # other kinds have no schema: anything goes
    await ledger.create_document(
        "note", "Note", "y", effective_from=D(2025, 1, 1), slots={"colour": "red"}
    )


async def test_diff_lists_slot_changes():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    v2 = await ledger.ingest(
        doc.id, "Refunds within 14 days.", slots={"refund_window_days": 14, "fee": None}
    )
    changes = {
        c.name: (c.before and c.before.value, c.after and c.after.value)
        for c in (await ledger.diff(v1.id, v2.id)).slots
    }
    assert changes == {"fee": ("4.90", None), "refund_window_days": (30, 14)}
    assert [c.name for c in await ledger.diff_slots(v1.id, v2.id)] == [
        "fee",
        "refund_window_days",
    ]


async def test_merge_is_per_slot():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    a = await ledger.ingest(doc.id, "Refunds within 30 days.", slots={"fee": "5.00"})
    b = await ledger.ingest(
        doc.id,
        "Refunds within 30 days.",
        parent=v1.id,
        branch=True,
        slots={"refund_window_days": 21},
    )
    m = await ledger.merge(doc.id, [a.id, b.id])
    assert {s.name: s.value for s in m.slots} == {
        "fee": "5.00",
        "refund_window_days": 21,
    }

    c = await ledger.ingest(
        doc.id, "Refunds within 30 days.", slots={"refund_window_days": 7}
    )
    d = await ledger.ingest(
        doc.id,
        "Refunds within 30 days.",
        parent=m.id,
        branch=True,
        slots={"refund_window_days": 10},
    )
    with pytest.raises(MergeConflict, match="refund_window_days"):
        await ledger.merge(doc.id, [c.id, d.id])
    m2 = await ledger.merge(doc.id, [c.id, d.id], slots={"refund_window_days": 8})
    assert {s.name: s.value for s in m2.slots}["refund_window_days"] == 8


async def test_a_slot_can_expire():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    await ledger.set_slots(
        "refunds",
        {
            "promo_code": Slot(
                name="promo_code", value="SPRING", expires_on=D(2025, 4, 1)
            )
        },
    )
    assert (
        await ledger.get_slot("refunds", "promo_code", D(2025, 3, 31))
    ).value == "SPRING"
    assert await ledger.get_slot("refunds", "promo_code", D(2025, 4, 1)) is None
    assert "promo_code" in await ledger.slots("refunds")  # no date: not expired


async def test_an_overlay_sees_its_own_slots_on_newer_global_ones():
    ledger, clock = make()
    doc, v1 = await policy(ledger, clock)
    await ledger.ingest(
        doc.id,
        "Refunds within 30 days.",
        scope="acme",
        parent=v1.id,
        branch=True,
        slots={"fee": "0.00"},
        effective_from=D(2025, 2, 1),
    )
    clock.advance()
    await ledger.ingest(
        doc.id,
        "Refunds within 14 days.",
        effective_from=D(2025, 3, 1),
        slots={"refund_window_days": 14},
    )
    acme = await ledger.slots("refunds", as_of=D(2025, 3, 15), scope="acme")
    assert {n: s.value for n, s in acme.items()} == {
        "fee": "0.00",
        "refund_window_days": 14,
    }
    everyone = await ledger.slots("refunds", as_of=D(2025, 3, 15))
    assert everyone["fee"].value == "4.90"


async def test_slots_are_hashed_only_when_set():
    from recensio.chain import version_hash
    from recensio.lifecycle import OpType
    from recensio.model import Op, Version

    ledger, clock = make()
    await policy(ledger, clock)
    await ledger.set_slots("refunds", {"fee": "6.00"})
    assert (await ledger.verify_chain()).ok

    base = Version(document_id="d", number=1, effective_from=D(2025, 1, 1))
    ops = [Op(kind=OpType.ADD, segment_id="s", order_key="a")]
    plain = version_hash(base, [], ops, {"s": "t"})
    slotted = base.model_copy(update={"slots": [Slot(name="n", value=1)]})
    other = base.model_copy(update={"slots": [Slot(name="n", value=2)]})
    hashes = {version_hash(v, [], ops, {"s": "t"}) for v in (base, slotted, other)}
    assert len(hashes) == 3 and plain in hashes


async def test_slots_survive_a_sql_store(tmp_path):
    pytest.importorskip("aiosqlite")
    from recensio.store.sqlalchemy import SqlAlchemyStore

    url = f"sqlite+aiosqlite:///{tmp_path / 'kb.sqlite'}"
    store = SqlAlchemyStore(url)
    await store.create_all()
    ledger = Ledger(store, segmenter=Lines())
    await ledger.create_document(
        "terms",
        "Terms",
        "x",
        effective_from=D(2025, 1, 1),
        slots={
            "since": D(2024, 7, 1),
            "fee": Slot(name="fee", value=Decimal("1.5"), unit="EUR"),
            "open": True,
        },
    )
    await store.engine.dispose()
    store = SqlAlchemyStore(url)
    got = await Ledger(store, segmenter=Lines()).slots("terms")
    assert {n: s.value for n, s in got.items()} == {
        "fee": "1.5",
        "open": True,
        "since": D(2024, 7, 1),
    }
    await store.engine.dispose()


def test_slot_values_are_checked():
    assert Slot(name="n", value=3.0, type="int").value == 3
    for bad in (
        {"value": 1.5, "type": "money", "unit": "EUR"},
        {"value": "x", "type": "int"},
        {"value": "5", "type": "money"},
        {"value": True, "type": "int"},
        {"value": datetime(2025, 1, 1), "type": "date"},
        {"value": [1]},
    ):
        with pytest.raises(ValueError):
            Slot(name="n", **bad)


async def test_a_new_money_slot_needs_its_currency():
    ledger, clock = make()
    await policy(ledger, clock)
    with pytest.raises(
        LedgerError, match="^slot 'deposit': money needs a currency unit$"
    ):
        await ledger.set_slots("refunds", {"deposit": Decimal("10")})


async def test_change_sets_carry_slot_changes():
    from recensio import CallbackSink

    seen = []
    ledger, clock = make(sinks=[CallbackSink(seen.append)])
    doc, v1 = await policy(ledger, clock)
    seen.clear()
    v2 = await ledger.set_slots("refunds", {"refund_window_days": 14})
    [cs] = seen
    assert (cs.added, cs.removed) == ([], [])
    assert [(c.name, c.before.value, c.after.value) for c in cs.slots] == [
        ("refund_window_days", 30, 14)
    ]
    assert cs.as_dict()["slots"][0]["after"]["value"] == 14
    seen.clear()
    await ledger.withdraw(v2.id, "wrong")
    assert [(c.name, c.before.value, c.after.value) for c in seen[0].slots] == [
        ("refund_window_days", 14, 30)
    ]


async def test_search_answers_a_slot_question_from_the_slot():
    extractor = RegexSlotExtractor(
        {"refund_window_days": SlotPattern(r"refunds within (\d+) days", "duration")}
    )
    ledger, clock = make(
        slot_extractor=extractor, slot_lexicon={"return period": "refund_window_days"}
    )
    doc, v1 = await ledger.create_document(
        "refunds",
        "Refunds",
        "Shipping is free.\nRefunds within 30 days.",
        effective_from=D(2025, 1, 1),
    )
    clock.advance()
    await ledger.ingest(
        doc.id,
        "Shipping is free.\nRefunds within 14 days.",
        effective_from=D(2025, 6, 1),
    )
    for q, on, want in (
        ("what is the refund window?", D(2025, 3, 1), 30),
        ("what is the refund window?", D(2025, 7, 1), 14),
        ("how long is the return period", D(2025, 7, 1), 14),
    ):
        [top, *_] = await ledger.search(q, 3, as_of=on, track=False)
        assert top.why[0] == "slot" and top.slot.value == want
        assert top.text == f"Refunds within {want} days."
    plain = await ledger.search("shipping", 3, as_of=D(2025, 7, 1), track=False)
    assert all(h.slot is None for h in plain)
    off = await ledger.search(
        "refund window", 3, as_of=D(2025, 7, 1), slots=False, track=False
    )
    assert all("slot" not in h.why for h in off)


async def test_a_slot_without_a_source_is_a_hit_of_its_own():
    ledger, clock = make()
    await policy(ledger, clock)
    [top, *_] = await ledger.search("fee", 3, as_of=D(2025, 2, 1), track=False)
    assert (top.id, top.text, top.why) == (
        "slot:" + top.document_id + ":fee",
        "fee: 4.90 EUR",
        ["slot"],
    )


async def test_a_slot_question_takes_the_document_the_question_is_about():
    extractor = RegexSlotExtractor(
        {"refund_window_days": SlotPattern(r"within (\d+) days", "duration")}
    )
    ledger, _ = make(slot_extractor=extractor)
    for name, days in (("aurora", 30), ("boreal", 14), ("cirrus", 60)):
        await ledger.create_document(
            name,
            name.title(),
            f"On the {name.title()} plan, refunds are accepted within {days} days.",
            effective_from=D(2025, 1, 1),
        )
    for name, days in (("boreal", 14), ("cirrus", 60), ("aurora", 30)):
        [top] = await ledger.search(
            f"refund window on the {name.title()} plan", 1, track=False
        )
        assert (top.document_key, top.slot.value) == (name, days)
