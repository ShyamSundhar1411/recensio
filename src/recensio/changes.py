"""The write side: change sets, and sinks that mirror them into any index.

Every publish or withdrawal emits one ChangeSet per affected scope: the
records (segment validity intervals) that appeared, changed their end date,
or disappeared, plus the graph edges they assert. Compaction emits `purge`
(segments garbage-collected) and stale retirement emits `evict` (records
leaving the hot index; they stay resolvable in the store).

Sinks must be idempotent: a change set has a stable id (event, version,
scope), upserts are keyed by record id, and `Ledger.replay(sink)` re-emits
the whole history to backfill or rebuild an index.
"""

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, Callable, Literal, Protocol, runtime_checkable

from recensio import tracing
from recensio.graph import Edge
from recensio.lifecycle import ChangeType
from recensio.logging import log_extra
from recensio.model import SlotChange
from recensio.records import OPEN_END, Record, date_int, scope_tag
from recensio.retrieval.embed import Embedder
from recensio.retrieval.index import VectorIndex

logger = logging.getLogger(__name__)

ChangeKind = Literal["publish", "withdraw", "purge", "evict", "restore"]


@dataclass
class ChangeSet:
    id: str
    kind: ChangeKind
    document_id: str = ""
    document_key: str = ""
    version_id: str = ""
    version_number: int | None = None
    scope: str | None = None
    valid_from: date | None = None
    added: list[Record] = field(default_factory=list)
    # (record id, new valid_to): a record closed (or re-opened) at a date.
    updated: list[tuple[str, date | None]] = field(default_factory=list)
    # Record ids whose interval no longer exists (a backdated change rewrote
    # it, or it was evicted from the hot tier).
    removed: list[str] = field(default_factory=list)
    # Segment ids garbage-collected by compaction: delete every record of them.
    purged_segments: list[str] = field(default_factory=list)
    edges_added: list[Edge] = field(default_factory=list)
    edges_updated: list[tuple[str, date | None]] = field(default_factory=list)
    edges_removed: list[str] = field(default_factory=list)
    # Slots that changed in force from `valid_from` (see recensio.slots).
    slots: list[SlotChange] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.added
            or self.updated
            or self.removed
            or self.purged_segments
            or self.edges_added
            or self.edges_updated
            or self.edges_removed
            or self.slots
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "document_id": self.document_id,
            "document_key": self.document_key,
            "version_id": self.version_id,
            "version_number": self.version_number,
            "scope": scope_tag(self.scope),
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "added": [{"id": r.id, "text": r.text, **r.flat()} for r in self.added],
            "updated": [
                {"id": i, "valid_to": d.isoformat() if d else None}
                for i, d in self.updated
            ],
            "removed": list(self.removed),
            "purged_segments": list(self.purged_segments),
            "edges_added": [e.as_dict() for e in self.edges_added],
            "edges_updated": [
                {"id": i, "valid_to": d.isoformat() if d else None}
                for i, d in self.edges_updated
            ],
            "edges_removed": list(self.edges_removed),
            "slots": [c.model_dump(mode="json") for c in self.slots],
        }


@runtime_checkable
class ChangeSink(Protocol):
    async def apply(self, change: ChangeSet) -> None:
        ...


class CallbackSink:
    """Calls `fn(change)` (sync or async) once per change set id."""

    def __init__(
        self, fn: Callable[[ChangeSet], Any | Awaitable[Any]], dedupe: bool = True
    ) -> None:
        self.fn = fn
        self.dedupe = dedupe
        self.seen: set[str] = set()

    async def apply(self, change: ChangeSet) -> None:
        if self.dedupe and change.id in self.seen:
            return
        self.seen.add(change.id)
        result = self.fn(change)
        if inspect.isawaitable(result):
            await result


class MirrorSink:
    """Apply ledger change sets to a vector index. Idempotent (upserts by id).

    Added records are upserted; `updated` closes (or re-opens) a record's
    `rc_valid_to`. A record in `removed` is deleted only on `purge` and
    `evict`; otherwise (a withdrawal, or a backdated change that rewrote the
    interval) it is closed to nothing, `rc_valid_to` 0, which reads back as
    an empty interval that is never in force. `purged_segments` deletes
    every record of those segments.

    `index`: a `recensio.adapters.base.VectorStoreAdapter`, a
    `BruteForceIndex`, or anything with the same methods. `embedder`: an
    `Embedder`, a function `texts -> vectors`, or None to let the store
    embed (Chroma's embedding function, for instance).
    """

    def __init__(self, index: Any, embedder: Any) -> None:
        from recensio.adapters._base import as_embedder

        self.index = index
        self.embedder = as_embedder(embedder)

    async def apply(self, change: ChangeSet) -> None:
        if change.added:
            texts = [r.text for r in change.added]
            vectors = (
                await tracing.embed(self.embedder, texts) if self.embedder else None
            )
            await self.index.upsert(
                [r.id for r in change.added],
                vectors,
                texts,
                [r.flat() for r in change.added],
            )
        if change.updated:
            await self.index.update_metadata(
                [i for i, _ in change.updated],
                [{"rc_valid_to": date_int(d, OPEN_END)} for _, d in change.updated],
            )
        if change.removed:
            if ChangeType(change.kind).deletes:
                await self.index.delete(change.removed)
            else:
                await self.index.update_metadata(
                    change.removed, [{"rc_valid_to": 0} for _ in change.removed]
                )
        if change.purged_segments:
            delete_where_segment = getattr(self.index, "delete_where_segment", None)
            if delete_where_segment is None:
                logger.warning(
                    "index cannot delete by segment; purged records stay",
                    extra=log_extra(
                        index=type(self.index).__name__,
                        change_id=change.id,
                        segments=len(change.purged_segments),
                    ),
                )
            else:
                await delete_where_segment(change.purged_segments)


class IndexSink(MirrorSink):
    """Keeps a `VectorIndex` (the hot tier) in step with the ledger: a
    `MirrorSink` over it, embedding with `embedder`."""

    def __init__(self, index: VectorIndex, embedder: Embedder) -> None:
        super().__init__(index, embedder)


async def apply_all(sinks: list[ChangeSink], changes: list[ChangeSet]) -> None:
    """Apply each change set to every sink, concurrently.

    The ledger has already committed the change: a sink that fails is logged
    (with the change and version ids) and the first failure is raised once
    every sink has finished with the change set.
    """
    for change in changes:
        if change.is_empty() or not sinks:
            continue
        attrs = {
            "change.kind": change.kind,
            "version.id": change.version_id or None,
            "sinks": len(sinks),
            "added": len(change.added),
            "updated": len(change.updated),
            "removed": len(change.removed),
        }
        with tracing.span("recensio.sinks", "span", attrs) as span:
            out = await asyncio.gather(
                *(s.apply(change) for s in sinks), return_exceptions=True
            )
            tracing.set_attrs(
                span, {"failed": sum(isinstance(e, BaseException) for e in out)}
            )
        failed = [(s, e) for s, e in zip(sinks, out) if isinstance(e, BaseException)]
        for sink, exc in failed:
            logger.error(
                "change sink failed; the version is committed, replay the sink",
                exc_info=exc,
                extra=log_extra(
                    sink=type(sink).__name__,
                    change_id=change.id,
                    change_kind=change.kind,
                    document_id=change.document_id or None,
                    version_id=change.version_id or None,
                    error_type=type(exc).__name__,
                ),
            )
        if failed:
            raise failed[0][1]
        logger.debug(
            "change applied",
            extra=log_extra(
                change_id=change.id,
                change_kind=change.kind,
                sinks=len(sinks),
                added=len(change.added),
                updated=len(change.updated),
                removed=len(change.removed),
            ),
        )
