"""The base classes every vector store adapter is built on.

- `Connection`: the lifecycle of anything Recensio talks to over a client:
  `connect()`, `close()`, `health()`, and `async with`.
- `VectorStoreAdapter`: a vector store index (the `VectorIndex` port, plus
  what mirroring needs). Subclass it and implement six methods:

      _upsert(ids, vectors, texts, metadatas)
      _update_metadata(ids, metadatas)
      _delete(ids)
      _delete_where_segment(segment_ids)
      _search(vector, k, where)        # `where` in the store's own dialect
      _count()

  and set `translate` (a `recensio.filters` tree to that dialect) and
  `system` (the `db.system.name`). The base class gives every adapter the
  same public methods (`upsert`, `update_metadata`, `delete`,
  `delete_where_segment`, `search_native`, `query`, `count`), skips empty
  calls, splits writes into batches of `batch_size`, and wraps each call
  in a `recensio.index.<operation>` span and a debug log record.
- `MirrorSink`: mirrors ledger change sets into any such index (upsert added
  records, close `rc_valid_to` on updates and rewrites, delete only on purge
  and evict), embedding through `as_embedder`.
- `StoreRetriever`: `async search(query, k, where=None)` over any such index,
  for `Ledger.wrap`.

The Qdrant, LanceDB, pgvector and Chroma adapters are all built this way;
see docs/integrations.md, "Writing your own adapter".
"""

import logging
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Mapping, Sequence, TypeVar

from recensio import tracing
from recensio.changes import ChangeSet
from recensio.clock import Timer
from recensio.filters import And, Cmp, Filter, Or
from recensio.lifecycle import ChangeType
from recensio.logging import log_extra
from recensio.records import OPEN_END, date_int
from recensio.retrieval.index import IndexHit
from recensio.telemetry import SpanKind

__all__ = [
    "Connection",
    "MirrorSink",
    "StoreRetriever",
    "VectorStoreAdapter",
    "is_neutral",
]

logger = logging.getLogger(__name__)
T = TypeVar("T")


def is_neutral(where: Any) -> bool:
    """True for a `recensio.filters` tree (as opposed to a store's own dialect)."""
    return isinstance(where, (Cmp, And, Or))


def _identity(where: Any) -> Any:
    return where


class Connection(ABC):  # noqa: B024 - every method has a sensible default
    """The lifecycle of an external connection.

    `connect()` and `close()` do nothing by default (a client passed in is
    the caller's to open and close); override them when the adapter owns
    its connection. `health()` is True when `ping()` succeeds.
    `async with adapter:` connects and closes.
    """

    system: str = "external"

    async def connect(self) -> None:  # noqa: B027 - optional hook
        """Open what the adapter owns (a pool, a client)."""

    async def close(self) -> None:  # noqa: B027 - optional hook
        """Release what `connect` opened."""

    async def ping(self) -> None:  # noqa: B027 - optional hook
        """Raise if the backend cannot be reached."""

    async def health(self) -> bool:
        """True when the backend answers; logs a warning when it does not."""
        try:
            await self.ping()
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logger.warning(
                "adapter health check failed",
                extra=log_extra(
                    adapter=type(self).__name__,
                    system=self.system,
                    error_type=type(exc).__name__,
                ),
            )
            return False
        return True

    async def __aenter__(self: T) -> T:
        await self.connect()  # type: ignore[attr-defined]
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()


class VectorStoreAdapter(Connection):
    """A vector store index. Implement the six `_` methods; see the module."""

    system: str = "vector"
    batch_size: int = 512
    # A recensio.filters tree -> the store's filter dialect.
    translate: Callable[[Any], Any] = staticmethod(_identity)

    # -- what a backend implements -------------------------------------------------

    @abstractmethod
    async def _upsert(
        self,
        ids: list[str],
        vectors: list[Sequence[float]] | None,
        texts: list[str],
        metadatas: list[Mapping[str, Any]],
    ) -> None:
        """Insert or replace these records (never called with no ids)."""

    @abstractmethod
    async def _update_metadata(
        self, ids: list[str], metadatas: list[Mapping[str, Any]]
    ) -> None:
        """Merge these fields into the records' metadata; skip unknown ids."""

    @abstractmethod
    async def _delete(self, ids: list[str]) -> None:
        """Delete these records; unknown ids are not an error."""

    @abstractmethod
    async def _delete_where_segment(self, segment_ids: list[str]) -> None:
        """Delete every record whose `rc_segment` is one of these."""

    @abstractmethod
    async def _search(
        self, vector: Sequence[float], k: int, where: Any
    ) -> list[IndexHit]:
        """The `k` nearest records passing `where` (the store's dialect, or None)."""

    @abstractmethod
    async def _count(self) -> int:
        """How many records the index holds."""

    # -- shared behaviour -----------------------------------------------------------

    def collection_name(self) -> str | None:
        """The collection or table, for `db.collection.name` (None: unknown)."""
        return None

    async def ping(self) -> None:
        await self._count()

    async def _run(self, op: str, n: int, call: Callable[[], Awaitable[T]]) -> T:
        tel = tracing.active()
        debug = logger.isEnabledFor(logging.DEBUG)
        if tel.tracer is None and not debug:
            return await call()
        timer = Timer.started()
        attrs = {
            "db.system": self.system,
            "db.operation": op,
            "db.collection": self.collection_name(),
            "batch": n or None,
        }
        with tel.span(f"recensio.index.{op}", SpanKind.STORE, attrs) as s:
            out = await call()
            if isinstance(out, list):
                tel.set_attrs(s, {"rows": len(out)})
        if debug:
            logger.debug(
                "index call",
                extra=log_extra(
                    adapter=type(self).__name__,
                    operation=op,
                    records=n or None,
                    rows=len(out) if isinstance(out, list) else None,
                    duration_ms=round(timer.ms, 3),
                ),
            )
        return out

    def _batches(self, n: int) -> list[slice]:
        size = max(int(self.batch_size or n or 1), 1)
        return [slice(i, i + size) for i in range(0, n, size)]

    async def upsert(
        self,
        ids: Sequence[str],
        vectors: Sequence[Sequence[float]] | None,
        texts: Sequence[str],
        metadatas: Sequence[Mapping[str, Any]],
    ) -> None:
        ids, texts, metadatas = list(ids), list(texts), list(metadatas)
        vecs = list(vectors) if vectors is not None else None
        for part in self._batches(len(ids)):
            chunk = ids[part]
            await self._run(
                "upsert",
                len(chunk),
                lambda chunk=chunk, part=part: self._upsert(
                    chunk,
                    vecs[part] if vecs is not None else None,
                    texts[part],
                    metadatas[part],
                ),
            )

    async def update_metadata(
        self, ids: Sequence[str], metadatas: Sequence[Mapping[str, Any]]
    ) -> None:
        ids, metadatas = list(ids), list(metadatas)
        for part in self._batches(len(ids)):
            chunk = ids[part]
            await self._run(
                "update_metadata",
                len(chunk),
                lambda chunk=chunk, part=part: self._update_metadata(
                    chunk, metadatas[part]
                ),
            )

    async def delete(self, ids: Sequence[str]) -> None:
        ids = list(ids)
        for part in self._batches(len(ids)):
            chunk = ids[part]
            await self._run(
                "delete", len(chunk), lambda chunk=chunk: self._delete(chunk)
            )

    async def delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        segment_ids = list(segment_ids)
        if segment_ids:
            await self._run(
                "delete_where_segment",
                len(segment_ids),
                lambda: self._delete_where_segment(segment_ids),
            )

    async def search_native(
        self, vector: Sequence[float], k: int, where: Any = None
    ) -> list[IndexHit]:
        """Search with `where` in the store's dialect or as a `recensio.filters` tree."""
        native = self.translate(where) if is_neutral(where) else where
        return await self._run("search", 0, lambda: self._search(vector, k, native))

    async def query(
        self, vector: Sequence[float], k: int, where: Filter | None = None
    ) -> list[IndexHit]:
        """The `VectorIndex` port: `where` is a `recensio.filters` tree."""
        return await self.search_native(vector, k, where)

    async def count(self) -> int:
        return await self._run("count", 0, self._count)


class MirrorSink:
    """Apply ledger change sets to a store index. Idempotent (upserts by id).

    `index`: a `VectorStoreAdapter` (or anything with the same methods).
    `embedder`: an `Embedder`, a function `texts -> vectors`, or None to let
    the store embed (Chroma's embedding function, for instance).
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
                # A rewritten interval: close it to nothing rather than delete.
                await self.index.update_metadata(
                    change.removed, [{"rc_valid_to": 0} for _ in change.removed]
                )
        if change.purged_segments:
            await self.index.delete_where_segment(change.purged_segments)


class StoreRetriever:
    """`async search(query, k, where=None)` over a store index, for `Ledger.wrap`.

    `translate` turns a `recensio.filters` tree into the store's filter
    dialect (`where_dialect` names it). `search` accepts either form, so
    `ledger.wrap(retriever, pushdown=True)` works with or without
    `translate=retriever.translate`.
    """

    translate: Callable[[Any], Any]
    where_dialect: str = ""

    def __init__(self, index: Any, embedder: Any) -> None:
        from recensio.adapters._base import as_embedder

        if embedder is None:
            raise ValueError("a retriever needs an embedder for the query")
        self.index = index
        self.embedder = as_embedder(embedder)

    def native(self, where: Any) -> Any:
        return self.translate(where) if is_neutral(where) else where

    async def search(
        self, query: str, k: int = 8, where: Any = None
    ) -> list[dict[str, Any]]:
        vector = (await tracing.embed(self.embedder, [query]))[0]
        hits = await self.index.search_native(vector, k, self.native(where))
        return [
            {"id": h.id, "text": h.text, "score": h.score, "metadata": dict(h.metadata)}
            for h in hits
        ]
