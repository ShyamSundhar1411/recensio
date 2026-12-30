"""ChromaDB adapters (extra `[chroma]`).

- `ChromaIndex`: the VectorIndex port over a Chroma collection, with the
  point-in-time filter pushed down as a `where` clause.
- `ChromaSink`: a `MirrorSink` over a `ChromaIndex`: mirrors ledger change
  sets into a collection you already have. Added records are upserted with the rc_* metadata; closed records get
  their `rc_valid_to` set (never deleted); purge and evict delete.

Pass an `embedder` to supply vectors yourself; without one the collection's
own embedding function embeds the documents (as your RAG already does).
"""

import asyncio
from typing import Any, Mapping, Sequence

from recensio.adapters.base import MirrorSink, VectorStoreAdapter
from recensio.filters import to_chroma
from recensio.retrieval.embed import Embedder
from recensio.retrieval.index import IndexHit


def _clean(md: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in md.items() if isinstance(v, (str, int, float, bool))}


class ChromaIndex(VectorStoreAdapter):
    system = "chroma"
    translate = staticmethod(to_chroma)

    def __init__(self, collection: Any) -> None:
        self.collection = collection

    def collection_name(self) -> str | None:
        return getattr(self.collection, "name", None)

    async def _upsert(self, ids, vectors, texts, metadatas) -> None:
        kwargs: dict[str, Any] = {
            "ids": list(ids),
            "documents": list(texts),
            "metadatas": [_clean(m) for m in metadatas],
        }
        if vectors is not None:
            kwargs["embeddings"] = [list(v) for v in vectors]
        if kwargs["ids"]:
            await asyncio.to_thread(self.collection.upsert, **kwargs)

    async def _update_metadata(self, ids, metadatas) -> None:
        ids = list(ids)
        if not ids:
            return
        current = await asyncio.to_thread(
            self.collection.get, ids=ids, include=["metadatas"]
        )
        old = dict(zip(current["ids"], current["metadatas"] or []))
        merged_ids, merged = [], []
        for i, m in zip(ids, metadatas):
            if i in old:
                merged_ids.append(i)
                merged.append(_clean({**(old[i] or {}), **m}))
        if merged_ids:
            await asyncio.to_thread(
                self.collection.update, ids=merged_ids, metadatas=merged
            )

    async def _delete(self, ids) -> None:
        ids = list(ids)
        if ids:
            await asyncio.to_thread(self.collection.delete, ids=ids)

    async def _delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        if segment_ids:
            await asyncio.to_thread(
                self.collection.delete, where={"rc_segment": {"$in": list(segment_ids)}}
            )

    async def _search(self, vector, k, where: Any = None) -> list[IndexHit]:
        n = await self._count()
        if not n:
            return []
        result = await asyncio.to_thread(
            self.collection.query,
            query_embeddings=[list(vector)],
            n_results=min(k, n),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        hits = []
        for i, doc, md, dist in zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
        ):
            hits.append(IndexHit(i, 1.0 - float(dist), doc or "", md or {}))
        return hits

    async def _count(self) -> int:
        return await asyncio.to_thread(self.collection.count)


class ChromaSink(MirrorSink):
    """Apply ledger change sets to a Chroma collection. Idempotent (upserts by id).

    Without an `embedder` the collection's own embedding function embeds
    the documents."""

    def __init__(self, collection: Any, embedder: Embedder | None = None) -> None:
        super().__init__(ChromaIndex(collection), embedder)
