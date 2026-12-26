"""Qdrant adapters against an in-memory Qdrant (no server, no network)."""

from datetime import date

import pytest

pytest.importorskip("qdrant_client")

from qdrant_client import QdrantClient  # noqa: E402

from recensio import HashingEmbedder, Ledger, Lines, MemoryStore  # noqa: E402
from recensio.adapters.qdrant import (  # noqa: E402
    QdrantIndex,
    QdrantRetriever,
    QdrantSink,
    point_id,
    to_qdrant_filter,
)
from recensio.filters import matches, point_in_time  # noqa: E402
from recensio.records import GLOBAL_TAG  # noqa: E402

D = date


async def two_versions(sink):
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[sink])
    doc, _ = await ledger.create_document(
        "terms",
        "Terms",
        "refund window: 30 days\nshipping: free",
        effective_from=D(2025, 1, 1),
    )
    v2 = await ledger.ingest(
        doc.id, "refund window: 14 days\nshipping: free", effective_from=D(2026, 1, 1)
    )
    return ledger, v2


async def test_sink_mirrors_versions_and_index_filters_by_date():
    client = QdrantClient(":memory:")
    emb = HashingEmbedder()
    ledger, _ = await two_versions(QdrantSink(client, "kb", emb))
    index = QdrantIndex(client, "kb")
    assert await index.count() == 3
    vec = (await emb.embed(["refund window"]))[0]
    now = await index.query(vec, 10, await ledger.filter_for(D(2026, 6, 1)))
    assert {h.text for h in now} == {"refund window: 14 days", "shipping: free"}
    then = await index.query(vec, 10, await ledger.filter_for(D(2025, 6, 1)))
    assert {h.text for h in then} == {"refund window: 30 days", "shipping: free"}
    # the original record id comes back, not the Qdrant UUID
    ids = {r.id for r in await ledger.records()}
    assert {h.id for h in then} <= ids


async def test_withdraw_closes_and_purge_deletes():
    client = QdrantClient(":memory:")
    emb = HashingEmbedder()
    ledger, v2 = await two_versions(QdrantSink(client, "kb", emb))
    await ledger.withdraw(v2.id, "typo")
    index = QdrantIndex(client, "kb")
    vec = (await emb.embed(["refund"]))[0]
    now = await index.query(vec, 10, await ledger.filter_for(D(2026, 6, 1)))
    assert {h.text for h in now} == {"refund window: 30 days", "shipping: free"}
    assert await index.count() == 3  # closed, not deleted
    await index.delete_where_segment([h.metadata["rc_segment"] for h in now])
    assert await index.count() == 1


@pytest.mark.parametrize(
    "f",
    [
        point_in_time(D(2026, 6, 1), "acme", overlaid=["doc1"]),
        point_in_time({"signed": D(2026, 1, 10), "*": D(2026, 3, 1)}, None),
        point_in_time(D(2026, 2, 1), None),
    ],
)
async def test_to_qdrant_filters_like_matches(f):
    """Qdrant keeps exactly the records `matches` keeps, including records
    without the basis field (they take the "*" date)."""
    client = QdrantClient(":memory:")
    index = QdrantIndex(client, "f")
    rows = []
    for n, (scope, doc, frm, to, basis) in enumerate(
        [
            (GLOBAL_TAG, "doc1", 20250101, 99991231, None),
            (GLOBAL_TAG, "doc2", 20250101, 20260301, "signed"),
            ("acme", "doc1", 20260101, 99991231, None),
            ("other", "doc3", 20250101, 99991231, "renewal"),
            (GLOBAL_TAG, "doc4", 20260201, 99991231, "signed"),
            (GLOBAL_TAG, "doc5", 20260115, 99991231, None),
        ]
    ):
        md = {
            "rc_scope": scope,
            "rc_doc": doc,
            "rc_valid_from": frm,
            "rc_valid_to": to,
        }
        if basis:
            md["basis"] = basis
        rows.append((f"r{n}", md))
    await index.upsert(
        [i for i, _ in rows],
        [[1.0, 0.0]] * len(rows),
        [i for i, _ in rows],
        [m for _, m in rows],
    )
    got = {h.id for h in await index.query([1.0, 0.0], 50, f)}
    want = {i for i, md in rows if matches(f, md)}
    assert got == want


async def test_retriever_with_wrap_pushdown():
    client = QdrantClient(":memory:")
    emb = HashingEmbedder()
    ledger, _ = await two_versions(QdrantSink(client, "kb", emb))
    retriever = QdrantRetriever(client, "kb", emb)
    assert retriever.where_dialect == "qdrant"
    wrapped = ledger.wrap(
        retriever, with_ledger=False, pushdown=True, translate=retriever.translate
    )
    hits = await wrapped.search("refund window", k=3, as_of=D(2025, 6, 1))
    assert hits[0].text == "refund window: 30 days"
    assert hits[0].version_number == 1 and hits[0].valid_to == D(2026, 1, 1)
    assert "refund window: 14 days" not in {h.text for h in hits}
    # a neutral filter (no translate) is translated by the retriever itself
    plain = ledger.wrap(retriever, with_ledger=False, pushdown=True)
    hits = await plain.search("refund window", k=3, as_of=D(2026, 6, 1))
    assert hits[0].text == "refund window: 14 days" and hits[0].version_number == 2


async def test_retriever_takes_native_filters_and_function_embedders():
    client = QdrantClient(":memory:")
    emb = HashingEmbedder()

    def embed(texts):  # any function texts -> vectors
        return [emb._vector(t) for t in texts]

    ledger, _ = await two_versions(QdrantSink(client, "kb", embed))
    retriever = QdrantRetriever(client, "kb", embed)
    f = await ledger.filter_for(D(2025, 6, 1))
    as_model = await retriever.search("refund", 5, where=to_qdrant_filter(f))
    from recensio.filters import to_qdrant

    as_dict = await retriever.search("refund", 5, where=to_qdrant(f))
    assert [r["id"] for r in as_model] == [r["id"] for r in as_dict]
    assert {r["text"] for r in as_model} == {"refund window: 30 days", "shipping: free"}
    assert all(r["metadata"]["rc_valid_from"] for r in as_model)
    assert point_id(as_model[0]["id"]) != as_model[0]["id"]


async def test_missing_collection_is_empty():
    index = QdrantIndex(QdrantClient(":memory:"), "nothing")
    assert await index.count() == 0
    assert await index.query([1.0, 0.0], 5) == []
    await index.update_metadata(["x"], [{"rc_valid_to": 0}])
    await index.delete(["x"])


async def test_wrap_defaults_push_into_the_retriever():
    """wrap(retriever) with no options pushes the filter: the store retriever
    declares `recensio_translate`, so pushdown="auto" finds a translator."""
    client = QdrantClient(":memory:")
    emb = HashingEmbedder()
    ledger, _ = await two_versions(QdrantSink(client, "kb", emb))
    wrapped = ledger.wrap(QdrantRetriever(client, "kb", emb))
    assert wrapped.describe()["filter"].startswith("pushdown")
    hits = await wrapped.search("refund window", k=3, as_of=D(2025, 6, 1))
    assert hits[0].text == "refund window: 30 days"
    assert "refund window: 14 days" not in {h.text for h in hits}
