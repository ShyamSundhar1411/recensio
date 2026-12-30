"""One contract every vector store adapter is held to.

Each test runs once per backend:

- `dict`: the reference adapter from test_adapter_base (a dict and `matches`);
- `qdrant`: an in-memory Qdrant, or the server at RECENSIO_TEST_QDRANT_URL;
- `lancedb`: a local LanceDB in a temporary directory;
- `chroma`: an in-process Chroma;
- `pgvector`: the PostgreSQL at RECENSIO_TEST_PG_DSN.

A backend whose client is not installed, or whose server is not configured,
is skipped; with RECENSIO_TEST_ALL_ADAPTERS set (the CI adapters job) it
fails instead, so a broken setup cannot pass as skips. The contract: writes (upsert, merge metadata, close, delete,
purge by segment, count), every `recensio.filters` operator agreeing with
`matches` (a missing field included), and, over random histories mirrored
through a `MirrorSink`, every search at a date returning exactly what
`Ledger.resolve` says is in force then.
"""

import contextlib
import importlib.util
import os
import random
import uuid
from datetime import date, timedelta
from typing import Any, AsyncIterator, Callable

import pytest
from test_adapter_base import DictIndex

from recensio import HashingEmbedder, Ledger, LedgerError, Lines, MemoryStore
from recensio.adapters.base import MirrorSink, VectorStoreAdapter
from recensio.filters import And, Cmp, Or, matches, point_in_time

QDRANT_URL = os.environ.get("RECENSIO_TEST_QDRANT_URL")
PG_DSN = os.environ.get("RECENSIO_TEST_PG_DSN")
ALL_ADAPTERS = bool(os.environ.get("RECENSIO_TEST_ALL_ADAPTERS"))


def _installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _name() -> str:
    return f"rc_conf_{uuid.uuid4().hex[:10]}"


@contextlib.asynccontextmanager
async def _dict(tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    yield DictIndex()


@contextlib.asynccontextmanager
async def _qdrant(tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    from qdrant_client import QdrantClient

    from recensio.adapters.qdrant import QdrantIndex

    client = QdrantClient(url=QDRANT_URL) if QDRANT_URL else QdrantClient(":memory:")
    name = _name()
    try:
        yield QdrantIndex(client, name)
    finally:
        if client.collection_exists(name):
            client.delete_collection(name)
        client.close()


@contextlib.asynccontextmanager
async def _lancedb(tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    import lancedb

    from recensio.adapters.lancedb import LanceDBIndex

    # LanceDB filters only name columns: the fields the suite filters on are
    # declared, as docs/integrations.md tells users to declare theirs.
    yield LanceDBIndex(
        lancedb.connect(str(tmp_path / "lance")),
        _name(),
        columns={"n": "int64", "tag": "string"},
    )


@contextlib.asynccontextmanager
async def _chroma(tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    import chromadb

    from recensio.adapters.chroma import ChromaIndex

    client = chromadb.EphemeralClient()
    name = _name()
    try:
        yield ChromaIndex(client.create_collection(name))
    finally:
        client.delete_collection(name)


@contextlib.asynccontextmanager
async def _pgvector(tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    import psycopg
    from psycopg import sql

    from recensio.adapters.pgvector import PgVectorIndex

    table = _name()
    async with await psycopg.AsyncConnection.connect(PG_DSN, autocommit=True) as conn:
        try:
            yield PgVectorIndex(conn, table)
        finally:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table))
            )


def _skip(reason: str | None) -> list[Any]:
    return [pytest.mark.skip(reason=reason)] if reason and not ALL_ADAPTERS else []


BACKENDS: dict[str, tuple[Callable[..., Any], str | None]] = {
    "dict": (_dict, None),
    "qdrant": (
        _qdrant,
        None if _installed("qdrant_client") else "qdrant-client is not installed",
    ),
    "lancedb": (
        _lancedb,
        None if _installed("lancedb") else "lancedb is not installed",
    ),
    "chroma": (
        _chroma,
        None if _installed("chromadb") else "chromadb is not installed",
    ),
    "pgvector": (
        _pgvector,
        (
            "set RECENSIO_TEST_PG_DSN to run against PostgreSQL"
            if not PG_DSN
            else None
            if _installed("psycopg")
            else "psycopg is not installed"
        ),
    ),
}


@pytest.fixture(
    params=[
        pytest.param(name, marks=_skip(reason), id=name)
        for name, (_, reason) in BACKENDS.items()
    ]
)
async def index(request, tmp_path) -> AsyncIterator[VectorStoreAdapter]:
    opener, reason = BACKENDS[request.param]
    if reason:
        pytest.fail(f"RECENSIO_TEST_ALL_ADAPTERS is set but {reason}")
    async with opener(tmp_path) as ix:
        yield ix


# -- writes ---------------------------------------------------------------------

DIM = 8


def vec(i: int) -> list[float]:
    """Distinct unit vectors: vec(i) is nearest to itself."""
    v = [0.0] * DIM
    v[i % DIM] = 1.0
    v[(i + 1) % DIM] = 0.25 * (i // DIM)
    return v


def md(segment: str, **extra: Any) -> dict[str, Any]:
    return {
        "rc_doc": "doc",
        "rc_segment": segment,
        "rc_scope": "__global__",
        "rc_valid_from": 20250101,
        "rc_valid_to": 99991231,
        **extra,
    }


async def test_upsert_is_idempotent_and_count_counts(index):
    assert await index.count() == 0
    await index.upsert(["a", "b"], [vec(0), vec(1)], ["alpha", "beta"], [md("s1")] * 2)
    assert await index.count() == 2
    await index.upsert(["a"], [vec(0)], ["alpha 2"], [md("s1")])
    assert await index.count() == 2
    hits = await index.query(vec(0), 1)
    assert [(h.id, h.text) for h in hits] == [("a", "alpha 2")]


async def test_search_ranks_nearest_first_and_keeps_ids_text_and_metadata(index):
    ids = [f"r{i}" for i in range(6)]
    await index.upsert(
        ids,
        [vec(i) for i in range(6)],
        [f"text {i}" for i in range(6)],
        [md(f"s{i}", rc_version_number=i) for i in range(6)],
    )
    for i in range(6):
        hits = await index.query(vec(i), 3)
        assert len(hits) == 3
        top = hits[0]
        assert (top.id, top.text) == (f"r{i}", f"text {i}")
        assert top.metadata["rc_segment"] == f"s{i}"
        assert top.metadata["rc_version_number"] == i
        assert top.metadata["rc_valid_to"] == 99991231
        assert hits[0].score >= hits[1].score >= hits[2].score


async def test_update_metadata_merges_and_skips_unknown_ids(index):
    await index.upsert(["a"], [vec(0)], ["alpha"], [md("s1", tag="x")])
    await index.update_metadata(["a", "missing"], [{"rc_valid_to": 20260101}] * 2)
    assert await index.count() == 1
    (hit,) = await index.query(vec(0), 5)
    assert hit.id == "a"
    assert hit.metadata["rc_valid_to"] == 20260101
    assert hit.metadata["tag"] == "x"
    assert hit.metadata["rc_segment"] == "s1"


async def test_a_record_closed_to_nothing_is_never_in_force(index):
    await index.upsert(["a", "b"], [vec(0), vec(1)], ["alpha", "beta"], [md("s1")] * 2)
    await index.update_metadata(["a"], [{"rc_valid_to": 0}])
    for day in (date(2025, 1, 1), date(2026, 6, 1), date(2099, 1, 1)):
        hits = await index.query(vec(0), 5, point_in_time(day))
        assert {h.id for h in hits} == {"b"}
    assert await index.count() == 2  # closed, not deleted


async def test_delete_and_purge_by_segment(index):
    await index.upsert(
        ["a", "b", "c", "d"],
        [vec(i) for i in range(4)],
        ["a", "b", "c", "d"],
        [md("s1"), md("s1"), md("s2"), md("s3")],
    )
    await index.delete(["d", "never-there"])
    assert await index.count() == 3
    await index.delete_where_segment(["s1", "s9"])
    assert await index.count() == 1
    assert [h.id for h in await index.query(vec(2), 5)] == ["c"]
    # empty calls are no-ops
    await index.upsert([], [], [], [])
    await index.update_metadata([], [])
    await index.delete([])
    await index.delete_where_segment([])
    assert await index.count() == 1


# -- filters --------------------------------------------------------------------

ROWS = [
    ("r0", {"n": 1, "tag": "red"}),
    ("r1", {"n": 5, "tag": "blue"}),
    ("r2", {"n": 10, "tag": "red"}),
    ("r3", {"n": 10}),
    ("r4", {"tag": "green"}),
    ("r5", {}),
]

FILTERS = [
    Cmp("n", "eq", 10),
    Cmp("n", "ne", 10),
    Cmp("n", "lt", 10),
    Cmp("n", "lte", 5),
    Cmp("n", "gt", 1),
    Cmp("n", "gte", 5),
    Cmp("n", "in", [1, 10]),
    Cmp("n", "nin", [1, 10]),
    Cmp("tag", "eq", "red"),
    Cmp("tag", "ne", "red"),
    Cmp("tag", "in", ["red", "green"]),
    Cmp("tag", "nin", ["red"]),
    Cmp("tag", "in", []),
    Cmp("tag", "nin", []),
    And((Cmp("n", "gte", 5), Cmp("tag", "eq", "red"))),
    Or((Cmp("n", "lt", 5), Cmp("tag", "eq", "green"))),
    Or((And((Cmp("n", "eq", 10), Cmp("tag", "ne", "red"))), Cmp("tag", "eq", "blue"))),
]


@pytest.mark.parametrize("f", FILTERS, ids=[repr(f) for f in FILTERS])
async def test_every_operator_agrees_with_matches(index, f):
    rows = [(rid, md(f"s{i}", **extra)) for i, (rid, extra) in enumerate(ROWS)]
    await index.upsert(
        [rid for rid, _ in rows],
        [vec(i) for i in range(len(rows))],
        [rid for rid, _ in rows],
        [m for _, m in rows],
    )
    got = {h.id for h in await index.query(vec(0), 50, f)}
    want = {rid for rid, m in rows if matches(f, m)}
    assert got == want


# -- point in time, against the ledger -------------------------------------------

BASE = date(2026, 1, 1)
DOCS = ("d0", "d1", "d2")
SCOPE = "acme"


def day(n: int) -> date:
    return BASE + timedelta(days=10 * n)


def body(rnd: random.Random, doc: str) -> str:
    lines = rnd.sample(range(6), rnd.randint(1, 4))
    return "\n".join(f"{doc} clause{i} rev{rnd.randint(0, 2)}" for i in sorted(lines))


async def random_history(seed: int, sink: MirrorSink) -> tuple[Ledger, list[str]]:
    """Documents, revisions in and out of order, scope overlays, withdrawals."""
    rnd = random.Random(seed)
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[sink])
    ids, versions, firsts = [], [], []
    for key in DOCS:
        doc, v = await ledger.create_document(
            key, key, body(rnd, key), effective_from=day(rnd.randint(0, 3))
        )
        ids.append(doc.id)
        versions.append(v.id)
        firsts.append(v)
    for _ in range(10):
        pick = rnd.randrange(len(DOCS))
        try:
            roll = rnd.random()
            if roll < 0.6:
                # overlays and backdated corrections branch from the first
                # version, as the recipes do; the rest go on the head
                first = firsts[pick]
                branch = rnd.random() < 0.4
                v = await ledger.ingest(
                    ids[pick],
                    body(rnd, DOCS[pick]),
                    effective_from=max(day(rnd.randint(0, 12)), first.effective_from),
                    scope=SCOPE if branch and rnd.random() < 0.5 else None,
                    parent=first.id if branch else None,
                    branch=branch,
                )
                if v is not None:
                    versions.append(v.id)
            elif versions:
                await ledger.withdraw(
                    rnd.choice(versions), "test", cascade=rnd.random() < 0.5
                )
        except LedgerError:
            continue  # refused (already withdrawn, live descendants, ...)
    return ledger, ids


@pytest.mark.parametrize("seed", range(8))
async def test_search_at_a_date_returns_what_resolve_says_is_in_force(index, seed):
    emb = HashingEmbedder()
    ledger, ids = await random_history(seed, MirrorSink(index, emb))
    probe = (await emb.embed(["clause"]))[0]
    k = await index.count() + 5
    for n in range(-1, 15):
        as_of = day(n) + timedelta(days=n % 3)
        for scope in (None, SCOPE):
            want = set()
            for doc_id in ids:
                res = await ledger.resolve(doc_id, as_of=as_of, scope=scope)
                if res is not None:
                    want |= {(doc_id, s.segment_id) for s in res.segments}
            where = await ledger.filter_for(as_of, scope)
            hits = await index.query(probe, k, where)
            got = {(h.metadata["rc_doc"], h.metadata["rc_segment"]) for h in hits}
            assert got == want, f"as_of={as_of} scope={scope}"
