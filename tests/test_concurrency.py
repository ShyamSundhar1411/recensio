"""Concurrent writers and readers on the SQL store, SQLite and Postgres.

Writers revise one shared document and one document each, in separate
processes (each with its own engine and Ledger) and as tasks on one Ledger.
Skip with `-m "not concurrency"`.
"""

import asyncio
import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta

import pytest

pytest.importorskip("aiosqlite")

from ledger_integrity import (  # noqa: E402
    D0,
    backend_params,
    check_readable,
    check_storage,
    drop_tables,
    new_prefix,
    open_ledger,
    paragraphs,
    reader,
    text_of,
    url_for,
    writer,
)

from recensio import DocumentExists  # noqa: E402

pytestmark = pytest.mark.concurrency

WRITERS = 4
REVISIONS = 10


@pytest.fixture(params=backend_params())
async def db(request, tmp_path):
    url, prefix = url_for(request.param, tmp_path), new_prefix()
    store, ledger = await open_ledger(url, prefix, create=True)
    yield url, prefix, store, ledger
    await store.engine.dispose()
    if request.param == "postgres":
        await drop_tables(url, prefix)


async def _seed(ledger, keys):
    for key in keys:
        await ledger.create_document(
            key, key, text_of(paragraphs("init")), effective_from=D0
        )


async def _check_document(ledger, key, committed):
    """Versions of `key` are exactly the committed ones, one line, a day apart."""
    versions = await ledger.versions(key)
    assert [v.number for v in versions] == list(range(1, len(committed) + 2))
    by_id = {v.id: v for v in versions}
    assert set(by_id) - {versions[0].id} == {vid for vid, _ in committed}
    for prev, v in zip(versions, versions[1:]):
        assert v.parents == [prev.id]  # one line: no lost update, no fork
        assert v.effective_from == prev.effective_from + timedelta(days=1)
        assert v.published_at > prev.published_at
    for vid, tag in committed:  # every committed write reads back whole
        texts = [s.text for s in await ledger.materialise(vid)]
        assert texts == paragraphs(tag)
    for i, v in enumerate(versions):
        # valid time: each version is in force for exactly its own day
        res = await ledger.resolve(key, as_of=v.effective_from)
        assert res.version.id == v.id
        if i:
            prev = versions[i - 1]
            # transaction time: just before v was published, prev was the head
            res = await ledger.resolve(
                key,
                as_of=D0 + timedelta(days=10_000),
                known_at=v.published_at - timedelta(microseconds=1),
            )
            assert res.version.id == prev.id
        res = await ledger.resolve(
            key, as_of=D0 + timedelta(days=10_000), known_at=v.published_at
        )
        assert res.version.id == v.id


async def test_tasks_on_one_ledger_never_fork_a_document(db):
    url, prefix, store, ledger = db
    from ledger_integrity import _revise

    await _seed(ledger, ["shared"])
    stats = {"head_conflicts": 0, "locked": 0}

    async def task(w):
        out = []
        for s in range(REVISIONS):
            tag = f"T{w}S{s}"
            v = await _revise(ledger, "shared", tag, stats)
            out.append((v.id, tag))
        return out

    results = await asyncio.gather(*(task(w) for w in range(WRITERS)))
    committed = [c for r in results for c in r]
    assert len(committed) == WRITERS * REVISIONS
    await _check_document(ledger, "shared", committed)
    assert await check_storage(store) == []
    assert await check_readable(ledger) == []


async def test_processes_revising_shared_and_own_documents(db):
    url, prefix, store, ledger = db
    own = [f"own{w}" for w in range(WRITERS)]
    await _seed(ledger, ["shared", *own])
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(WRITERS + 1, mp_context=ctx) as pool:
        loop = asyncio.get_running_loop()
        writers = [
            loop.run_in_executor(
                pool, writer, url, prefix, "shared", own[w], w, REVISIONS, w
            )
            for w in range(WRITERS)
        ]
        read = loop.run_in_executor(pool, reader, url, prefix, "shared", 4.0)
        results = await asyncio.gather(*writers)
        reads, read_problems = await read
    committed: dict[str, list] = {}
    for done, _ in results:
        for key, vid, _number, tag in done:
            committed.setdefault(key, []).append((vid, tag))
    assert len(committed["shared"]) == WRITERS * REVISIONS
    retried = {k: sum(r[1][k] for r in results) for k in ("head_conflicts", "locked")}
    sys.stdout.write(  # summary, shown with -s
        f"\n{url.split(':')[0]}: retried {retried}, {reads} reads\n"
    )
    for key in ["shared", *own]:
        await _check_document(ledger, key, committed[key])
    assert reads > 0 and read_problems == []
    assert await check_storage(store) == []
    assert await check_readable(ledger) == []


def _create(url, prefix, key):
    async def go():
        store, ledger = await open_ledger(url, prefix)
        try:
            await ledger.create_document(
                key, key, text_of(paragraphs(key)), effective_from=D0
            )
            return "created"
        except DocumentExists:
            return "exists"
        finally:
            await store.engine.dispose()

    return asyncio.run(go())


async def test_one_create_wins_a_key_across_processes(db):
    url, prefix, store, ledger = db
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(WRITERS, mp_context=ctx) as pool:
        loop = asyncio.get_running_loop()
        outcomes = await asyncio.gather(
            *(
                loop.run_in_executor(pool, _create, url, prefix, f"k{i % 3}")
                for i in range(WRITERS * 3)
            )
        )
    assert sorted(outcomes).count("created") == 3
    docs = await store.list_documents()
    assert sorted(d.key for d in docs) == ["k0", "k1", "k2"]
    assert await check_storage(store) == []


async def test_one_create_wins_a_key_across_tasks(db):
    url, prefix, store, ledger = db

    async def create():
        try:
            await ledger.create_document(
                "same", "same", text_of(paragraphs("same")), effective_from=D0
            )
            return "created"
        except DocumentExists:
            return "exists"

    outcomes = await asyncio.gather(*(create() for _ in range(WRITERS)))
    assert outcomes.count("created") == 1
    assert [d.key for d in await store.list_documents()] == ["same"]
    assert await check_storage(store) == []


def _create_many(url, prefix, wid, n):
    """Create n documents that share most of their text with other writers'."""

    async def go():
        store, ledger = await open_ledger(url, prefix)
        try:
            for j in range(n):
                paras = paragraphs("boilerplate", 5) + [f"writer {wid} document {j}"]
                await ledger.create_document(
                    f"p{wid}-{j}", "p", text_of(paras), effective_from=D0
                )
        finally:
            await store.engine.dispose()
        return n

    return asyncio.run(go())


async def test_processes_adding_the_same_segments(db):
    url, prefix, store, ledger = db
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(WRITERS, mp_context=ctx) as pool:
        loop = asyncio.get_running_loop()
        created = await asyncio.gather(
            *(
                loop.run_in_executor(pool, _create_many, url, prefix, w, 15)
                for w in range(WRITERS)
            )
        )
    assert sum(created) == WRITERS * 15
    assert len(await store.list_documents()) == WRITERS * 15
    assert await check_storage(store) == []
    assert await check_readable(ledger) == []
