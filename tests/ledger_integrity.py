"""Shared helpers for the concurrency and crash-safety tests.

`check_storage` reads a SqlAlchemyStore's tables directly and lists every
broken invariant; `check_readable` materialises versions through the ledger
and checks attest/verify. Postgres runs only when RECENSIO_TEST_PG_URL is a
SQLAlchemy async URL, e.g. postgresql+psycopg://user:pw@localhost:55432/db.
"""

import asyncio
import os
import random
import time
import uuid
from collections import defaultdict
from datetime import date, timedelta

import pytest

PG_URL = os.environ.get("RECENSIO_TEST_PG_URL")
D0 = date(2020, 1, 1)


def backend_params():
    return [
        pytest.param("sqlite", id="sqlite"),
        pytest.param(
            "postgres",
            id="postgres",
            marks=pytest.mark.skipif(
                not PG_URL, reason="RECENSIO_TEST_PG_URL is not set"
            ),
        ),
    ]


def url_for(backend: str, tmp_path) -> str:
    if backend == "sqlite":
        return f"sqlite+aiosqlite:///{tmp_path / 'ledger.sqlite'}"
    return PG_URL


def new_prefix() -> str:
    return f"t{uuid.uuid4().hex[:8]}_"


async def open_ledger(url: str, prefix: str, create: bool = False):
    from recensio import Ledger
    from recensio.store.sqlalchemy import SqlAlchemyStore

    store = SqlAlchemyStore(url, prefix=prefix)
    if create:
        await store.create_all()
    return store, Ledger(store)


async def drop_tables(url: str, prefix: str) -> None:
    from recensio.store.sqlalchemy import SqlAlchemyStore

    store = SqlAlchemyStore(url, prefix=prefix)
    async with store.engine.begin() as conn:
        await conn.run_sync(store.metadata.drop_all)
    await store.engine.dispose()


def paragraphs(tag: str, n: int = 6) -> list[str]:
    """n paragraphs that all carry `tag`, so a reader can tell versions apart."""
    return [f"{tag} paragraph {i} of {n}" for i in range(n)]


def text_of(paras: list[str]) -> str:
    return "\n\n".join(paras)


# -- invariants ------------------------------------------------------------------


async def check_storage(store) -> list[str]:
    """Every broken storage invariant, as a sentence. Empty when all hold."""
    from sqlalchemy import select

    problems: list[str] = []
    async with store.engine.connect() as conn:
        docs = {r[0] for r in (await conn.execute(select(store.documents.c.id)))}
        versions = (
            await conn.execute(
                select(
                    store.versions.c.id,
                    store.versions.c.document_id,
                    store.versions.c.number,
                    store.versions.c.payload,
                )
            )
        ).all()
        ops = (
            await conn.execute(
                select(store.ops.c.version_id, store.ops.c.kind, store.ops.c.segment_id)
            )
        ).all()
        segments = {r[0] for r in (await conn.execute(select(store.segments.c.id)))}
        snaps = (
            await conn.execute(
                select(store.snapshots.c.version_id, store.snapshots.c.state)
            )
        ).all()
    vids = {v[0] for v in versions}
    by_doc: dict[str, list] = defaultdict(list)
    for vid, did, number, payload in versions:
        if did not in docs:
            problems.append(f"version {vid} belongs to no document")
        by_doc[did].append((number, vid, payload))
    for did in docs - set(by_doc):
        problems.append(f"document {did} has no version")
    for did, rows in by_doc.items():
        rows.sort(key=lambda r: r[0])
        numbers = [r[0] for r in rows]
        if numbers != list(range(1, len(rows) + 1)):
            problems.append(f"document {did}: version numbers {numbers}")
        own = {r[1]: r for r in rows}
        published = []
        for number, vid, p in rows:
            for parent in p["parents"]:
                if parent not in own:
                    problems.append(f"version {vid}: parent {parent} not in document")
                elif own[parent][0] >= number:
                    problems.append(f"version {vid}: parent numbered after it")
                elif own[parent][2]["effective_from"] > p["effective_from"]:
                    problems.append(f"version {vid}: in force before its parent")
            if p["published_at"]:
                published.append((number, p["published_at"]))
        stamps = [t for _, t in published]
        if any(a >= b for a, b in zip(stamps, stamps[1:])):
            problems.append(
                f"document {did}: transaction times not increasing with number"
            )
    referenced = set()
    for vid, kind, sid in ops:
        if vid not in vids:
            problems.append(f"op of missing version {vid}")
        if kind == "add" and sid not in segments:
            problems.append(f"op adds missing segment {sid}")
        referenced.add(sid)
    import json

    for vid, state in snaps:
        if vid not in vids:
            problems.append(f"snapshot of missing version {vid}")
        referenced.update(p[0] for p in json.loads(state))
    for sid in segments - referenced:
        problems.append(f"orphan segment {sid}")
    return problems


async def check_readable(
    ledger, version_ids=None, document_ids=None, key: str = "test-key"
) -> list[str]:
    """Materialise versions, attest and verify each document's head, and
    verify the hash chain."""
    from recensio.attest import attest, verify_bundle

    problems: list[str] = []
    if version_ids is None:
        version_ids = [v.id for v in await ledger.store.list_all_versions()]
    for vid in version_ids:
        try:
            views = await ledger.materialise(vid)
        except Exception as e:  # noqa: BLE001 - report, don't stop
            problems.append(f"version {vid} does not materialise: {e!r}")
            continue
        if any(not s.text for s in views):
            problems.append(f"version {vid} has a segment with no text")
    for doc in await ledger.store.list_documents():
        if document_ids is not None and doc.id not in document_ids:
            continue
        res = await ledger.resolve(doc.id, as_of=date(2100, 1, 1))
        bundle = await attest(res, ledger, key=key)
        check = await verify_bundle(bundle.to_json(), ledger, key=key)
        if not check.ok:
            problems.append(f"document {doc.key}: verify failed {check.problems}")
    chain = await ledger.verify_chain()
    problems += [f"hash chain: {b.kind.value}: {b.detail}" for b in chain.breaks]
    return problems


# -- writers and readers, run in their own processes -------------------------------


def writer(url: str, prefix: str, shared: str, own: str, wid: int, n: int, seed: int):
    return asyncio.run(_writer(url, prefix, shared, own, wid, n, seed))


async def _revise(ledger, doc_key: str, tag: str, stats: dict):
    """Revise `doc_key` on top of its head, one day after it; retry on a race."""
    from sqlalchemy.exc import OperationalError

    from recensio import HeadConflict

    while True:
        try:
            head = await ledger.head(doc_key)
            v = await ledger.ingest(
                doc_key,
                text_of(paragraphs(tag)),
                parent=head.id,
                effective_from=head.effective_from + timedelta(days=1),
            )
            return v
        except HeadConflict:
            stats["head_conflicts"] += 1
        except OperationalError as e:  # SQLite: database is locked
            stats["locked"] += 1
            stats.setdefault("locked_messages", set()).add(str(e.orig))
        await asyncio.sleep(random.uniform(0, 0.005))


async def _writer(url, prefix, shared, own, wid, n, seed):
    random.seed(seed)
    store, ledger = await open_ledger(url, prefix)
    stats = {"head_conflicts": 0, "locked": 0}
    done = []
    try:
        for s in range(n):
            for key in (shared, own):
                tag = f"W{wid}S{s}{key}"
                v = await _revise(ledger, key, tag, stats)
                done.append((key, v.id, v.number, tag))
    finally:
        await store.engine.dispose()
    stats.pop("locked_messages", None)
    return done, stats


def reader(url: str, prefix: str, key: str, seconds: float):
    return asyncio.run(_reader(url, prefix, key, seconds))


async def _reader(url, prefix, key, seconds):
    """Resolve `key` over and over; every read must be one whole version."""
    store, ledger = await open_ledger(url, prefix)
    reads, problems, last = 0, [], 0
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            res = await ledger.resolve(key, as_of=date(2100, 1, 1))
            tags = {s.text.split(" ")[0] for s in res.segments}
            if len(tags) != 1 or len(res.segments) != 6:
                problems.append(f"v{res.version.number} mixes {sorted(tags)}")
            if res.version.number < last:
                problems.append(f"went back from v{last} to v{res.version.number}")
            last = res.version.number
            reads += 1
    finally:
        await store.engine.dispose()
    return reads, problems
