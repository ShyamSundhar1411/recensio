"""The vector index port, and a brute-force cosine implementation."""

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from recensio.filters import Filter, matches
from recensio.retrieval.embed import cosine


@dataclass(frozen=True)
class IndexHit:
    id: str
    score: float
    text: str
    metadata: Mapping[str, Any]


@runtime_checkable
class VectorIndex(Protocol):
    async def upsert(
        self,
        ids: Sequence[str],
        vectors: Sequence[Sequence[float]] | None,
        texts: Sequence[str],
        metadatas: Sequence[Mapping[str, Any]],
    ) -> None:
        ...

    async def update_metadata(
        self, ids: Sequence[str], metadatas: Sequence[Mapping[str, Any]]
    ) -> None:
        ...

    async def delete(self, ids: Sequence[str]) -> None:
        ...

    async def query(
        self, vector: Sequence[float], k: int, where: Filter | None = None
    ) -> list[IndexHit]:
        ...

    async def count(self) -> int:
        ...


@runtime_checkable
class MirrorIndex(VectorIndex, Protocol):
    """A `VectorIndex` a `MirrorSink` can keep in step with the ledger: it can
    also delete every record of a purged segment."""

    async def delete_where_segment(self, segment_ids: Sequence[str]) -> None:
        ...


class BruteForceIndex:
    """Exact cosine search in memory. Fine to tens of thousands of records."""

    def __init__(self) -> None:
        self._rows: dict[str, tuple[list[float], str, dict[str, Any]]] = {}

    async def upsert(self, ids, vectors, texts, metadatas) -> None:
        if vectors is None:
            raise ValueError("BruteForceIndex needs vectors")
        for i, v, t, m in zip(ids, vectors, texts, metadatas):
            self._rows[i] = (list(v), t, dict(m))

    async def update_metadata(self, ids, metadatas) -> None:
        for i, m in zip(ids, metadatas):
            if i in self._rows:
                v, t, old = self._rows[i]
                self._rows[i] = (v, t, {**old, **m})

    async def delete(self, ids) -> None:
        for i in ids:
            self._rows.pop(i, None)

    async def query(self, vector, k, where=None) -> list[IndexHit]:
        scored = [
            IndexHit(i, cosine(vector, v), t, m)
            for i, (v, t, m) in self._rows.items()
            if matches(where, m)
        ]
        scored.sort(key=lambda h: (-h.score, h.id))
        return scored[:k]

    async def count(self) -> int:
        return len(self._rows)

    async def delete_where_segment(self, segment_ids) -> None:
        drop = set(segment_ids)
        for i in [
            i for i, (_, _, m) in self._rows.items() if m.get("rc_segment") in drop
        ]:
            del self._rows[i]

    def ids(self) -> set[str]:
        return set(self._rows)
