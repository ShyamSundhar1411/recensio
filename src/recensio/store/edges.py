"""Edges in SQL: an adjacency table with validity intervals (extra `[sqlalchemy]`).

`SqlEdgeSink` is a ChangeSink that mirrors the graph part of every change set
into one table, `{prefix}edges`:

    id | src | relation | dst | record_id | scope | valid_from | valid_to

Dates are ints (YYYYMMDD) as in the record metadata: `valid_to` is 99991231
while open and 0 for an interval a backdated change rewrote. Purges delete
the edges of purged segments. `await sink.graph(as_of=..., scope=...)` loads
the edges valid on a date back into a `KnowledgeGraph`, so traversal runs in
Recensio over what SQL holds; `count()` feeds storage stats.
"""

from datetime import date

from sqlalchemy import Column, Integer, MetaData, String, Table, delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from recensio.changes import ChangeSet
from recensio.graph import Edge, KnowledgeGraph
from recensio.lifecycle import ChangeType
from recensio.records import GLOBAL_TAG, OPEN_END, date_int, int_date


class SqlEdgeSink:
    def __init__(self, engine: AsyncEngine | str, prefix: str = "rc_") -> None:
        self.engine = create_async_engine(engine) if isinstance(engine, str) else engine
        self.metadata = MetaData()
        self.table = Table(
            f"{prefix}edges",
            self.metadata,
            Column("id", String(512), primary_key=True),
            Column("src", String(255), index=True),
            Column("relation", String(32)),
            Column("dst", String(255), index=True),
            Column("record_id", String(255), index=True),
            Column("scope", String(128), index=True),
            Column("valid_from", Integer),
            Column("valid_to", Integer),
        )

    async def create_all(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(self.metadata.create_all)

    async def apply(self, change: ChangeSet) -> None:
        t = self.table
        async with self.engine.begin() as conn:
            if change.edges_added:
                ids = [e.id for e in change.edges_added]
                await conn.execute(delete(t).where(t.c.id.in_(ids)))
                await conn.execute(
                    t.insert(), [e.as_dict() for e in change.edges_added]
                )
            for edge_id, end in change.edges_updated:
                await conn.execute(
                    t.update()
                    .where(t.c.id == edge_id)
                    .values(valid_to=date_int(end, OPEN_END))
                )
            if change.edges_removed:
                stmt = t.update().where(t.c.id.in_(change.edges_removed))
                if ChangeType(change.kind).deletes:
                    await conn.execute(
                        delete(t).where(t.c.id.in_(change.edges_removed))
                    )
                else:
                    await conn.execute(stmt.values(valid_to=0))
            if change.removed and ChangeType(change.kind).deletes:
                await conn.execute(delete(t).where(t.c.record_id.in_(change.removed)))
            for segment in change.purged_segments:
                await conn.execute(
                    delete(t).where(t.c.record_id.like(f"%:{segment}:%"))
                )

    async def count(self) -> int:
        async with self.engine.connect() as conn:
            return int(await conn.scalar(select(func.count()).select_from(self.table)))

    async def edges(
        self, as_of: date | None = None, scope: str | None = None
    ) -> list[Edge]:
        """Edges valid on `as_of` (all open ones when None), global plus `scope`."""
        t = self.table
        day = date_int(as_of) if as_of else OPEN_END - 1
        scopes = [GLOBAL_TAG] + ([scope] if scope else [])
        stmt = select(t).where(
            t.c.scope.in_(scopes), t.c.valid_from <= day, t.c.valid_to > day
        )
        async with self.engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [
            Edge(
                r["src"],
                r["relation"],
                r["dst"],
                r["record_id"],
                None if r["scope"] == GLOBAL_TAG else r["scope"],
                int_date(r["valid_from"]),
                None if r["valid_to"] == OPEN_END else int_date(r["valid_to"]),
            )
            for r in rows
        ]

    async def graph(
        self, as_of: date | None = None, scope: str | None = None
    ) -> KnowledgeGraph:
        return KnowledgeGraph(await self.edges(as_of, scope))
