"""Golden sets: queries with what a correct retrieval must and must not return.

One JSON object per line:

    {"id": "q1", "query": "refund window for annual plans",
     "as_of": "2026-03-01", "known_at": null, "scope": null,
     "expected": [{"document": "policy:refunds", "version": 3}],
     "must_not": [{"segment": "9f2c...", "document": "policy:refunds"}],
     "tags": ["lookup", "temporal:on"], "source": "how the probe was made"}

`as_of` is a date, a mapping of basis to date (with "*" as the fallback, as
the point-in-time filter takes it), or null. A `Target` names any of a
record id, a segment id, a document (its key or id), a version number and a
text fragment; a hit matches when every field given agrees. Expected
targets drive recall, precision, MRR and nDCG; `must_not` targets (a
superseded segment, say) count as temporal violations when retrieved.
"""

from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from pydantic import BaseModel, Field, field_validator

from recensio.retrieval.hit import Hit


class Target(BaseModel):
    """What a relevant (or forbidden) hit looks like. Unset fields match anything."""

    record: str | None = None
    segment: str | None = None
    document: str | None = Field(None, description="document key or id")
    version: int | None = Field(None, description="version number of the record")
    text: str | None = Field(None, description="case-insensitive fragment")
    grade: float = Field(1.0, description="graded relevance for nDCG")

    def matches(self, hit: Hit) -> bool:
        if self.record is not None and self.record not in (hit.id, hit.window_of):
            return False
        if self.segment is not None and hit.segment_id != self.segment:
            return False
        if self.document is not None and self.document not in (
            hit.document_key,
            hit.document_id,
        ):
            return False
        if self.version is not None and hit.version_number != self.version:
            return False
        if self.text is not None and self.text.lower() not in hit.text.lower():
            return False
        return True

    def label(self) -> str:
        parts = [
            f"{name}={value}"
            for name, value in (
                ("record", self.record),
                ("document", self.document),
                ("segment", self.segment[:12] if self.segment else None),
                ("v", self.version),
                ("text", self.text),
            )
            if value is not None
        ]
        return " ".join(parts) or "*"


class GoldenQuery(BaseModel):
    id: str
    query: str
    as_of: date | dict[str, date] | None = None
    known_at: datetime | None = None
    scope: str | None = None
    expected: list[Target] = Field(default_factory=list)
    must_not: list[Target] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    k: int | None = Field(None, description="overrides the run's k for this query")
    source: str = Field("", description="where the probe came from")
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("expected", "must_not", mode="before")
    @classmethod
    def _targets(cls, value: Any) -> Any:
        # Shorthand: a bare string is a document key.
        if isinstance(value, list):
            return [{"document": v} if isinstance(v, str) else v for v in value]
        return value

    @property
    def scored(self) -> bool:
        """Has expected targets, so quality metrics apply."""
        return bool(self.expected)


def load_golden(path: str | Path) -> list[GoldenQuery]:
    out = []
    with open(path) as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                out.append(GoldenQuery.model_validate_json(line))
            except ValueError as exc:
                raise ValueError(f"{path}:{n}: {exc}") from exc
    return out


def save_golden(queries: Iterable[GoldenQuery], path: str | Path) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w") as fh:
        for q in queries:
            fh.write(q.model_dump_json(exclude_defaults=True) + "\n")
            n += 1
    return n


def count_tags(
    queries: Iterable[GoldenQuery], prefix: str | None = None
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for q in queries:
        for t in q.tags:
            if prefix is None or t.startswith(prefix):
                counts[t] = counts.get(t, 0) + 1
    return dict(sorted(counts.items()))


def golden_from_dicts(rows: Iterable[Mapping[str, Any]]) -> list[GoldenQuery]:
    return [GoldenQuery.model_validate(dict(r)) for r in rows]
