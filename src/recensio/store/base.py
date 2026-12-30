"""The storage port. Adapters: MemoryStore, SqlAlchemyStore."""

from datetime import datetime
from typing import Iterable, Protocol, runtime_checkable

from recensio.model import Document, Op, Pin, Placed, SegmentRecord, Tombstone, Version

Usage = dict[str, tuple[datetime, int]]  # segment id -> (last retrieved, cites)


class WriteConflict(Exception):
    """A concurrent writer took the version number or document key first.

    Raised by `add_version`; nothing was written. The ledger re-reads the
    document and retries, or raises HeadConflict or DocumentExists.
    """


@runtime_checkable
class LedgerStore(Protocol):
    # documents
    async def add_document(self, doc: Document) -> None:
        ...

    async def update_document(self, doc: Document) -> None:
        ...

    async def get_document(self, document_id: str) -> Document | None:
        ...

    async def find_document(self, key: str, scope: str | None) -> Document | None:
        ...

    async def list_documents(self) -> list[Document]:
        ...

    # versions and their ops (atomic with any new segment texts)
    async def add_version(
        self,
        version: Version,
        ops: list[Op],
        segments: list[SegmentRecord],
        document: Document | None = None,
    ) -> None:
        """Add a version, its ops and new segments (and `document`, a new
        document it is the first version of) all at once, or nothing."""
        ...

    async def update_version(self, version: Version) -> None:
        ...

    async def get_version(self, version_id: str) -> Version | None:
        ...

    async def list_versions(self, document_id: str) -> list[Version]:
        ...

    async def list_all_versions(self) -> list[Version]:
        ...

    async def get_ops(self, version_ids: Iterable[str]) -> dict[str, list[Op]]:
        ...

    async def replace_ops(self, version_id: str, ops: list[Op]) -> None:
        ...

    async def delete_versions(self, version_ids: Iterable[str]) -> None:
        ...

    # content-addressed segments
    async def add_segments(self, segments: Iterable[SegmentRecord]) -> None:
        ...

    async def get_segments(self, ids: Iterable[str]) -> dict[str, SegmentRecord]:
        ...

    async def all_segment_ids(self) -> set[str]:
        ...

    async def referenced_segment_ids(self) -> set[str]:
        ...

    async def delete_segments(self, ids: Iterable[str]) -> None:
        ...

    # snapshots (materialised states)
    async def put_snapshot(
        self, version_id: str, document_id: str, state: list[Placed]
    ) -> None:
        ...

    async def get_snapshots(
        self, version_ids: Iterable[str]
    ) -> dict[str, list[Placed]]:
        ...

    async def snapshot_ids(self, document_id: str) -> set[str]:
        ...

    async def snapshot_sizes(self) -> dict[str, tuple[str, int]]:
        ...

    async def delete_snapshots(self, version_ids: Iterable[str]) -> None:
        ...

    # pins and tombstones
    async def add_pin(self, pin: Pin) -> None:
        ...

    async def list_pins(self, document_id: str | None = None) -> list[Pin]:
        ...

    async def add_tombstone(self, tombstone: Tombstone) -> None:
        ...

    async def list_tombstones(self, document_id: str | None = None) -> list[Tombstone]:
        ...

    async def delete_tombstone(self, tombstone_id: str) -> None:
        ...

    # usage counters, written in batches
    async def record_usage(self, usage: Usage) -> None:
        ...

    async def get_usage(self) -> Usage:
        ...
