"""The ledger's records: documents, versions, segments, ops, pins, tombstones.

Append-only and bitemporal. A version records *when it is in force*
(`effective_from`, valid time) and *when the ledger learned it*
(`published_at`, transaction time), so a question can be asked "as of a date,
as known at a time".
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator

from recensio.chain import ChainEvent
from recensio.clock import utcnow as _clock_utcnow
from recensio.lifecycle import (
    ExpiryFallback,
    OpType,
    VersionStatus,
    is_draft,
    is_live,
    is_withdrawn,
)

# Kept for compatibility; the values are the lifecycle enums'.
Status = VersionStatus
OpKind = OpType


# Kept here for compatibility; time comes from recensio.clock.
utcnow = _clock_utcnow


def new_id() -> str:
    return uuid.uuid4().hex


class Document(BaseModel):
    """A versioned text: a policy, contract, manual, rule, config file..."""

    id: str = Field(default_factory=new_id)
    key: str = Field(description="Stable, human-readable handle, unique per scope")
    title: str
    kind: str = "document"
    # None: global, visible to every scope. Otherwise owned by one scope.
    scope: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


class Op(BaseModel):
    """One change a version makes to its first parent's segments."""

    # use_enum_values: `kind` is stored as the plain string ("add" ...).
    model_config = {"frozen": True, "use_enum_values": True}

    kind: OpType
    segment_id: str
    order_key: str = ""


class SegmentRecord(BaseModel):
    """Content-addressed text of a segment, shared by every version that has it."""

    id: str
    text: str
    key: str | None = None


class LinkRelation(str, Enum):
    """The usual relations of a `Link`; any other string is accepted too."""

    DEPENDS_ON = "depends_on"
    IMPLEMENTS = "implements"
    SUPERSEDES = "supersedes"
    REFERENCES = "references"
    CITES = "cites"

    def __str__(self) -> str:
        return self.value


class Link(BaseModel):
    """An explicit link from a version to another document, by key.

    `pinned_version` names the version of the target the link was written
    against; the link is stale once another version of the target is in
    force (`Ledger.stale`). Links are versioned with the text: a version's
    links are its parent's unless it sets its own.
    """

    model_config = {"frozen": True, "use_enum_values": True}

    target: str = Field(min_length=1, description="The target document's key")
    relation: LinkRelation | str = LinkRelation.REFERENCES
    pinned_version: str | None = None

    def sort_key(self) -> tuple[str, str, str]:
        return (self.target, str(self.relation), self.pinned_version or "")


class SlotType(str, Enum):
    """The types a `Slot` value can have."""

    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    STR = "str"
    DATE = "date"
    DURATION = "duration"  # a number of `unit`s (default: days)
    MONEY = "money"  # a decimal amount, `unit` the currency code

    def __str__(self) -> str:
        return self.value


class Slot(BaseModel):
    """A named, typed value on a version: a fact the text states, kept exact.

    `value` is normalised to its type on creation, so it round-trips through
    any store: INT an int, FLOAT a float, BOOL a bool, STR a str, DATE a
    `date` (an ISO string is parsed), DURATION a number of `unit`s, MONEY a
    decimal string ("19.90") with `unit` the currency. Without `type` it is
    inferred from the value. `source` names the segment it came from;
    `expires_on` ends the slot on a date of its own (exclusive).
    """

    model_config = {"frozen": True, "use_enum_values": True}

    name: str = Field(min_length=1)
    value: Any
    type: SlotType | None = None
    unit: str | None = None
    source: str | None = Field(None, description="The segment it was read from")
    expires_on: date | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalise(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        value, kind = data.get("value"), data.get("type")
        if kind is None:
            kind = _infer(value)
        kind = SlotType(kind)
        data["type"] = kind
        data["value"] = _coerce(data.get("name", "?"), value, kind)
        if kind == SlotType.DURATION and not data.get("unit"):
            data["unit"] = "days"
        if kind == SlotType.MONEY and not data.get("unit"):
            raise ValueError(f"slot {data.get('name')!r}: money needs a currency unit")
        return data

    def sort_key(self) -> str:
        return self.name


def _infer(value: Any) -> SlotType:
    if isinstance(value, bool):
        return SlotType.BOOL
    if isinstance(value, int):
        return SlotType.INT
    if isinstance(value, float):
        return SlotType.FLOAT
    if isinstance(value, Decimal):
        return SlotType.MONEY
    if isinstance(value, date) and not isinstance(value, datetime):
        return SlotType.DATE
    if isinstance(value, str):
        return SlotType.STR
    raise ValueError(f"no slot type for a {type(value).__name__}: give one")


def _coerce(name: str, value: Any, kind: SlotType) -> Any:
    def bad(why: str = "") -> ValueError:
        return ValueError(f"slot {name!r}: {value!r} is not a valid {kind.value}{why}")

    if value is None:
        raise bad()
    if kind == SlotType.BOOL:
        if not isinstance(value, bool):
            raise bad()
        return value
    if kind == SlotType.INT:
        if isinstance(value, bool) or not isinstance(value, int):
            if isinstance(value, float) and value.is_integer():
                return int(value)
            raise bad()
        return value
    if kind in (SlotType.FLOAT, SlotType.DURATION):
        if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
            raise bad()
        out = float(value)
        return int(out) if kind == SlotType.DURATION and out.is_integer() else out
    if kind == SlotType.MONEY:
        if isinstance(value, (bool, float)):
            raise bad(" (give money as a string or Decimal, not a float)")
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            raise bad() from None
        if not amount.is_finite():
            raise bad()
        return format(amount, "f")
    if kind == SlotType.DATE:
        if isinstance(value, datetime):
            raise bad(" (a date, not a datetime)")
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                raise bad() from None
        raise bad()
    if not isinstance(value, str):
        raise bad()
    return value


class Version(BaseModel):
    # use_enum_values: `status` is stored as the plain string ("published" ...).
    model_config = {"use_enum_values": True}

    id: str = Field(default_factory=new_id)
    document_id: str
    number: int
    parents: list[str] = Field(default_factory=list)
    effective_from: date
    # In force on [effective_from, expires_on); None: until superseded.
    # `on_expiry` says what shows from the expiry on (recensio.resolve).
    expires_on: date | None = None
    on_expiry: ExpiryFallback = ExpiryFallback.PREVIOUS.value
    # Links to other documents (sorted, no duplicates; see `Link`).
    links: list[Link] = Field(default_factory=list)
    # Typed facts (sorted by name; see `Slot` and `recensio.slots`).
    slots: list[Slot] = Field(default_factory=list)
    recorded_at: datetime = Field(default_factory=utcnow)
    # Transaction time: when the version became visible. None while a draft.
    published_at: datetime | None = None
    author: str = "system"
    note: str = ""
    source: str = ""
    status: VersionStatus = VersionStatus.PUBLISHED.value
    # None: global. Otherwise an overlay that applies only to this scope.
    scope: str | None = None
    added: int = 0
    removed: int = 0
    moved: int = 0
    withdrawn_at: datetime | None = None
    withdrawn_reason: str | None = None
    withdrawn_by: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Versions since the nearest snapshot on the first-parent chain, and the
    # ops accumulated since it: bound the cost of materialising.
    depth: int = 0
    ops_since_snapshot: int = 0
    # Set on a version that absorbed squashed predecessors during compaction.
    compacted: dict[str, Any] | None = None
    # The hash chain (recensio.chain): this version's hash, None until its
    # history is sealed, and the publish and withdraw events about it.
    hash: str | None = None
    events: list[ChainEvent] = Field(default_factory=list)

    # Lifecycle predicates (see recensio.lifecycle).
    @property
    def is_live(self) -> bool:
        """Published and not withdrawn."""
        return is_live(self)

    @property
    def is_draft(self) -> bool:
        return is_draft(self)

    @property
    def is_withdrawn(self) -> bool:
        return is_withdrawn(self)


class Pin(BaseModel):
    """A decision relied on a version: it is never compacted or purged."""

    id: str = Field(default_factory=new_id)
    version_id: str
    document_id: str
    reason: str
    ref: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Tombstone(BaseModel):
    """What compaction removed, so history inside the range is never silently wrong."""

    id: str = Field(default_factory=new_id)
    document_id: str
    into: str | None = Field(None, description="Version that absorbed the changes")
    numbers: list[int]
    version_ids: list[str]
    recorded_from: datetime
    recorded_to: datetime
    reason: str
    created_at: datetime = Field(default_factory=utcnow)
    # What the removed versions carried of the hash chain, so it stays checkable.
    hashes: dict[str, str | None] = Field(default_factory=dict)
    events: list[ChainEvent] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Placed:
    """A segment in a materialised state: where it sits and which version added it."""

    segment_id: str
    order_key: str
    since: str


State = dict[str, Placed]


class SegmentView(BaseModel):
    segment_id: str
    text: str
    key: str | None = None
    order_key: str
    since_version_id: str
    since_number: int | None = None
    since_effective_from: date | None = None


class Resolution(BaseModel):
    """The version in force for a document on a date, for a scope, as known at a time."""

    document: Document
    version: Version
    segments: list[SegmentView]
    as_of: date | None = None
    scope: str | None = None
    known_at: datetime | None = None
    # A scope overlay and a newer global version were combined (three-way).
    merged_with: Version | None = None
    # The combination conflicted: `version` alone was used; re-base the overlay.
    conflict: bool = False
    # known_at falls inside a compacted range: the answer may be approximate.
    compacted: bool = False

    @property
    def text(self) -> str:
        return "\n".join(s.text for s in self.segments)


class SlotChange(BaseModel):
    """A slot set, changed or cleared between two versions."""

    name: str
    before: Slot | None = None
    after: Slot | None = None


class Diff(BaseModel):
    added: list[SegmentView]
    removed: list[SegmentView]
    moved: list[SegmentView] = Field(default_factory=list)
    unchanged: int
    slots: list[SlotChange] = Field(default_factory=list)
