"""pgvector adapters. The translator is tested without a database; the store
tests run only when RECENSIO_TEST_PG_DSN points at a PostgreSQL with the
`vector` extension available, e.g. the pgvector/pgvector Docker image."""

import os
import uuid
from datetime import date

import pytest

from recensio.adapters.pgvector import to_pgvector
from recensio.filters import And, Cmp, Or, matches, point_in_time
from recensio.records import GLOBAL_TAG

D = date
DSN = os.environ.get("RECENSIO_TEST_PG_DSN")


def test_to_pgvector_binds_every_value():
    hostile = "x'; DROP TABLE t; --"
    f = And(
        (
            Cmp("rc_scope", "in", [GLOBAL_TAG, hostile]),
            Or((Cmp("rc_valid_from", "lte", 20260601), Cmp("flag", "eq", True))),
            Cmp("basis", "nin", ["signed"]),
            Cmp("rc_doc", "ne", hostile),
            Cmp(hostile, "gt", 0.5),
        )
    )
    sql, params = to_pgvector(f)
    assert sql == (
        '("rc_scope" = ANY(%s) AND '
        '("rc_valid_from" <= %s OR (metadata->>%s::text)::boolean = %s) AND '
        "((metadata->>%s::text) IS NULL OR (metadata->>%s::text) <> ALL(%s)) AND "
        '"rc_doc" IS DISTINCT FROM %s AND '
        "(metadata->>%s::text)::numeric > %s)"
    )
    assert params == [
        [GLOBAL_TAG, hostile],
        20260601,
        "flag",
        True,
        "basis",
        "basis",
        ["signed"],
        hostile,
        hostile,
        0.5,
    ]
    assert hostile not in sql
    assert sql.count("%s") == len(params)
    assert to_pgvector(None) == ("TRUE", [])
    assert to_pgvector(Cmp("rc_doc", "in", [])) == ("FALSE", [])
    assert to_pgvector(Cmp("rc_doc", "nin", [])) == ("TRUE", [])


def test_point_in_time_placeholders_match_params():
    for f in (
        point_in_time(D(2026, 6, 1), "acme", overlaid=["doc1"]),
        point_in_time({"signed": D(2026, 1, 10), "*": D(2026, 3, 1)}, None),
    ):
        sql, params = to_pgvector(f)
        assert sql.count("%s") == len(params)


pytestmark_db = pytest.mark.skipif(
    not DSN, reason="set RECENSIO_TEST_PG_DSN to run the PostgreSQL tests"
)


@pytest.fixture
async def conn():
    psycopg = pytest.importorskip("psycopg")
    async with await psycopg.AsyncConnection.connect(DSN, autocommit=True) as c:
        yield c


@pytest.fixture
def table():
    return f"rc_test_{uuid.uuid4().hex[:10]}"


async def drop(conn, table):
    from psycopg import sql

    await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


async def two_versions(sink):
    from recensio import Ledger, Lines, MemoryStore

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


@pytestmark_db
async def test_sink_index_and_wrap_on_postgres(conn, table):
    from recensio import HashingEmbedder
    from recensio.adapters.pgvector import (
        PgVectorIndex,
        PgVectorRetriever,
        PgVectorSink,
    )

    emb = HashingEmbedder()
    try:
        ledger, v2 = await two_versions(PgVectorSink(conn, emb, table))
        index = PgVectorIndex(DSN, table)  # a connection string works too
        assert await index.count() == 3
        vec = (await emb.embed(["refund window"]))[0]
        now = await index.query(vec, 10, await ledger.filter_for(D(2026, 6, 1)))
        assert {h.text for h in now} == {"refund window: 14 days", "shipping: free"}
        then = await index.query(vec, 10, await ledger.filter_for(D(2025, 6, 1)))
        assert {h.text for h in then} == {"refund window: 30 days", "shipping: free"}

        retriever = PgVectorRetriever(conn, emb, table)
        wrapped = ledger.wrap(
            retriever, with_ledger=False, pushdown=True, translate=to_pgvector
        )
        hits = await wrapped.search("refund window", k=3, as_of=D(2025, 6, 1))
        assert hits[0].text == "refund window: 30 days"
        assert hits[0].version_number == 1 and hits[0].valid_to == D(2026, 1, 1)

        await ledger.withdraw(v2.id, "typo")
        now = await index.query(vec, 10, await ledger.filter_for(D(2026, 6, 1)))
        assert {h.text for h in now} == {"refund window: 30 days", "shipping: free"}
        assert await index.count() == 3  # closed, not deleted
        await index.delete_where_segment([h.metadata["rc_segment"] for h in now])
        assert await index.count() == 1
    finally:
        await drop(conn, table)


@pytestmark_db
@pytest.mark.parametrize(
    "f",
    [
        point_in_time(D(2026, 6, 1), "acme", overlaid=["doc1"]),
        point_in_time({"signed": D(2026, 1, 10), "*": D(2026, 3, 1)}, None),
        point_in_time(D(2026, 2, 1), None),
    ],
)
async def test_to_pgvector_filters_like_matches(conn, table, f):
    from recensio.adapters.pgvector import PgVectorIndex

    index = PgVectorIndex(conn, table)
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
    try:
        await index.upsert(
            [i for i, _ in rows],
            [[1.0, 0.0]] * len(rows),
            [i for i, _ in rows],
            [m for _, m in rows],
        )
        got = {h.id for h in await index.query([1.0, 0.0], 50, f)}
        assert got == {i for i, md in rows if matches(f, md)}
        await index.update_metadata(["r0"], [{"rc_valid_to": 1, "note": "x"}])
        (r0,) = [h for h in await index.query([1.0, 0.0], 50) if h.id == "r0"]
        assert r0.metadata["rc_valid_to"] == 1 and r0.metadata["note"] == "x"
    finally:
        await drop(conn, table)
