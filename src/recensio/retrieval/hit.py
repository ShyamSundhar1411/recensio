"""A retrieval hit with its provenance: which version, valid when, and why."""

from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from recensio.model import Slot
from recensio.records import PREFIX, Record


class Citation(BaseModel):
    """What a passage needs to be cited and checked: the document, the version
    the text comes from and the date it took effect, and the character span
    in the stored segment (`segment text[start:end]` is the passage)."""

    document_key: str
    document_id: str
    version_number: int | None
    version_id: str
    effective_from: date | None = Field(
        description="The date this text took effect (the record's valid_from)"
    )
    valid_to: date | None = Field(None, description="Exclusive; None while open")
    segment_id: str
    start: int
    end: int
    scope: str | None = None

    def __str__(self) -> str:
        ref = f"{self.document_key or self.document_id} v{self.version_number}"
        since = self.effective_from.isoformat() if self.effective_from else "?"
        return (
            f"{ref}, in force from {since}, segment {self.segment_id[:12]}"
            f" chars {self.start}-{self.end}"
        )


class Hit(BaseModel):
    id: str
    text: str
    score: float = 0.0
    why: list[str] = Field(
        default_factory=list,
        description='Channels that found it: "slot", "exact", "lexical", "dense", "graph", "external"',
    )
    paths: list[tuple[str, str, str]] = Field(
        default_factory=list, description="Graph paths as (from, relation, to) triples"
    )
    channel_scores: dict[str, float] = Field(default_factory=dict)
    duplicates: list[str] = Field(
        default_factory=list,
        description="Ids of hits with the same (or nearly the same) text folded into this one",
    )
    document_id: str = ""
    document_key: str = ""
    segment_id: str = ""
    version_id: str = ""
    version_number: int | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    scope: str | None = None
    start: int | None = Field(
        None, description="Offset of `text` in the segment's text (inclusive)"
    )
    end: int | None = Field(None, description="Offset of its end (exclusive)")
    window_of: str = Field(
        "", description="Id of the whole record when this hit is a window of it"
    )
    metadata: dict[str, Any] = Field(default_factory=dict)
    slot: Slot | None = Field(
        None, description="The exact value, when a slot answered the question"
    )

    @classmethod
    def from_record(cls, record: Record, score: float, channel: str) -> "Hit":
        start, end = record.span
        return cls(
            id=record.id,
            text=record.text,
            score=score,
            why=[channel],
            channel_scores={channel: score},
            document_id=record.document_id,
            document_key=record.document_key,
            segment_id=record.segment_id,
            version_id=record.version_id,
            version_number=record.version_number,
            valid_from=record.valid_from,
            valid_to=record.valid_to,
            scope=record.scope,
            start=start,
            end=end,
            window_of=record.window_of,
            metadata=dict(record.metadata),
        )

    def citation(self) -> Citation | None:
        """The citation, or None for a hit the ledger does not know."""
        if not self.has_provenance() or self.start is None or self.end is None:
            return None
        return Citation(
            document_key=self.document_key,
            document_id=self.document_id,
            version_number=self.version_number,
            version_id=self.version_id,
            effective_from=self.valid_from,
            valid_to=self.valid_to,
            segment_id=self.segment_id,
            start=self.start,
            end=self.end,
            scope=self.scope,
        )

    def with_provenance(self, record: Record) -> "Hit":
        """This hit (its score and channels) with `record`'s provenance."""
        known = Hit.from_record(record, self.score, self.why[0] if self.why else "")
        known.why = list(self.why)
        known.channel_scores = dict(self.channel_scores)
        known.paths = list(self.paths)
        known.duplicates = list(self.duplicates)
        known.metadata = {**known.metadata, **self.metadata}
        return known

    def has_provenance(self) -> bool:
        return bool(self.document_id or self.metadata.get(f"{PREFIX}doc"))

    def record(self) -> Record:
        return Record(
            id=self.id,
            text=self.text,
            scope=self.scope,
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            document_id=self.document_id,
            document_key=self.document_key,
            segment_id=self.segment_id,
            version_id=self.version_id,
            version_number=self.version_number,
            metadata=self.metadata,
            start=self.start or 0,
            end=self.end if self.window_of else None,
            window_of=self.window_of,
        )
