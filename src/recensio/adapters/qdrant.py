"""Qdrant adapters (extra `[qdrant]`).

- `to_qdrant_filter`: a `recensio.filters` tree as a `qdrant_client.models.Filter`
  (`recensio.filters.to_qdrant` gives the same as a JSON dict).
- `QdrantIndex`: the VectorIndex port over a Qdrant collection, with the
  point-in-time filter pushed down as `query_filter`.
- `QdrantSink`: mirrors ledger change sets into the collection. Added records
  are upserted with the rc_* payload; closed records get their `rc_valid_to`
  set (never deleted); purge and evict delete.
- `QdrantRetriever`: `async search(query, k, where=None)` for `Ledger.wrap`.

Qdrant point ids must be integers or UUIDs, so each record id is mapped to a
UUID (`point_id`) and kept in the payload as `rc_id`. The text is kept in the
payload under `text_key` ("text"). Works with `QdrantClient` (including
`QdrantClient(":memory:")`) and `AsyncQdrantClient`. The collection is created
on the first upsert (cosine distance, size from the first vector) if it does
not exist.
"""

import uuid
from typing import Any, Mapping, Sequence

from recensio.adapters._base import MirrorSink, StoreRetriever, call, is_neutral
from recensio.adapters.base import VectorStoreAdapter
from recensio.filters import Filter, to_qdrant
from recensio.retrieval.index import IndexHit

NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://pypi.org/project/recensio/")


def point_id(record_id: str) -> str:
    """The Qdrant point id (a UUID) of a record id."""
    return str(uuid.uuid5(NAMESPACE, record_id))


def to_qdrant_filter(f: Filter | None) -> Any:
    """A `qdrant_client.models.Filter`, or None for no filter."""
    from qdrant_client import models

    body = to_qdrant(f)
    return models.Filter.model_validate(body) if body else None


def _native(where: Any) -> Any:
    from qdrant_client import models

    if where is None or isinstance(where, models.Filter):
        return where
    if is_neutral(where):
        return to_qdrant_filter(where)
    if isinstance(where, Mapping):
        return models.Filter.model_validate(where) if where else None
    return where


class QdrantIndex(VectorStoreAdapter):
    system = "qdrant"
    translate = staticmethod(to_qdrant_filter)

    def collection_name(self) -> str | None:
        return self.collection

    def __init__(
        self,
        client: Any,
        collection: str,
        *,
        text_key: str = "text",
        vector_name: str | None = None,
    ) -> None:
        self.client = client
        self.collection = collection
        self.text_key = text_key
        self.vector_name = vector_name
        self._exists = False

    async def exists(self) -> bool:
        if not self._exists:
            self._exists = await call(self.client.collection_exists, self.collection)
        return self._exists

    async def _ensure(self, size: int) -> None:
        from qdrant_client import models

        if await self.exists():
            return
        params = models.VectorParams(size=size, distance=models.Distance.COSINE)
        await call(
            self.client.create_collection,
            self.collection,
            vectors_config={self.vector_name: params} if self.vector_name else params,
        )
        self._exists = True

    async def _upsert(self, ids, vectors, texts, metadatas) -> None:
        from qdrant_client import models

        ids = list(ids)
        if not ids:
            return
        if vectors is None:
            raise ValueError("QdrantIndex needs vectors: pass an embedder")
        vectors = [list(map(float, v)) for v in vectors]
        await self._ensure(len(vectors[0]))
        points = [
            models.PointStruct(
                id=point_id(i),
                vector={self.vector_name: v} if self.vector_name else v,
                payload={**dict(m), self.text_key: t, "rc_id": i},
            )
            for i, v, t, m in zip(ids, vectors, texts, metadatas)
        ]
        await call(self.client.upsert, self.collection, points=points)

    async def _update_metadata(self, ids, metadatas) -> None:
        ids = list(ids)
        if not ids or not await self.exists():
            return
        found = await call(
            self.client.retrieve,
            self.collection,
            ids=[point_id(i) for i in ids],
            with_payload=False,
        )
        present = {str(p.id) for p in found}
        groups: dict[tuple, tuple[dict, list[str]]] = {}
        for i, m in zip(ids, metadatas):
            pid = point_id(i)
            if pid in present:
                key = tuple(sorted(m.items()))
                groups.setdefault(key, (dict(m), []))[1].append(pid)
        for payload, pids in groups.values():
            await call(
                self.client.set_payload, self.collection, payload=payload, points=pids
            )

    async def _delete(self, ids) -> None:
        from qdrant_client import models

        ids = list(ids)
        if ids and await self.exists():
            await call(
                self.client.delete,
                self.collection,
                points_selector=models.PointIdsList(points=[point_id(i) for i in ids]),
            )

    async def _delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        from qdrant_client import models

        if segment_ids and await self.exists():
            cond = models.FieldCondition(
                key="rc_segment", match=models.MatchAny(any=list(segment_ids))
            )
            await call(
                self.client.delete,
                self.collection,
                points_selector=models.FilterSelector(
                    filter=models.Filter(must=[cond])
                ),
            )

    async def _search(self, vector, k: int, where: Any = None) -> list[IndexHit]:
        if not await self.exists():
            return []
        result = await call(
            self.client.query_points,
            self.collection,
            query=list(map(float, vector)),
            using=self.vector_name,
            query_filter=_native(where),
            limit=k,
            with_payload=True,
        )
        hits = []
        for p in result.points:
            payload = dict(p.payload or {})
            text = payload.pop(self.text_key, "") or ""
            rid = payload.pop("rc_id", None) or str(p.id)
            hits.append(IndexHit(rid, float(p.score), text, payload))
        return hits

    async def _count(self) -> int:
        if not await self.exists():
            return 0
        return (await call(self.client.count, self.collection, exact=True)).count


class QdrantSink(MirrorSink):
    """Apply ledger change sets to a Qdrant collection. Idempotent."""

    def __init__(
        self,
        client: Any,
        collection: str,
        embedder: Any,
        *,
        text_key: str = "text",
        vector_name: str | None = None,
    ) -> None:
        if embedder is None:
            raise ValueError("QdrantSink needs an embedder (Qdrant stores vectors)")
        super().__init__(
            QdrantIndex(client, collection, text_key=text_key, vector_name=vector_name),
            embedder,
        )


class QdrantRetriever(StoreRetriever):
    """Vector search over a Qdrant collection, as `async search(query, k, where)`.

    `where` may be a `recensio.filters` tree, a `models.Filter` or its JSON
    dict; use it with `ledger.wrap(retriever, pushdown=True,
    translate=QdrantRetriever.translate)`.
    """

    translate = staticmethod(to_qdrant_filter)
    where_dialect = "qdrant"
    # wrap(pushdown="auto") pushes the recensio filter tree; search() translates it.
    recensio_translate = "recensio"

    def __init__(
        self,
        client: Any,
        collection: str,
        embedder: Any,
        *,
        text_key: str = "text",
        vector_name: str | None = None,
    ) -> None:
        super().__init__(
            QdrantIndex(client, collection, text_key=text_key, vector_name=vector_name),
            embedder,
        )
