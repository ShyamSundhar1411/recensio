"""A SQLAlchemy store (extra `[sqlalchemy]`): SQLite, Postgres, anything async.

Tables carry a configurable prefix (default `rc_`) and live in their own
MetaData, so they sit beside any host schema. Records are stored as JSON
next to the columns that are queried. Call `await store.create_all()` once.
"""

import json
from datetime import datetime
from typing import Iterable

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from recensio.model import Document, Op, Pin, Placed, SegmentRecord, Tombstone, Version
from recensio.store.base import Usage, WriteConflict


class SqlAlchemyStore:
    def __init__(self, engine: AsyncEngine | str, prefix: str = "rc_") -> None:
        self.engine = create_async_engine(engine) if isinstance(engine, str) else engine
        self.metadata = MetaData()
        m, p = self.metadata, prefix
        self.documents = Table(
            f"{p}documents",
            m,
            Column("id", String(64), primary_key=True),
            Column("key", String(255), index=True),
            Column("scope", String(128), index=True, nullable=True),
            Column("payload", JSON),
        )
        # one document per key and scope (a NULL scope counts as one value)
        Index(
            f"{p}documents_key_scope",
            self.documents.c.key,
            func.coalesce(self.documents.c.scope, ""),
            unique=True,
        )
        self.versions = Table(
            f"{p}versions",
            m,
            Column("id", String(64), primary_key=True),
            Column("document_id", String(64), index=True),
            Column("number", Integer),
            Column("payload", JSON),
            UniqueConstraint("document_id", "number", name=f"{p}versions_number"),
        )
        self.ops = Table(
            f"{p}ops",
            m,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("version_id", String(64), index=True),
            Column("seq", Integer),
            Column("kind", String(8)),
            Column("segment_id", String(64), index=True),
            Column("order_key", String(128)),
        )
        self.segments = Table(
            f"{p}segments",
            m,
            Column("id", String(64), primary_key=True),
            Column("text", Text),
            Column("key", String(255), nullable=True),
        )
        self.snapshots = Table(
            f"{p}snapshots",
            m,
            Column("version_id", String(64), primary_key=True),
            Column("document_id", String(64), index=True),
            Column("state", Text),
        )
        self.pins = Table(
            f"{p}pins",
            m,
            Column("id", String(64), primary_key=True),
            Column("version_id", String(64), index=True),
            Column("document_id", String(64), index=True),
            Column("payload", JSON),
        )
        self.tombstones = Table(
            f"{p}tombstones",
            m,
            Column("id", String(64), primary_key=True),
            Column("document_id", String(64), index=True),
            Column("payload", JSON),
        )
        self.usage = Table(
            f"{p}usage",
            m,
            Column("segment_id", String(64), primary_key=True),
            Column("last_retrieved", DateTime(timezone=True)),
            Column("cites", Integer),
        )

    async def create_all(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(self.metadata.create_all)

    # -- documents -------------------------------------------------------------

    async def add_document(self, doc: Document) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(self.documents).values(
                    id=doc.id,
                    key=doc.key,
                    scope=doc.scope,
                    payload=doc.model_dump(mode="json"),
                )
            )

    async def update_document(self, doc: Document) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(self.documents)
                .where(self.documents.c.id == doc.id)
                .values(
                    key=doc.key, scope=doc.scope, payload=doc.model_dump(mode="json")
                )
            )

    async def get_document(self, document_id: str) -> Document | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(self.documents.c.payload).where(
                        self.documents.c.id == document_id
                    )
                )
            ).first()
        return Document.model_validate(row[0]) if row else None

    async def find_document(self, key: str, scope: str | None) -> Document | None:
        cond = (
            self.documents.c.scope.is_(None)
            if scope is None
            else self.documents.c.scope == scope
        )
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(self.documents.c.payload).where(
                        self.documents.c.key == key, cond
                    )
                )
            ).first()
        return Document.model_validate(row[0]) if row else None

    async def list_documents(self) -> list[Document]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(self.documents.c.payload))).all()
        return [Document.model_validate(r[0]) for r in rows]

    # -- versions --------------------------------------------------------------

    async def add_version(
        self,
        version: Version,
        ops: list[Op],
        segments: list[SegmentRecord],
        document: Document | None = None,
    ) -> None:
        async with self.engine.begin() as conn:
            try:
                if document is not None:
                    await conn.execute(
                        insert(self.documents).values(
                            id=document.id,
                            key=document.key,
                            scope=document.scope,
                            payload=document.model_dump(mode="json"),
                        )
                    )
                await conn.execute(
                    insert(self.versions).values(
                        id=version.id,
                        document_id=version.document_id,
                        number=version.number,
                        payload=version.model_dump(mode="json"),
                    )
                )
            except IntegrityError as e:
                raise WriteConflict(str(e.orig)) from e
            await self._add_segments(conn, segments)
            await self._insert_ops(conn, version.id, ops)

    async def _insert_ops(self, conn, version_id: str, ops: list[Op]) -> None:
        if ops:
            await conn.execute(
                insert(self.ops),
                [
                    {
                        "version_id": version_id,
                        "seq": i,
                        "kind": op.kind,
                        "segment_id": op.segment_id,
                        "order_key": op.order_key,
                    }
                    for i, op in enumerate(ops)
                ],
            )

    async def update_version(self, version: Version) -> None:
        async with self.engine.begin() as conn:
            result = await conn.execute(
                update(self.versions)
                .where(self.versions.c.id == version.id)
                .values(number=version.number, payload=version.model_dump(mode="json"))
            )
            if result.rowcount == 0:
                await conn.execute(
                    insert(self.versions).values(
                        id=version.id,
                        document_id=version.document_id,
                        number=version.number,
                        payload=version.model_dump(mode="json"),
                    )
                )

    async def get_version(self, version_id: str) -> Version | None:
        async with self.engine.connect() as conn:
            row = (
                await conn.execute(
                    select(self.versions.c.payload).where(
                        self.versions.c.id == version_id
                    )
                )
            ).first()
        return Version.model_validate(row[0]) if row else None

    async def list_versions(self, document_id: str) -> list[Version]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(self.versions.c.payload)
                    .where(self.versions.c.document_id == document_id)
                    .order_by(self.versions.c.number)
                )
            ).all()
        return [Version.model_validate(r[0]) for r in rows]

    async def list_all_versions(self) -> list[Version]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(self.versions.c.payload))).all()
        return [Version.model_validate(r[0]) for r in rows]

    async def get_ops(self, version_ids: Iterable[str]) -> dict[str, list[Op]]:
        ids = list(version_ids)
        out: dict[str, list[Op]] = {v: [] for v in ids}
        async with self.engine.connect() as conn:
            for chunk in _chunks(ids):
                rows = (
                    await conn.execute(
                        select(
                            self.ops.c.version_id,
                            self.ops.c.kind,
                            self.ops.c.segment_id,
                            self.ops.c.order_key,
                        )
                        .where(self.ops.c.version_id.in_(chunk))
                        .order_by(self.ops.c.version_id, self.ops.c.seq)
                    )
                ).all()
                for vid, kind, sid, key in rows:
                    out[vid].append(Op(kind=kind, segment_id=sid, order_key=key or ""))
        return out

    async def replace_ops(self, version_id: str, ops: list[Op]) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(self.ops).where(self.ops.c.version_id == version_id)
            )
            await self._insert_ops(conn, version_id, ops)

    async def delete_versions(self, version_ids: Iterable[str]) -> None:
        ids = list(version_ids)
        async with self.engine.begin() as conn:
            for chunk in _chunks(ids):
                await conn.execute(
                    delete(self.ops).where(self.ops.c.version_id.in_(chunk))
                )
                await conn.execute(
                    delete(self.versions).where(self.versions.c.id.in_(chunk))
                )
                await conn.execute(
                    delete(self.snapshots).where(self.snapshots.c.version_id.in_(chunk))
                )

    # -- segments --------------------------------------------------------------

    async def _add_segments(self, conn, segments: Iterable[SegmentRecord]) -> None:
        segments = {s.id: s for s in segments}
        if not segments:
            return
        existing: set[str] = set()
        for chunk in _chunks(list(segments)):
            existing.update(
                r[0]
                for r in (
                    await conn.execute(
                        select(self.segments.c.id).where(self.segments.c.id.in_(chunk))
                    )
                ).all()
            )
        new = [
            {"id": s.id, "text": s.text, "key": s.key}
            for i, s in sorted(segments.items())
            if i not in existing
        ]
        if not new:
            return
        # a concurrent writer may add the same content-addressed segment
        # between the check above and this insert: skip it, it is identical
        dialect = {"sqlite": sqlite, "postgresql": postgresql}.get(conn.dialect.name)
        if dialect is None:
            await conn.execute(insert(self.segments), new)
        else:
            await conn.execute(
                dialect.insert(self.segments).on_conflict_do_nothing(), new
            )

    async def add_segments(self, segments: Iterable[SegmentRecord]) -> None:
        async with self.engine.begin() as conn:
            await self._add_segments(conn, segments)

    async def get_segments(self, ids: Iterable[str]) -> dict[str, SegmentRecord]:
        ids = list(ids)
        out: dict[str, SegmentRecord] = {}
        async with self.engine.connect() as conn:
            for chunk in _chunks(ids):
                rows = (
                    await conn.execute(
                        select(self.segments).where(self.segments.c.id.in_(chunk))
                    )
                ).all()
                for i, text, key in rows:
                    out[i] = SegmentRecord(id=i, text=text, key=key)
        return out

    async def all_segment_ids(self) -> set[str]:
        async with self.engine.connect() as conn:
            return {
                r[0] for r in (await conn.execute(select(self.segments.c.id))).all()
            }

    async def referenced_segment_ids(self) -> set[str]:
        async with self.engine.connect() as conn:
            used = {
                r[0]
                for r in (
                    await conn.execute(select(self.ops.c.segment_id).distinct())
                ).all()
            }
            for (state,) in (await conn.execute(select(self.snapshots.c.state))).all():
                used.update(p[0] for p in json.loads(state))
        return used

    async def delete_segments(self, ids: Iterable[str]) -> None:
        async with self.engine.begin() as conn:
            for chunk in _chunks(list(ids)):
                await conn.execute(
                    delete(self.segments).where(self.segments.c.id.in_(chunk))
                )

    # -- snapshots -------------------------------------------------------------

    async def put_snapshot(
        self, version_id: str, document_id: str, state: list[Placed]
    ) -> None:
        payload = json.dumps([[p.segment_id, p.order_key, p.since] for p in state])
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(self.snapshots).where(self.snapshots.c.version_id == version_id)
            )
            await conn.execute(
                insert(self.snapshots).values(
                    version_id=version_id, document_id=document_id, state=payload
                )
            )

    async def get_snapshots(
        self, version_ids: Iterable[str]
    ) -> dict[str, list[Placed]]:
        out: dict[str, list[Placed]] = {}
        async with self.engine.connect() as conn:
            for chunk in _chunks(list(version_ids)):
                rows = (
                    await conn.execute(
                        select(
                            self.snapshots.c.version_id, self.snapshots.c.state
                        ).where(self.snapshots.c.version_id.in_(chunk))
                    )
                ).all()
                for vid, state in rows:
                    out[vid] = [Placed(*p) for p in json.loads(state)]
        return out

    async def snapshot_ids(self, document_id: str) -> set[str]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(self.snapshots.c.version_id).where(
                        self.snapshots.c.document_id == document_id
                    )
                )
            ).all()
        return {r[0] for r in rows}

    async def snapshot_sizes(self) -> dict[str, tuple[str, int]]:
        async with self.engine.connect() as conn:
            rows = (
                await conn.execute(
                    select(
                        self.snapshots.c.version_id,
                        self.snapshots.c.document_id,
                        func.length(self.snapshots.c.state),
                    )
                )
            ).all()
        return {v: (d, int(n or 0)) for v, d, n in rows}

    async def delete_snapshots(self, version_ids: Iterable[str]) -> None:
        async with self.engine.begin() as conn:
            for chunk in _chunks(list(version_ids)):
                await conn.execute(
                    delete(self.snapshots).where(self.snapshots.c.version_id.in_(chunk))
                )

    # -- pins and tombstones ------------------------------------------------------

    async def add_pin(self, pin: Pin) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(self.pins).values(
                    id=pin.id,
                    version_id=pin.version_id,
                    document_id=pin.document_id,
                    payload=pin.model_dump(mode="json"),
                )
            )

    async def list_pins(self, document_id: str | None = None) -> list[Pin]:
        q = select(self.pins.c.payload)
        if document_id is not None:
            q = q.where(self.pins.c.document_id == document_id)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(q)).all()
        return [Pin.model_validate(r[0]) for r in rows]

    async def add_tombstone(self, tombstone: Tombstone) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(self.tombstones).values(
                    id=tombstone.id,
                    document_id=tombstone.document_id,
                    payload=tombstone.model_dump(mode="json"),
                )
            )

    async def list_tombstones(self, document_id: str | None = None) -> list[Tombstone]:
        q = select(self.tombstones.c.payload)
        if document_id is not None:
            q = q.where(self.tombstones.c.document_id == document_id)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(q)).all()
        return [Tombstone.model_validate(r[0]) for r in rows]

    async def delete_tombstone(self, tombstone_id: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(self.tombstones).where(self.tombstones.c.id == tombstone_id)
            )

    # -- usage -----------------------------------------------------------------

    async def record_usage(self, usage: Usage) -> None:
        if not usage:
            return
        async with self.engine.begin() as conn:
            current = {}
            for chunk in _chunks(list(usage)):
                for sid, last, cites in (
                    await conn.execute(
                        select(self.usage).where(self.usage.c.segment_id.in_(chunk))
                    )
                ).all():
                    current[sid] = (last, cites)
            for sid, (at, cites) in usage.items():
                if sid in current:
                    last, old = current[sid]
                    last = _aware(last)
                    await conn.execute(
                        update(self.usage)
                        .where(self.usage.c.segment_id == sid)
                        .values(
                            last_retrieved=max(last, at) if last else at,
                            cites=(old or 0) + cites,
                        )
                    )
                else:
                    await conn.execute(
                        insert(self.usage).values(
                            segment_id=sid, last_retrieved=at, cites=cites
                        )
                    )

    async def get_usage(self) -> Usage:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(self.usage))).all()
        return {sid: (_aware(last), cites or 0) for sid, last, cites in rows}


def _aware(value: datetime | None) -> datetime | None:
    from datetime import timezone

    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _chunks(items: list, size: int = 500):
    for i in range(0, len(items), size):
        yield items[i : i + size]
