"""Typed fact slots: exact values on a version, read at any date.

A `Slot` is a named, typed value (a number, a flag, a date, an amount) that
lives on a version next to its text, so it is versioned and bitemporal like
everything else. A version's slots are its parent's plus what it sets or
clears: a write passes `slots={"refund_days": 30, "old_name": None}` and the
rest carry over.

Slots come from the caller, from a `SlotExtractor` run on the text a write
adds (`RegexSlotExtractor` by default, or your own, like an LLM one), and from
connectors. A `SlotSchema` per document kind declares names, types and units;
values are checked on write. Without one, any name is accepted and the type
is inferred.

Reads: `Ledger.get_slot(document, name, as_of=, known_at=, scope=)`,
`Ledger.slots(...)`, `Ledger.diff_slots(a, b)`, and `Ledger.diff` lists slot
changes too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from recensio.dag import MergeConflict
from recensio.model import Slot, SlotChange, SlotType
from recensio.segment import Segment

__all__ = [
    "RegexSlotExtractor",
    "SlotLexicon",
    "SlotExtractor",
    "SlotPattern",
    "SlotSchema",
    "SlotSpec",
    "apply_slot_changes",
    "as_slot",
    "diff_slots",
    "live_slots",
    "merge_slots",
]

SlotInput = Slot | Mapping[str, Any] | Any


def as_slot(name: str, value: SlotInput) -> Slot:
    """`value` as a Slot named `name`: a Slot, a mapping of Slot fields, or a
    bare value (type inferred)."""
    if isinstance(value, Slot):
        return value if value.name == name else value.model_copy(update={"name": name})
    if isinstance(value, Mapping):
        return Slot.model_validate({**value, "name": name})
    return Slot(name=name, value=value)


@dataclass(frozen=True)
class SlotSpec:
    """What a schema allows for one slot name."""

    type: SlotType | str
    unit: str | None = None


@dataclass
class SlotSchema:
    """The slots one document kind may carry. `other=True` lets names the
    schema does not declare through, with inferred types."""

    fields: Mapping[str, SlotSpec | SlotType | str]
    other: bool = False

    def spec(self, name: str) -> SlotSpec | None:
        got = self.fields.get(name)
        if got is None or isinstance(got, SlotSpec):
            return got
        return SlotSpec(got)

    def check(self, slot: Slot) -> Slot:
        """`slot` as the schema has it, or ValueError."""
        spec = self.spec(slot.name)
        if spec is None:
            if self.other:
                return slot
            raise ValueError(f"slot {slot.name!r} is not in the schema")
        kind = SlotType(spec.type)
        unit = slot.unit if spec.unit is None else spec.unit
        if slot.unit is not None and spec.unit is not None and slot.unit != spec.unit:
            raise ValueError(
                f"slot {slot.name!r}: unit {slot.unit!r}, the schema says {spec.unit!r}"
            )
        if slot.type == kind and slot.unit == unit:
            return slot
        return Slot.model_validate(
            {**slot.model_dump(), "type": kind, "unit": unit, "value": slot.value}
        )


@runtime_checkable
class SlotExtractor(Protocol):
    """Reads slots from the segments a write adds. Each slot found should
    name its segment in `source`."""

    def extract(self, segments: Sequence[Segment]) -> Mapping[str, Slot]:
        ...


@dataclass(frozen=True)
class SlotPattern:
    """A regex whose first group is the value; `type` and `unit` as in Slot.
    A DATE value is read as ISO (YYYY-MM-DD)."""

    pattern: str
    type: SlotType | str = SlotType.STR
    unit: str | None = None
    flags: int = re.IGNORECASE


@dataclass
class RegexSlotExtractor:
    """Slots from regex patterns, first match in text order wins.

    RegexSlotExtractor({
        "refund_window_days": SlotPattern(r"refunds? within (\\d+) days",
                                          "duration", "days"),
    })
    """

    patterns: Mapping[str, SlotPattern]
    _compiled: dict[str, re.Pattern[str]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._compiled = {
            name: re.compile(p.pattern, p.flags) for name, p in self.patterns.items()
        }

    def extract(self, segments: Sequence[Segment]) -> Mapping[str, Slot]:
        out: dict[str, Slot] = {}
        for seg in segments:
            for name, rx in self._compiled.items():
                if name in out:
                    continue
                m = rx.search(seg.text)
                if m is None:
                    continue
                p = self.patterns[name]
                raw = m.group(1) if m.groups() else m.group(0)
                out[name] = Slot(
                    name=name,
                    value=_parse(raw, SlotType(p.type)),
                    type=p.type,
                    unit=p.unit,
                    source=seg.id,
                )
        return out


def _parse(raw: str, kind: SlotType) -> Any:
    raw = raw.strip()
    if kind == SlotType.INT:
        return int(raw.replace(",", ""))
    if kind in (SlotType.FLOAT, SlotType.DURATION):
        return float(raw.replace(",", ""))
    if kind == SlotType.MONEY:
        return raw.replace(",", "")
    if kind == SlotType.BOOL:
        return raw.lower() in ("yes", "true", "1", "on")
    if kind == SlotType.DATE:
        return date.fromisoformat(raw)
    return raw


def apply_slot_changes(
    base: Iterable[Slot],
    changes: Mapping[str, SlotInput | None] | None,
    extracted: Mapping[str, Slot] | None = None,
    schema: SlotSchema | None = None,
) -> list[Slot]:
    """`base` with `extracted` and then `changes` applied (a None value clears
    a slot), checked against `schema`, sorted by name."""
    out = {s.name: s for s in base}
    for name, slot in (extracted or {}).items():
        out[name] = slot
    for name, value in (changes or {}).items():
        if value is None:
            out.pop(name, None)
        elif name in out and not isinstance(value, (Slot, Mapping)):
            # a bare value for a slot that exists keeps its type and unit
            old = out[name]
            out[name] = Slot(name=name, value=value, type=old.type, unit=old.unit)
        else:
            out[name] = as_slot(name, value)
    if schema is not None:
        out = {n: schema.check(s) for n, s in out.items()}
    return [out[n] for n in sorted(out)]


def merge_slots(
    base: Iterable[Slot],
    ours: Iterable[Slot],
    theirs: Iterable[Slot],
    resolved: Iterable[str] = (),
) -> list[Slot]:
    """Three-way merge, per slot. Raises MergeConflict when both sides changed
    one slot differently (or one changed it and the other cleared it), unless
    its name is in `resolved` (the caller sets it; ours is kept meanwhile)."""
    settled = set(resolved)
    b, o, t = ({s.name: s for s in x} for x in (base, ours, theirs))
    out: dict[str, Slot] = {}
    conflicts = []
    for name in sorted(b.keys() | o.keys() | t.keys()):
        was, mine, other = b.get(name), o.get(name), t.get(name)
        if mine == other:
            chosen = mine
        elif mine == was:
            chosen = other
        elif other == was or name in settled:
            chosen = mine
        else:
            conflicts.append(f"both sides changed slot {name!r}")
            continue
        if chosen is not None:
            out[name] = chosen
    if conflicts:
        raise MergeConflict(conflicts)
    return [out[n] for n in sorted(out)]


def diff_slots(a: Iterable[Slot], b: Iterable[Slot]) -> list[SlotChange]:
    """What changed from slots `a` to slots `b`, by name."""
    sa, sb = {s.name: s for s in a}, {s.name: s for s in b}
    return [
        SlotChange(name=n, before=sa.get(n), after=sb.get(n))
        for n in sorted(sa.keys() | sb.keys())
        if sa.get(n) != sb.get(n)
    ]


def live_slots(slots: Iterable[Slot], as_of: date | None) -> list[Slot]:
    """The slots not expired on `as_of` (None: no date, so none has)."""
    return [
        s
        for s in slots
        if as_of is None or s.expires_on is None or s.expires_on > as_of
    ]


_WORDS = re.compile(r"[^a-z0-9]+")
# a last word that names a unit, dropped to make a shorter phrase
_UNIT_WORDS = {"days", "day", "hours", "hour", "weeks", "months", "years", "pct"}
_UNIT_WORDS |= {"percent", "count", "amount", "eur", "usd", "gbp"}


def _norm(text: str) -> str:
    return f" {_WORDS.sub(' ', text.lower()).strip()} "


@dataclass
class SlotLexicon:
    """Maps phrases in a question to slot names.

    Every slot name is a phrase of its own words ("refund_window_days" is
    "refund window days", and "refund window" without the unit word);
    `phrases` adds others ({"return period": "refund_window_days"}). A
    phrase matches as whole words, case and punctuation ignored.
    """

    phrases: Mapping[str, str] = field(default_factory=dict)

    def match(self, query: str, names: Iterable[str]) -> list[str]:
        """The slot names `query` asks about, longest phrase first."""
        q = _norm(query)
        found: dict[str, int] = {}
        candidates = [(p, n) for p, n in self.phrases.items()]
        for name in names:
            words = name.lower().replace("_", " ").split()
            candidates.append((" ".join(words), name))
            if len(words) > 1 and words[-1] in _UNIT_WORDS:
                candidates.append((" ".join(words[:-1]), name))
        for phrase, name in candidates:
            p = _norm(phrase)
            if p.strip() and p in q:
                found[name] = max(found.get(name, 0), len(p))
        return sorted(found, key=lambda n: (-found[n], n))
