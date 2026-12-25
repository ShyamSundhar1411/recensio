"""LanceDB adapters against a local LanceDB in a temporary directory."""

from datetime import date

import pytest

from recensio.adapters.lancedb import to_lancedb
from recensio.filters import And, Cmp, Or, matches, point_in_time
from recensio.records import GLOBAL_TAG

D = date


def test_to_lancedb_quotes_values_and_columns():
    f = And(
        (
            Cmp("rc_scope", "in", [GLOBAL_TAG, "it's"]),
            Or((Cmp("rc_valid_from", "lte", 20260601), Cmp("flag", "eq", True))),
            Cmp("basis", "nin", ["signed"]),
            Cmp("rc_doc", "ne", "a'; DROP TABLE x; --"),
            Cmp("weight", "gt", 0.5),
        )
    )
    assert to_lancedb(f) == (
        "(`rc_scope` IN ('__global__', 'it''s') AND "
        "(`rc_valid_from` <= 20260601 OR `flag` = TRUE) AND "
        "(`basis` IS NULL OR `basis` NOT IN ('signed')) AND "
        "(`rc_doc` IS NULL OR `rc_doc` <> 'a''; DROP TABLE x; --') AND "
        "`weight` > 0.5)"
    )
    assert to_lancedb(None) is None
    assert to_lancedb(Cmp("x", "in", [])) == "FALSE"
    assert to_lancedb(Cmp("x", "nin", [])) == "TRUE"
    with pytest.raises(ValueError):
        to_lancedb(Cmp("bad`name", "eq", 1))
    with pytest.raises(TypeError):
        to_lancedb(Cmp("x", "eq", object()))
    with pytest.raises(ValueError):
        to_lancedb(Cmp("x", "eq", float("nan")))


lancedb = pytest.importorskip("lancedb")

from recensio import HashingEmbedder, Ledger, Lines, MemoryStore  # noqa: E402
from recensio.adapters.lancedb import (  # noqa: E402
    LanceDBIndex,
    LanceDBRetriever,
    LanceDBSink,
)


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


async def test_sink_mirrors_versions_and_index_filters_by_date(tmp_path):
    db = lancedb.connect(tmp_path)
    emb = HashingEmbedder()
    ledger, v2 = await two_versions(LanceDBSink(db, emb, "kb"))
    index = LanceDBIndex(db, "kb")
    assert await index.count() == 3
    vec = (await emb.embed(["refund window"]))[0]
    now = await index.query(vec, 10, await ledger.filter_for(D(2026, 6, 1)))
    assert {h.text for h in now} == {"refund window: 14 days", "shipping: free"}
    then = await index.query(vec, 10, await ledger.filter_for(D(2025, 6, 1)))
    assert {h.text for h in then} == {"refund window: 30 days", "shipping: free"}
    assert {h.id for h in then} <= {r.id for r in await ledger.records()}
    await ledger.withdraw(v2.id, "typo")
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
async def test_to_lancedb_filters_like_matches(tmp_path, f):
    index = LanceDBIndex(lancedb.connect(tmp_path), "f", columns={"basis": "string"})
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
    assert got == {i for i, md in rows if matches(f, md)}


async def test_retriever_with_wrap_pushdown_and_extra_metadata(tmp_path):
    db = lancedb.connect(tmp_path)
    emb = HashingEmbedder()
    ledger = Ledger(
        MemoryStore(),
        segmenter=Lines(),
        sinks=[LanceDBSink(db, emb, "kb")],
        record_metadata=lambda *a, **kw: {"team": "ops"},
    )
    doc, _ = await ledger.create_document(
        "terms", "Terms", "refund window: 30 days", effective_from=D(2025, 1, 1)
    )
    await ledger.ingest(doc.id, "refund window: 14 days", effective_from=D(2026, 1, 1))
    retriever = LanceDBRetriever(db, emb, "kb")
    assert retriever.where_dialect == "lancedb"
    wrapped = ledger.wrap(
        retriever, with_ledger=False, pushdown=True, translate=to_lancedb
    )
    hits = await wrapped.search("refund window", k=3, as_of=D(2025, 6, 1))
    assert [h.text for h in hits] == ["refund window: 30 days"]
    assert hits[0].version_number == 1 and hits[0].valid_to == D(2026, 1, 1)
    raw = await retriever.search("refund", 3, where="`rc_version_number` = 2")
    assert [r["text"] for r in raw] == ["refund window: 14 days"]
    assert raw[0]["metadata"]["team"] == "ops"  # kept in rc_meta, returned flat
    plain = ledger.wrap(retriever, with_ledger=False, pushdown=True)
    hits = await plain.search("refund window", k=3, as_of=D(2026, 6, 1))
    assert [h.text for h in hits] == ["refund window: 14 days"]


async def test_missing_table_is_empty(tmp_path):
    index = LanceDBIndex(lancedb.connect(tmp_path), "nothing")
    assert await index.count() == 0
    assert await index.query([1.0, 0.0], 5) == []
    await index.update_metadata(["x"], [{"rc_valid_to": 0}])
    await index.delete(["x"])


async def test_update_metadata_merges_fields_without_a_column(tmp_path):
    index = LanceDBIndex(lancedb.connect(tmp_path), "m")
    await index.upsert(["a"], [[1.0, 0.0]], ["text a"], [{"rc_valid_to": 5}])
    await index.update_metadata(["a", "missing"], [{"rc_valid_to": 7, "note": "x"}] * 2)
    (hit,) = await index.query([1.0, 0.0], 5)
    assert hit.metadata["rc_valid_to"] == 7 and hit.metadata["note"] == "x"
