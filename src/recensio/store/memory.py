"""An in-memory store, for tests, notebooks and proofs of concept."""

import json
from typing import Iterable

from recensio.model import Document, Op, Pin, Placed, SegmentRecord, Tombstone, Version
from recensio.store.base import Usage


class MemoryStore:
    def __init__(self) -> None:
        self.documents: dict[str, Document] = {}
        self.versions: dict[str, Version] = {}
        self.by_document: dict[str, list[str]] = {}
        self.ops: dict[str, list[Op]] = {}
        self.segments: dict[str, SegmentRecord] = {}
        self.snapshots: dict[str, tuple[str, list[Placed]]] = {}
        self.pins: list[Pin] = []
        self.tombstones: dict[str, Tombstone] = {}
        self.usage: Usage = {}

    async def add_document(self, doc: Document) -> None:
        self.documents[doc.id] = doc
        self.by_document.setdefault(doc.id, [])

    async def update_document(self, doc: Document) -> None:
        self.documents[doc.id] = doc

    async def get_document(self, document_id: str) -> Document | None:
        return self.documents.get(document_id)

    async def find_document(self, key: str, scope: str | None) -> Document | None:
        return next(
            (d for d in self.documents.values() if d.key == key and d.scope == scope),
            None,
        )

    async def list_documents(self) -> list[Document]:
        return list(self.documents.values())

    async def add_version(
        self,
        version: Version,
        ops: list[Op],
        segments: list[SegmentRecord],
        document: Document | None = None,
    ) -> None:
        if document is not None:
            await self.add_document(document)
        await self.add_segments(segments)
        self.versions[version.id] = version
        self.by_document.setdefault(version.document_id, []).append(version.id)
        self.ops[version.id] = list(ops)

    async def update_version(self, version: Version) -> None:
        self.versions[version.id] = version

    async def get_version(self, version_id: str) -> Version | None:
        return self.versions.get(version_id)

    async def list_versions(self, document_id: str) -> list[Version]:
        return [self.versions[v] for v in self.by_document.get(document_id, ())]

    async def list_all_versions(self) -> list[Version]:
        return list(self.versions.values())

    async def get_ops(self, version_ids: Iterable[str]) -> dict[str, list[Op]]:
        return {v: self.ops.get(v, []) for v in version_ids}

    async def replace_ops(self, version_id: str, ops: list[Op]) -> None:
        self.ops[version_id] = list(ops)

    async def delete_versions(self, version_ids: Iterable[str]) -> None:
        for vid in list(version_ids):
            v = self.versions.pop(vid, None)
            self.ops.pop(vid, None)
            self.snapshots.pop(vid, None)
            if v is not None:
                self.by_document[v.document_id].remove(vid)

    async def add_segments(self, segments: Iterable[SegmentRecord]) -> None:
        for s in segments:
            self.segments.setdefault(s.id, s)

    async def get_segments(self, ids: Iterable[str]) -> dict[str, SegmentRecord]:
        return {i: self.segments[i] for i in ids if i in self.segments}

    async def all_segment_ids(self) -> set[str]:
        return set(self.segments)

    async def referenced_segment_ids(self) -> set[str]:
        used = {op.segment_id for ops in self.ops.values() for op in ops}
        for _, state in self.snapshots.values():
            used.update(p.segment_id for p in state)
        return used

    async def delete_segments(self, ids: Iterable[str]) -> None:
        for i in ids:
            self.segments.pop(i, None)

    async def put_snapshot(
        self, version_id: str, document_id: str, state: list[Placed]
    ) -> None:
        self.snapshots[version_id] = (document_id, list(state))

    async def get_snapshots(
        self, version_ids: Iterable[str]
    ) -> dict[str, list[Placed]]:
        return {v: self.snapshots[v][1] for v in version_ids if v in self.snapshots}

    async def snapshot_ids(self, document_id: str) -> set[str]:
        return {v for v, (d, _) in self.snapshots.items() if d == document_id}

    async def snapshot_sizes(self) -> dict[str, tuple[str, int]]:
        return {
            v: (d, len(json.dumps([[p.segment_id, p.order_key, p.since] for p in s])))
            for v, (d, s) in self.snapshots.items()
        }

    async def delete_snapshots(self, version_ids: Iterable[str]) -> None:
        for v in version_ids:
            self.snapshots.pop(v, None)

    async def add_pin(self, pin: Pin) -> None:
        self.pins.append(pin)

    async def list_pins(self, document_id: str | None = None) -> list[Pin]:
        return [
            p for p in self.pins if document_id is None or p.document_id == document_id
        ]

    async def add_tombstone(self, tombstone: Tombstone) -> None:
        self.tombstones[tombstone.id] = tombstone

    async def list_tombstones(self, document_id: str | None = None) -> list[Tombstone]:
        return [
            t
            for t in self.tombstones.values()
            if document_id is None or t.document_id == document_id
        ]

    async def delete_tombstone(self, tombstone_id: str) -> None:
        self.tombstones.pop(tombstone_id, None)

    async def record_usage(self, usage: Usage) -> None:
        for sid, (at, cites) in usage.items():
            old = self.usage.get(sid)
            self.usage[sid] = (
                max(at, old[0]) if old else at,
                (old[1] if old else 0) + cites,
            )

    async def get_usage(self) -> Usage:
        return dict(self.usage)
