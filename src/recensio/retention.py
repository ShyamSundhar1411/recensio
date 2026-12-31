"""Storage growth: retention policy, compaction plans, stats and alerts.

Diffs make storage grow with the size of the *changes*, not the number of
versions. For long histories the ledger also:

- takes snapshots every N versions or M ops, so materialising is bounded;
- squashes runs of unpinned versions that share an effective date (only the
  last of a run can ever be resolved with today's knowledge), and removes old
  drafts and withdrawn leaves, leaving a tombstone so "as known at" questions
  inside a squashed range are answered with an explicit `compacted` marker;
- archives everything it removes to a hash-chained JSONL file first, so
  history stays auditable and restorable;
- garbage-collects segments nothing references, telling sinks to purge them;
- retires stale records from the hot vector index (superseded long ago and
  not retrieved or cited recently); they stay resolvable from the store.

Pinned versions (a decision relied on them) are never squashed or removed,
and compaction never changes what resolve(date) returns, for any date.
"""

from datetime import datetime, timedelta
from typing import Callable

from pydantic import BaseModel, Field

OP_BYTES = 64  # estimated bytes per stored op row


class RetentionPolicy(BaseModel):
    squash_after_days: int = Field(
        30, description="Only versions recorded at least this long ago are squashed"
    )
    drafts_after_days: int = Field(30, description="Old drafts are removed")
    withdrawn_after_days: int = Field(90, description="Old withdrawn versions go")
    retire_superseded_after_days: int = Field(
        365, description="Records closed this long ago may leave the hot index"
    )
    retire_idle_days: int = Field(
        90, description="...if not retrieved or cited in this many days"
    )

    def drafts_before(self, now: datetime) -> datetime:
        """Drafts recorded at or before this moment are old enough to remove."""
        return now - timedelta(days=self.drafts_after_days)


class SquashItem(BaseModel):
    document_id: str
    document_key: str
    versions: list[int] = Field(description="Numbers of the versions absorbed")
    version_ids: list[str]
    into: int | None = Field(
        None, description="Number of the version that absorbs them"
    )
    into_id: str | None = None
    reason: str


class PurgeCounts(BaseModel):
    segments: int = 0
    edges: int = 0
    vectors: int = 0


class CompactionPlan(BaseModel):
    squash: list[SquashItem] = Field(default_factory=list)
    archive: list[SquashItem] = Field(
        default_factory=list, description="Everything removed goes to the archive first"
    )
    purge: PurgeCounts = Field(default_factory=PurgeCounts)
    evict: list[str] = Field(
        default_factory=list, description="Record ids leaving the hot index"
    )
    bytes_freed: int = 0
    rows_freed: int = 0
    applied: bool = False
    policy: RetentionPolicy = Field(default_factory=RetentionPolicy)


class StorageAlert(BaseModel):
    document: str | None = None
    kind: str
    detail: str


class StorageThresholds(BaseModel):
    max_versions_per_document: int = 1000
    max_bytes: int = 256 * 1024 * 1024
    max_growth_per_week: int = 16 * 1024 * 1024


class DocumentStats(BaseModel):
    id: str
    key: str
    versions: int
    segments: int
    snapshots: int
    bytes: int
    pinned: int


class LedgerStats(BaseModel):
    documents: int
    versions: int
    segments: int
    snapshots: int
    bytes: int
    pinned: int
    growth_per_week: int = Field(description="Bytes added per week, last four weeks")
    alerts: list[StorageAlert] = Field(default_factory=list)
    by_document: list[DocumentStats] = Field(default_factory=list)


AlertHook = Callable[[StorageAlert], None]
