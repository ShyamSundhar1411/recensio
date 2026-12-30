"""The adapter base classes: a new backend is a subclass with six methods."""

from datetime import date
from typing import Any

import pytest

from recensio import Ledger, Lines, MemoryStore, tracing
from recensio.adapters.base import (
    Connection,
    MirrorSink,
    StoreRetriever,
    VectorStoreAdapter,
)
from recensio.filters import Cmp, matches
from recensio.retrieval.embed import Embedder, HashingEmbedder, cosine
from recensio.retrieval.index import IndexHit, MirrorIndex, VectorIndex
from recensio.store.base import LedgerStore


class DictIndex(VectorStoreAdapter):
    """A whole backend: a dict, cosine ranking, filters as predicates."""

    system = "dict"
    batch_size = 2
    translate = staticmethod(lambda f: (lambda md: matches(f, md)))

    def __init__(self) -> None:
        self.rows: dict[str, tuple[list[float], str, dict[str, Any]]] = {}
        self.calls: list[tuple[str, int]] = []
        self.opened = self.closed = False

    async def connect(self) -> None:
        self.opened = True

    async def close(self) -> None:
        self.closed = True

    async def _upsert(self, ids, vectors, texts, metadatas):
        self.calls.append(("upsert", len(ids)))
        for i, v, t, m in zip(ids, vectors, texts, metadatas):
            self.rows[i] = (list(v), t, dict(m))

    async def _update_metadata(self, ids, metadatas):
        self.calls.append(("update", len(ids)))
        for i, m in zip(ids, metadatas):
            if i in self.rows:
                v, t, old = self.rows[i]
                self.rows[i] = (v, t, {**old, **m})

    async def _delete(self, ids):
        self.calls.append(("delete", len(ids)))
        for i in ids:
            self.rows.pop(i, None)

    async def _delete_where_segment(self, segment_ids):
        drop = set(segment_ids)
        for i in [i for i, r in self.rows.items() if r[2].get("rc_segment") in drop]:
            del self.rows[i]

    async def _search(self, vector, k, where):
        keep = where or (lambda md: True)
        hits = [
            IndexHit(i, cosine(vector, v), t, m)
            for i, (v, t, m) in self.rows.items()
            if keep(m)
        ]
        return sorted(hits, key=lambda h: -h.score)[:k]

    async def _count(self):
        return len(self.rows)


def test_the_contract():
    index = DictIndex()
    assert isinstance(index, VectorIndex) and isinstance(index, MirrorIndex)
    assert isinstance(MemoryStore(), LedgerStore)
    assert isinstance(HashingEmbedder(), Embedder)
    with pytest.raises(TypeError):
        VectorStoreAdapter()  # type: ignore[abstract]

    class Half(VectorStoreAdapter):
        async def _count(self):
            return 0

    with pytest.raises(TypeError):
        Half()  # type: ignore[abstract]


async def test_batching_skips_empty_calls_and_translates_filters():
    index = DictIndex()
    await index.upsert([], [], [], [])
    assert index.calls == []
    vec = [1.0, 0.0]
    await index.upsert(
        ["a", "b", "c"],
        [vec, vec, [0.0, 1.0]],
        ["A", "B", "C"],
        [{"rc_scope": "x"}, {"rc_scope": "y"}, {"rc_scope": "x"}],
    )
    assert index.calls == [("upsert", 2), ("upsert", 1)]  # batch_size 2
    assert await index.count() == 3
    hits = await index.query(vec, 5, Cmp("rc_scope", "eq", "x"))
    assert [h.id for h in hits] == ["a", "c"]
    native = await index.search_native(vec, 1, lambda md: md["rc_scope"] == "y")
    assert [h.id for h in native] == ["b"]


async def test_lifecycle_and_health():
    index = DictIndex()
    async with index as opened:
        assert opened is index and index.opened
        assert await index.health()
    assert index.closed

    class Down(DictIndex):
        async def _count(self):
            raise ConnectionError("unreachable")

    assert not await Down().health()

    class Plain(Connection):
        pass

    assert await Plain().health()


async def test_mirror_sink_and_retriever_over_a_custom_backend():
    index = DictIndex()
    embedder = HashingEmbedder(64)
    ledger = Ledger(
        MemoryStore(), segmenter=Lines(), sinks=[MirrorSink(index, embedder)]
    )
    doc, _ = await ledger.create_document(
        "refunds",
        "Refunds",
        "refund window is 30 days",
        effective_from=date(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id, "refund window is 14 days", effective_from=date(2026, 1, 1)
    )
    assert await index.count() == 2
    retriever = StoreRetriever(index, embedder)
    retriever.translate = DictIndex.translate
    out = await retriever.search("refund window", k=5)
    assert {h["text"] for h in out} == {
        "refund window is 30 days",
        "refund window is 14 days",
    }
    # A function works as the embedder too (as_embedder).
    sink = MirrorSink(DictIndex(), lambda texts: [[1.0, 0.0] for _ in texts])
    assert sink.embedder.name == "function"


async def test_index_calls_are_traced():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracing.instrument(provider)
    try:
        index = DictIndex()
        await index.upsert(["a"], [[1.0]], ["A"], [{}])
        await index.query([1.0], 1)
    finally:
        tracing.uninstrument()
    spans = {s.name: s for s in exporter.get_finished_spans()}
    up = spans["recensio.index.upsert"].attributes
    assert up["db.system.name"] == "dict" and up["db.operation.batch.size"] == 1
    assert spans["recensio.index.search"].attributes["db.response.returned_rows"] == 1


def test_old_import_paths_still_work():
    from recensio.adapters import _base

    assert _base.MirrorSink is MirrorSink and _base.StoreRetriever is StoreRetriever
