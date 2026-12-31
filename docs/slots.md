# Fact slots

> Exact values on each version (a refund window, a fee, a limit), read at any date, diffed between versions, and used to answer a question that asks for one.

[← Home](index.md)

Text search finds the passage that looks most like the question. When a
document says "refunds within 30 days" and "exchanges within 60 days", the
passage it finds can be the wrong one, and the number in it is then wrong
too. A slot is the value itself: named, typed, and versioned with the text.

Every example here runs as written, with top-level `await` (`python -m
asyncio` or a notebook), and the test suite checks each output shown.

## Slots on a version

A slot is a `Slot(name, value, type, unit, source, expires_on)`. Pass
values with `slots=` on `create_document`, `ingest` or `edit`, or have a
`SlotExtractor` read them from the text. `RegexSlotExtractor` takes one
pattern per slot; the first group is the value.

```python
from datetime import date, datetime, timedelta, timezone

from recensio import Ledger, Lines, MemoryStore, RegexSlotExtractor, SlotPattern


class Clock:  # a fixed clock, so the times below are the same on every run
    t = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        Clock.t += timedelta(days=1)
        return Clock.t


ledger = Ledger(
    MemoryStore(),
    segmenter=Lines(),
    clock=Clock(),
    slot_extractor=RegexSlotExtractor(
        {
            "refund_window_days": SlotPattern(r"within (\d+) days", "duration"),
            "shipping_fee": SlotPattern(r"costs (\d+\.\d+) EUR", "money", "EUR"),
        }
    ),
    slot_lexicon={"return period": "refund_window_days"},
)
doc, v1 = await ledger.create_document(
    "refunds",
    "Refunds",
    "Refunds are accepted within 30 days.\nShipping costs 4.90 EUR.",
    effective_from=date(2026, 1, 1),
)
v2 = await ledger.ingest(
    doc.id,
    "Refunds are accepted within 14 days.\nShipping costs 4.90 EUR.",
    effective_from=date(2026, 6, 1),
)
for on in (date(2026, 3, 1), date(2026, 7, 1)):
    print(on, {name: (s.value, s.unit) for name, s in (await ledger.slots("refunds", as_of=on)).items()})
```

```text
2026-03-01 {'refund_window_days': (30, 'days'), 'shipping_fee': ('4.90', 'EUR')}
2026-07-01 {'refund_window_days': (14, 'days'), 'shipping_fee': ('4.90', 'EUR')}
```

`ledger.get_slot(document, name, as_of=, known_at=, scope=)` reads one slot;
`ledger.slots(...)` reads them all. Both take the same dates as `resolve`, so
a slot is bitemporal like the text it came from.

The types are `int`, `float`, `bool`, `str`, `date`, `duration` and `money`.
Without one, the type is inferred from the value. A `duration` is in days
unless given a unit. `money` needs a currency unit and is kept as an exact
decimal string, so `4.90` stays `4.90`. An extracted slot names the segment
it was read from in `source`.

A new version keeps its parent's slots. Pass a slot to set it, or `None` to
clear it; what you pass wins over what the extractor reads.

## Change a value without changing the text

`set_slots` records a new version of the latest one, with the same text and
effective date, known from now. What was known before stays readable with `known_at`, and
`diff_slots` (or `diff(...).slots`) lists what changed:

```python
learned = ledger.now()
v3 = await ledger.set_slots("refunds", {"restocking_fee_pct": 10})
print(v3.number, v3.note, v3.effective_from)
print(await ledger.get_slot("refunds", "restocking_fee_pct"))
print(await ledger.get_slot("refunds", "restocking_fee_pct", known_at=learned))
for change in await ledger.diff_slots(v2.id, v3.id):
    before = change.before.value if change.before else None
    print(change.name, before, "->", change.after.value)
```

```text
3 slots: restocking_fee_pct 2026-06-01
name='restocking_fee_pct' value=10 type='int' unit=None source=None expires_on=None
None
restocking_fee_pct None -> 10
```

Change sets carry the same slot changes, so a sink can mirror them, and a
merge is three-way per slot: two branches that change different slots merge
cleanly, and two that change the same one raise `MergeConflict` unless you
pass the value with `merge(..., slots={...})`.

## Questions about a value

When a question names a slot, `search` answers it from the slot. A
question names a slot by its words (`refund_window_days` answers "refund
window", with or without the unit word) or by a phrase in the ledger's
`slot_lexicon`. The slot in force at `as_of` comes first, on the passage it
was read from, with `"slot"` in `why` and the value in `hit.slot`:

```python
for question in ("What is the refund window?", "How long is the return period?"):
    for on in (date(2026, 3, 1), date(2026, 7, 1)):
        top = (await ledger.search(question, 3, as_of=on, track=False))[0]
        print(on, top.why, top.slot.value, "|", top.text)
```

```text
2026-03-01 ['slot', 'dense'] 30 | Refunds are accepted within 30 days.
2026-07-01 ['slot', 'dense'] 14 | Refunds are accepted within 14 days.
2026-03-01 ['slot'] 30 | Refunds are accepted within 30 days.
2026-07-01 ['slot'] 14 | Refunds are accepted within 14 days.
```

When several documents have the slot, the text search says which one the
question is about: it looks 20 hits deep, and the slot of the document with
the best hit comes first. A question the lexicon does not know is a plain
search; `search(slots=False)` turns slot answers off.

A slot with no `source` (one passed by hand) is a hit of its own, with the
text `name: value unit`.

## Schemas

A `SlotSchema` per document kind declares the names, types and units the
kind allows. A value that does not fit is refused before anything is
written:

```python
from recensio import SlotSchema, SlotSpec

ledger.slot_schemas["leave"] = SlotSchema({"max_days": SlotSpec("int")})
await ledger.create_document(
    "leave", "Leave", "Up to 20 days a year.", effective_from=date(2026, 1, 1),
    kind="leave", slots={"max_days": 20},
)
for bad in ({"max_days": "twenty"}, {"carry_over": True}):
    try:
        await ledger.set_slots("leave", bad)
    except Exception as e:
        print(type(e).__name__, "-", e)
```

```text
InvalidOps - slot 'max_days': 'twenty' is not a valid int
InvalidOps - slot 'carry_over' is not in the schema
```

`SlotSchema(..., other=True)` allows names it does not declare. A kind
with no schema takes any name, with the type inferred.

## A slot that ends

A slot can end on a date of its own, like a version can
([Expiry and links](expiry-and-links.md)). This one is set on the version
in force from 1 June, so it applies from then until its expiry:

```python
from recensio import Slot

await ledger.set_slots(
    "refunds",
    {"promo_code": Slot(name="promo_code", value="SUMMER", expires_on=date(2026, 9, 1))},
)
for on in (date(2026, 5, 31), date(2026, 8, 31), date(2026, 9, 1)):
    slot = await ledger.get_slot("refunds", "promo_code", as_of=on)
    print(on, slot.value if slot else None)
```

```text
2026-05-31 None
2026-08-31 SUMMER
2026-09-01 None
```

## Over HTTP

The FastAPI router takes `slots` when creating and ingesting, and has
`GET /documents/{ref}/slots` (with `as_of`, `known_at` and `scope`) and
`POST /documents/{ref}/slots` for `set_slots`.

## How exact is it?

`benchmarks/slots/run.py` (`slot_vs_dense`) asks 1,200 questions about one
fact of one plan on one date, over 40 seeded plan policies with five similar
facts each (two windows in days, two fees, a device limit) and 200 versions.
Every system uses Recensio's point-in-time search, so superseded versions
are already filtered out; what is measured is whether the answer is the
exact value. With `BAAI/bge-small-en-v1.5` embeddings
([results](https://github.com/ShyamSundhar1411/recensio/blob/master/benchmarks/slots/results/results.md)):

- With a phrasing the slot lexicon knows, slot answers are exact on every
  question. The number in the top passage is exact on 97.7% with the dense
  channel alone and 61.2% with the default hybrid pipeline.
- With a phrasing it does not know, search falls back to text and scores
  what text scores: 85.3% dense, 67.0% hybrid.

The synthetic facts are written in near-identical sentences on purpose, so
the text numbers are a hard case, not a typical one.
