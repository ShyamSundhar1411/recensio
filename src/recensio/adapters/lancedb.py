"""LanceDB adapters (extra `[lancedb]`).

- `to_lancedb`: a `recensio.filters` tree as a LanceDB SQL `where` string.
- `LanceDBIndex`: the VectorIndex port over a LanceDB table, with the
  point-in-time filter pushed down as a prefilter.
- `LanceDBSink`: mirrors ledger change sets into the table. Added records are
  upserted (`merge_insert` on `id`); closed records get their `rc_valid_to`
  set (never deleted); purge and evict delete.
- `LanceDBRetriever`: `async search(query, k, where=None)` for `Ledger.wrap`.

LanceDB tables have a fixed schema. The table is created on the first upsert
with the columns `id`, `text`, `vector` (size from the first vector), one
column per rc_* field, the `columns` you declare (fields you want to filter
on, such as a per-record `basis`), and `rc_meta`: the remaining record
metadata as JSON. Filters can only name columns.

LanceDB's `where` takes SQL text, so `to_lancedb` writes values as SQL
literals: strings are quoted with embedded quotes doubled, numbers and
booleans are checked for type, and column names are backtick-quoted.
"""

import json
import math
import re
from typing import Any, Mapping, Sequence

from recensio.adapters._base import MirrorSink, StoreRetriever, call, is_neutral
from recensio.adapters.base import VectorStoreAdapter
from recensio.filters import And, Filter, Or
from recensio.retrieval.index import IndexHit

RC_STRING = (
    "rc_doc",
    "rc_doc_key",
    "rc_segment",
    "rc_scope",
    "rc_version",
    "rc_window_of",
)
RC_INT = ("rc_valid_from", "rc_valid_to", "rc_version_number", "rc_start", "rc_end")
TYPES = ("string", "int64", "float64", "bool")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_OPS = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


def _ident(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"not a usable LanceDB column name: {name!r}")
    return f"`{name}`"


def _literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("filter values must be finite numbers")
        return repr(float(value))
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    raise TypeError(f"cannot filter LanceDB on a {type(value).__name__} value")


def to_lancedb(f: Filter | None) -> str | None:
    """A LanceDB `where` string, or None for no filter.

    `ne` and `nin` keep rows where the column is NULL, as `matches` keeps
    records without the field (a record with no basis takes the "*" date).
    """
    if f is None:
        return None

    def walk(node: Filter) -> str:
        if isinstance(node, (And, Or)):
            joiner = " AND " if isinstance(node, And) else " OR "
            return "(" + joiner.join(walk(i) for i in node.items) + ")"
        col = _ident(node.field)
        if node.op in ("in", "nin"):
            values = list(node.value)
            if not values:
                return "FALSE" if node.op == "in" else "TRUE"
            marks = ", ".join(_literal(v) for v in values)
            if node.op == "in":
                return f"{col} IN ({marks})"
            return f"({col} IS NULL OR {col} NOT IN ({marks}))"
        if node.op == "ne":
            return f"({col} IS NULL OR {col} <> {_literal(node.value)})"
        return f"{col} {_OPS[node.op]} {_literal(node.value)}"

    return walk(f)


def _ids_in(ids: Sequence[str]) -> str:
    return "`id` IN (" + ", ".join(_literal(str(i)) for i in ids) + ")"


class LanceDBIndex(VectorStoreAdapter):
    system = "lancedb"
    translate = staticmethod(to_lancedb)

    def collection_name(self) -> str | None:
        return self.name

    def __init__(
        self,
        db_or_table: Any,
        name: str = "recensio",
        *,
        columns: Mapping[str, str] | None = None,
    ) -> None:
        """`db_or_table`: a LanceDB connection (the table `name` is opened or
        created in it) or a table. `columns`: extra metadata fields to keep
        as their own (filterable) columns, as name -> "string", "int64",
        "float64" or "bool"."""
        if hasattr(db_or_table, "open_table"):
            self.db, self._table = db_or_table, None
        else:
            self.db, self._table = None, db_or_table
        self.name = name
        self.columns = dict(columns or {})
        for col, kind in self.columns.items():
            _ident(col)
            if kind not in TYPES:
                raise ValueError(f"column {col!r}: type must be one of {TYPES}")

    async def table(self) -> Any:
        """The table, opened afresh from the connection each time, so a sink
        and a retriever holding separate handles see each other's writes (a
        LanceDB table handle does not check for newer versions by default).
        A table passed in is used as given."""
        if self.db is None:
            return self._table
        try:
            return await call(self.db.open_table, self.name)
        except (ValueError, FileNotFoundError):  # not created yet
            return None

    def _schema(self, dims: int) -> Any:
        import pyarrow as pa

        kinds = {
            "string": pa.string(),
            "int64": pa.int64(),
            "float64": pa.float64(),
            "bool": pa.bool_(),
        }
        fields = [
            pa.field("id", pa.string(), nullable=False),
            pa.field("text", pa.string()),
            pa.field("vector", pa.list_(pa.float32(), dims)),
            *(pa.field(c, pa.string()) for c in RC_STRING),
            *(pa.field(c, pa.int64()) for c in RC_INT),
            *(pa.field(c, kinds[k]) for c, k in self.columns.items()),
            pa.field("rc_meta", pa.string()),
        ]
        return pa.schema(fields)

    def _known(self) -> set[str]:
        return {*RC_STRING, *RC_INT, *self.columns}

    async def _upsert(self, ids, vectors, texts, metadatas) -> None:
        import pyarrow as pa

        ids = list(ids)
        if not ids:
            return
        if vectors is None:
            raise ValueError("LanceDBIndex needs vectors: pass an embedder")
        vectors = [[float(x) for x in v] for v in vectors]
        schema = self._schema(len(vectors[0]))
        known = self._known()
        rows = []
        for i, v, t, m in zip(ids, vectors, texts, metadatas):
            row: dict[str, Any] = {"id": i, "text": t, "vector": v}
            for col in known:
                row[col] = m.get(col)
            rest = {k: val for k, val in m.items() if k not in known}
            row["rc_meta"] = json.dumps(rest, sort_keys=True, default=str)
            rows.append(row)
        data = pa.Table.from_pylist(rows, schema=schema)
        table = await self.table()
        if table is None:
            if self.db is None:
                raise ValueError("LanceDBIndex has no table and no connection")
            await call(self.db.create_table, self.name, data)
            return
        builder = (
            table.merge_insert("id")
            .when_matched_update_all()
            .when_not_matched_insert_all()
        )
        await call(builder.execute, data)

    async def _update_metadata(self, ids, metadatas) -> None:
        ids = list(ids)
        table = await self.table()
        if not ids or table is None:
            return
        known = self._known()
        groups: dict[str, tuple[dict, list[str]]] = {}
        extra: list[tuple[str, dict]] = []
        for i, m in zip(ids, metadatas):
            cols = {k: v for k, v in m.items() if k in known}
            rest = {k: v for k, v in m.items() if k not in known}
            if cols:
                key = json.dumps(cols, sort_keys=True, default=str)
                groups.setdefault(key, (cols, []))[1].append(i)
            if rest:
                extra.append((i, rest))
        for cols, group in groups.values():
            await call(table.update, where=_ids_in(group), values=cols)
        if extra:
            current = await call(
                lambda: table.search()
                .where(_ids_in([i for i, _ in extra]))
                .select(["id", "rc_meta"])
                .limit(None)
                .to_list()
            )
            old = {r["id"]: json.loads(r["rc_meta"] or "{}") for r in current}
            for i, rest in extra:
                if i in old:
                    merged = json.dumps({**old[i], **rest}, sort_keys=True, default=str)
                    await call(
                        table.update, where=_ids_in([i]), values={"rc_meta": merged}
                    )

    async def _delete(self, ids) -> None:
        ids = list(ids)
        table = await self.table()
        if ids and table is not None:
            await call(table.delete, _ids_in(ids))

    async def _delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        table = await self.table()
        if segment_ids and table is not None:
            marks = ", ".join(_literal(str(s)) for s in segment_ids)
            await call(table.delete, f"`rc_segment` IN ({marks})")

    def _hit(self, row: Mapping[str, Any]) -> IndexHit:
        md: dict[str, Any] = json.loads(row.get("rc_meta") or "{}")
        for col in self._known():
            value = row.get(col)
            if value is not None:
                md[col] = value
        score = 1.0 - float(row.get("_distance", 1.0))
        return IndexHit(row["id"], score, row.get("text") or "", md)

    async def _search(self, vector, k: int, where: Any = None) -> list[IndexHit]:
        table = await self.table()
        if table is None:
            return []
        if is_neutral(where):
            where = to_lancedb(where)

        def run() -> list[dict]:
            q = table.search([float(x) for x in vector]).distance_type("cosine")
            if where:
                q = q.where(where, prefilter=True)
            return q.limit(k).to_list()

        return [self._hit(r) for r in await call(run)]

    async def _count(self) -> int:
        table = await self.table()
        return 0 if table is None else await call(table.count_rows)


class LanceDBSink(MirrorSink):
    """Apply ledger change sets to a LanceDB table. Idempotent."""

    def __init__(
        self,
        db_or_table: Any,
        embedder: Any,
        name: str = "recensio",
        *,
        columns: Mapping[str, str] | None = None,
    ) -> None:
        if embedder is None:
            raise ValueError("LanceDBSink needs an embedder (LanceDB stores vectors)")
        super().__init__(LanceDBIndex(db_or_table, name, columns=columns), embedder)


class LanceDBRetriever(StoreRetriever):
    """Vector search over a LanceDB table, as `async search(query, k, where)`.

    `where` may be a `recensio.filters` tree or a LanceDB `where` string; use it
    with `ledger.wrap(retriever, pushdown=True, translate=to_lancedb)`.
    """

    translate = staticmethod(to_lancedb)
    where_dialect = "lancedb"
    # wrap(pushdown="auto") pushes the recensio filter tree; search() translates it.
    recensio_translate = "recensio"

    def __init__(
        self,
        db_or_table: Any,
        embedder: Any,
        name: str = "recensio",
        *,
        columns: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(LanceDBIndex(db_or_table, name, columns=columns), embedder)
