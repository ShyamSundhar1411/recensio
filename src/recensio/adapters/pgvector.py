"""PostgreSQL + pgvector adapters (extra `[pgvector]`, psycopg 3).

- `to_pgvector`: a `recensio.filters` tree as a SQL WHERE fragment with `%s`
  placeholders and its parameter list. Values are always bound parameters,
  never written into the SQL; rc_* fields map to their own columns (a fixed
  list), any other field to `metadata->>%s` with the key bound too.
- `PgVectorIndex`: the VectorIndex port over a table with a `vector` column,
  ranked by cosine distance (`<=>`), with the point-in-time filter in WHERE.
- `PgVectorSink`: mirrors ledger change sets into the table. Added records are
  upserted on `id`; closed records get their `rc_valid_to` set (never
  deleted); purge and evict delete.
- `PgVectorRetriever`: `async search(query, k, where=None)` for `Ledger.wrap`.

`conn` is a `psycopg.AsyncConnection`, a `psycopg_pool.AsyncConnectionPool`,
or a connection string (a connection is opened per call). The table
(default `recensio_records`) is created on the first upsert, with the
`vector` extension, if it does not exist; `create_table(dimensions)` does it
up front. Vectors are sent as pgvector text literals, so no extra Python
package is needed beyond psycopg.
"""

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Sequence

from recensio.adapters._base import MirrorSink, StoreRetriever, is_neutral
from recensio.adapters.base import VectorStoreAdapter
from recensio.filters import And, Filter, Or
from recensio.retrieval.index import IndexHit

TEXT_COLUMNS = (
    "rc_doc",
    "rc_doc_key",
    "rc_segment",
    "rc_scope",
    "rc_version",
    "rc_window_of",
)
INT_COLUMNS = (
    "rc_valid_from",
    "rc_valid_to",
    "rc_version_number",
    "rc_start",
    "rc_end",
)
COLUMNS = TEXT_COLUMNS + INT_COLUMNS
_OPS = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


def _cast(value: Any) -> str:
    if isinstance(value, bool):
        return "::boolean"
    if isinstance(value, (int, float)):
        return "::numeric"
    return ""


def to_pgvector(f: Filter | None) -> tuple[str, list[Any]]:
    """A WHERE fragment with `%s` placeholders (psycopg) and its parameters.

    `ne` and `nin` keep rows where the field is NULL, as `matches` keeps
    records without the field (a record with no basis takes the "*" date).
    """
    params: list[Any] = []

    def column(field: str, sample: Any) -> str:
        if field in COLUMNS:
            return f'"{field}"'
        params.append(field)
        return f"(metadata->>%s::text){_cast(sample)}"

    def walk(node: Filter) -> str:
        if isinstance(node, (And, Or)):
            joiner = " AND " if isinstance(node, And) else " OR "
            return "(" + joiner.join(walk(i) for i in node.items) + ")"
        if node.op in ("in", "nin"):
            values = list(node.value)
            if not values:
                return "FALSE" if node.op == "in" else "TRUE"
            col = column(node.field, values[0])
            if node.op == "in":
                params.append(values)
                return f"{col} = ANY(%s)"
            # the column expression appears twice, so its parameters do too
            if node.field not in COLUMNS:
                params.append(node.field)
            params.append(values)
            return f"({col} IS NULL OR {col} <> ALL(%s))"
        col = column(node.field, node.value)
        if node.op == "ne":
            params.append(node.value)
            return f"{col} IS DISTINCT FROM %s"
        params.append(node.value)
        return f"{col} {_OPS[node.op]} %s"

    if f is None:
        return "TRUE", []
    return walk(f), params


def _vector(v: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in v) + "]"


class PgVectorIndex(VectorStoreAdapter):
    system = "postgresql"
    translate = staticmethod(to_pgvector)

    def collection_name(self) -> str | None:
        return self.table

    def __init__(self, conn: Any, table: str = "recensio_records") -> None:
        self.conn = conn
        self.table = table
        self._ready = False

    # Every statement below is composed with psycopg.sql: identifiers through
    # sql.Identifier, numbers through sql.Literal, values as %s parameters. The
    # bare nosemgrep markers silence Semgrep's SQLAlchemy raw-query rule, which
    # does not apply (no SQLAlchemy here).
    def _ident(self) -> Any:
        from psycopg import sql

        return sql.Identifier(*self.table.split("."))

    @asynccontextmanager
    async def _cursor(self) -> AsyncIterator[Any]:
        import psycopg

        if isinstance(self.conn, str):
            async with await psycopg.AsyncConnection.connect(self.conn) as c:
                async with c.cursor() as cur:
                    yield cur
        elif isinstance(self.conn, psycopg.AsyncConnection):
            async with self.conn.transaction():
                async with self.conn.cursor() as cur:
                    yield cur
        else:  # a pool: AsyncConnectionPool.connection() commits on exit
            async with self.conn.connection() as c:
                async with c.cursor() as cur:
                    yield cur

    async def create_table(self, dimensions: int, extension: bool = True) -> None:
        """Create the `vector` extension (optional) and the table, if missing."""
        from psycopg import sql

        cols = [sql.SQL("{} text").format(sql.Identifier(c)) for c in TEXT_COLUMNS]
        cols += [sql.SQL("{} bigint").format(sql.Identifier(c)) for c in INT_COLUMNS]
        stmt = sql.SQL(
            "CREATE TABLE IF NOT EXISTS {t} (id text PRIMARY KEY, text text NOT NULL,"
            " embedding vector({n}), {cols},"
            " metadata jsonb NOT NULL DEFAULT '{{}}'::jsonb)"
        ).format(
            t=self._ident(),
            n=sql.Literal(int(dimensions)),
            cols=sql.SQL(", ").join(cols),
        )
        async with self._cursor() as cur:
            if extension:
                await cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            await cur.execute(stmt)  # nosemgrep
        self._ready = True

    async def exists(self) -> bool:
        if self._ready:
            return True
        async with self._cursor() as cur:
            await cur.execute("SELECT to_regclass(%s)", [self.table])
            row = await cur.fetchone()
        self._ready = bool(row and row[0])
        return self._ready

    async def _upsert(self, ids, vectors, texts, metadatas) -> None:
        from psycopg import sql
        from psycopg.types.json import Jsonb

        ids = list(ids)
        if not ids:
            return
        if vectors is None:
            raise ValueError("PgVectorIndex needs vectors: pass an embedder")
        vectors = list(vectors)
        if not await self.exists():
            await self.create_table(len(vectors[0]))
        names = ["id", "text", "embedding", *COLUMNS, "metadata"]
        marks = ["%s", "%s", "%s::vector", *(["%s"] * len(COLUMNS)), "%s"]
        stmt = sql.SQL(
            "INSERT INTO {t} ({cols}) VALUES ({marks}) ON CONFLICT (id) DO UPDATE SET {sets}"
        ).format(
            t=self._ident(),
            cols=sql.SQL(", ").join(map(sql.Identifier, names)),
            marks=sql.SQL(", ".join(marks)),
            sets=sql.SQL(", ").join(
                sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(n))
                for n in names[1:]
            ),
        )
        rows = []
        for i, v, t, m in zip(ids, vectors, texts, metadatas):
            rest = {k: val for k, val in m.items() if k not in COLUMNS}
            rows.append([i, t, _vector(v), *(m.get(c) for c in COLUMNS), Jsonb(rest)])
        async with self._cursor() as cur:
            await cur.executemany(stmt, rows)

    async def _update_metadata(self, ids, metadatas) -> None:
        from psycopg import sql
        from psycopg.types.json import Jsonb

        ids = list(ids)
        if not ids or not await self.exists():
            return
        groups: dict[tuple, list[list[Any]]] = {}
        for i, m in zip(ids, metadatas):
            cols = tuple(sorted(k for k in m if k in COLUMNS))
            rest = {k: v for k, v in m.items() if k not in COLUMNS}
            key = (cols, bool(rest))
            args = [m[c] for c in cols] + ([Jsonb(rest)] if rest else []) + [i]
            groups.setdefault(key, []).append(args)
        async with self._cursor() as cur:
            for (cols, has_rest), rows in groups.items():
                sets = [sql.SQL("{} = %s").format(sql.Identifier(c)) for c in cols]
                if has_rest:
                    sets.append(sql.SQL("metadata = metadata || %s"))
                if not sets:
                    continue
                stmt = sql.SQL("UPDATE {t} SET {sets} WHERE id = %s").format(
                    t=self._ident(), sets=sql.SQL(", ").join(sets)
                )
                await cur.executemany(stmt, rows)

    async def _delete(self, ids) -> None:
        from psycopg import sql

        ids = list(ids)
        if ids and await self.exists():
            stmt = sql.SQL("DELETE FROM {t} WHERE id = ANY(%s)").format(t=self._ident())
            async with self._cursor() as cur:
                await cur.execute(stmt, [ids])  # nosemgrep

    async def _delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        from psycopg import sql

        if segment_ids and await self.exists():
            stmt = sql.SQL("DELETE FROM {t} WHERE rc_segment = ANY(%s)").format(
                t=self._ident()
            )
            async with self._cursor() as cur:
                await cur.execute(stmt, [list(segment_ids)])  # nosemgrep

    async def _search(self, vector, k: int, where: Any = None) -> list[IndexHit]:
        """`where`: a `recensio.filters` tree or a `(sql, params)` pair."""
        from psycopg import sql

        if not await self.exists():
            return []
        if where is None or is_neutral(where):
            where = to_pgvector(where)
        clause, params = where
        stmt = sql.SQL(
            "SELECT id, text, metadata, {cols}, 1 - (embedding <=> %s::vector)"
            " FROM {t} WHERE {where} ORDER BY embedding <=> %s::vector LIMIT %s"
        ).format(
            cols=sql.SQL(", ").join(map(sql.Identifier, COLUMNS)),
            t=self._ident(),
            where=sql.SQL(clause),
        )
        v = _vector(vector)
        async with self._cursor() as cur:
            await cur.execute(stmt, [v, *params, v, int(k)])  # nosemgrep
            rows = await cur.fetchall()
        hits = []
        for row in rows:
            rid, text, extra, *values, score = row
            md = dict(extra or {})
            md.update({c: x for c, x in zip(COLUMNS, values) if x is not None})
            hits.append(IndexHit(rid, float(score), text or "", md))
        return hits

    async def _count(self) -> int:
        from psycopg import sql

        if not await self.exists():
            return 0
        async with self._cursor() as cur:
            await cur.execute(  # nosemgrep
                sql.SQL("SELECT count(*) FROM {t}").format(t=self._ident())
            )
            row = await cur.fetchone()
        return int(row[0])


class PgVectorSink(MirrorSink):
    """Apply ledger change sets to a pgvector table. Idempotent."""

    def __init__(
        self, conn: Any, embedder: Any, table: str = "recensio_records"
    ) -> None:
        if embedder is None:
            raise ValueError("PgVectorSink needs an embedder (pgvector stores vectors)")
        super().__init__(PgVectorIndex(conn, table), embedder)


class PgVectorRetriever(StoreRetriever):
    """Vector search over a pgvector table, as `async search(query, k, where)`.

    `where` may be a `recensio.filters` tree or a `(sql, params)` pair from
    `to_pgvector`; use it with `ledger.wrap(retriever, pushdown=True,
    translate=to_pgvector)`.
    """

    translate = staticmethod(to_pgvector)
    where_dialect = "pgvector"
    # wrap(pushdown="auto") pushes the recensio filter tree; search() translates it.
    recensio_translate = "recensio"

    def __init__(
        self, conn: Any, embedder: Any, table: str = "recensio_records"
    ) -> None:
        super().__init__(PgVectorIndex(conn, table), embedder)
