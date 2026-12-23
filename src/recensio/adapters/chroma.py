"""ChromaDB adapters (extra `[chroma]`).

- `ChromaIndex`: the VectorIndex port over a Chroma collection, with the
  point-in-time filter pushed down as a `where` clause.
- `ChromaSink`: mirrors ledger change sets into a collection you already
  have. Added records are upserted with the rc_* metadata; closed records get
  their `rc_valid_to` set (never deleted); purge and evict delete.

Pass an `embedder` to supply vectors yourself; without one the collection's
own embedding function embeds the documents (as your RAG already does).
"""

import asyncio
from typing import Any, Mapping, Sequence

from recensio.changes import ChangeSet
from recensio.filters import Filter, to_chroma
from recensio.records import OPEN_END, date_int
from recensio.retrieval.embed import Embedder
from recensio.retrieval.index import IndexHit


def _clean(md: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in md.items() if isinstance(v, (str, int, float, bool))}


class ChromaIndex:
    def __init__(self, collection: Any) -> None:
        self.collection = collection

    async def upsert(self, ids, vectors, texts, metadatas) -> None:
        kwargs: dict[str, Any] = {
            "ids": list(ids),
            "documents": list(texts),
            "metadatas": [_clean(m) for m in metadatas],
        }
        if vectors is not None:
            kwargs["embeddings"] = [list(v) for v in vectors]
        if kwargs["ids"]:
            await asyncio.to_thread(self.collection.upsert, **kwargs)

    async def update_metadata(self, ids, metadatas) -> None:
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

    async def delete(self, ids) -> None:
        ids = list(ids)
        if ids:
            await asyncio.to_thread(self.collection.delete, ids=ids)

    async def delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        if segment_ids:
            await asyncio.to_thread(
                self.collection.delete, where={"rc_segment": {"$in": list(segment_ids)}}
            )

    async def query(self, vector, k, where: Filter | None = None) -> list[IndexHit]:
        n = await self.count()
        if not n:
            return []
        result = await asyncio.to_thread(
            self.collection.query,
            query_embeddings=[list(vector)],
            n_results=min(k, n),
            where=to_chroma(where),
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

    async def count(self) -> int:
        return await asyncio.to_thread(self.collection.count)


class ChromaSink:
    """Apply ledger change sets to a Chroma collection. Idempotent (upserts by id)."""

    def __init__(self, collection: Any, embedder: Embedder | None = None) -> None:
        self.index = ChromaIndex(collection)
        self.embedder = embedder

    async def apply(self, change: ChangeSet) -> None:
        if change.added:
            texts = [r.text for r in change.added]
            vectors = await self.embedder.embed(texts) if self.embedder else None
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
            if change.kind in ("purge", "evict"):
                await self.index.delete(change.removed)
            else:
                # A rewritten interval: close it to nothing rather than delete.
                await self.index.update_metadata(
                    change.removed, [{"rc_valid_to": 0} for _ in change.removed]
                )
        if change.purged_segments:
            await self.index.delete_where_segment(change.purged_segments)
