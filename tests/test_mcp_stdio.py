"""End to end: `python -m recensio.mcp` as a subprocess, driven over stdio by
the official MCP client SDK (ClientSession over stdio_client), the way an
assistant's MCP client talks to it."""

import importlib.util
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import date

import pytest

from recensio import Ledger, Lines
from recensio.attest import EvidenceBundle, verify_bundle
from recensio.mcp import READ_TOOLS, WRITE_TOOLS

pytestmark = pytest.mark.skipif(
    any(
        importlib.util.find_spec(m) is None for m in ("mcp", "sqlalchemy", "aiosqlite")
    ),
    reason="needs the mcp and sqlalchemy extras",
)

D = date
KEY = "test-signing-key"


async def seed(path, prefix="rc_"):
    """A refund policy revised on 1 Sep 2025, plus a team overlay."""
    from recensio.store import SqlAlchemyStore

    store = SqlAlchemyStore(f"sqlite+aiosqlite:///{path}", prefix=prefix)
    await store.create_all()
    ledger = Ledger(store, segmenter=Lines())
    doc, _ = await ledger.create_document(
        "refunds",
        "Refund policy",
        "Refunds are accepted within 30 days of purchase.\n"
        "Refunds go back to the original payment method.",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "Refunds are accepted within 14 days of purchase.\n"
        "Refunds go back to the original payment method.",
        effective_from=D(2025, 9, 1),
        note="shorter window",
    )
    await ledger.ingest(
        doc.id,
        "Refunds are accepted within 60 days of purchase.\n"
        "Refunds go back to the original payment method.",
        effective_from=D(2025, 9, 1),
        scope="team-a",
    )
    await store.engine.dispose()


@asynccontextmanager
async def mcp_server(*args, env=None, errlog=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "recensio.mcp", *args],
        env={**os.environ, **(env or {})},
    )
    with open(os.devnull, "w") if errlog is None else errlog as err:  # noqa: SIM115
        async with stdio_client(params, errlog=err) as (read, write):
            async with ClientSession(read, write) as session:
                yield session


@pytest.fixture
async def store(tmp_path):
    path = tmp_path / "kb.sqlite"
    await seed(path)
    return f"sqlite:///{path}"


async def test_initialize_and_read_only_tools(store):
    async with mcp_server("--store", store) as session:
        init = await session.initialize()
        assert init.server_info.name == "recensio"
        assert "as_of" in (init.instructions or "")
        tools = (await session.list_tools()).tools
        assert {t.name for t in tools} == set(READ_TOOLS)
        for t in tools:
            assert t.annotations.read_only_hint is True
            assert t.description
            assert t.input_schema["properties"] or t.name == "list_scopes"


async def test_write_tools_appear_with_write(store):
    async with mcp_server("--store", store, "--write", "--name", "kb") as session:
        init = await session.initialize()
        assert init.server_info.name == "kb"
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools) == set(READ_TOOLS) | set(WRITE_TOOLS)
        assert tools["withdraw"].annotations.destructive_hint is True
        assert tools["ingest"].annotations.read_only_hint is False
        assert not tools["ingest"].annotations.destructive_hint


async def test_read_tools_answer_by_date(store):
    async with mcp_server("--store", store) as session:
        await session.initialize()

        res = await session.call_tool(
            "search", {"query": "refund window days", "as_of": "2025-08-10", "k": 1}
        )
        assert not res.is_error
        hit = res.structured_content["hits"][0]
        assert hit["text"] == "Refunds are accepted within 30 days of purchase."
        assert hit["version_number"] == 1
        assert hit["valid_from"] == "2025-01-01"
        assert hit["valid_to"] == "2025-09-01"

        res = await session.call_tool(
            "search", {"query": "refund window days", "as_of": "2025-10-01", "k": 1}
        )
        hit = res.structured_content["hits"][0]
        assert "14 days" in hit["text"] and hit["version_number"] == 2

        res = await session.call_tool(
            "resolve_document", {"document": "refunds", "as_of": "2025-08-10"}
        )
        out = res.structured_content
        assert out["found"] is True and out["version"]["number"] == 1
        assert "30 days" in out["text"]

        res = await session.call_tool("document_history", {"document": "refunds"})
        versions = res.structured_content["versions"]
        assert [v["number"] for v in versions] == [1, 2]
        assert versions[1]["effective_from"] == "2025-09-01"

        res = await session.call_tool(
            "diff_versions",
            {"document": "refunds", "from_version": "1", "to_version": "v2"},
        )
        diff = res.structured_content
        assert [s["text"] for s in diff["added"]] == [
            "Refunds are accepted within 14 days of purchase."
        ]
        assert [s["text"] for s in diff["removed"]] == [
            "Refunds are accepted within 30 days of purchase."
        ]

        res = await session.call_tool(
            "what_changed", {"since_date": "2025-08-01", "until_date": "2025-09-30"}
        )
        changes = res.structured_content["changes"]
        assert [(c["event"], c["version"]["number"]) for c in changes] == [
            ("in_force", 2)
        ]


async def test_attest_signs_with_the_key_from_the_environment(store):
    async with mcp_server(
        "--store",
        store,
        "--key-env",
        "RECENSIO_TEST_KEY",
        env={"RECENSIO_TEST_KEY": KEY},
    ) as session:
        await session.initialize()
        res = await session.call_tool(
            "attest",
            {"query": "refund window", "as_of": "2025-08-10", "subject": "case-17"},
        )
        assert not res.is_error
    bundle = EvidenceBundle.model_validate(res.structured_content)
    assert bundle.subject == "case-17" and bundle.signature
    assert bundle.as_of == D(2025, 8, 10)

    from recensio.mcp.__main__ import open_ledger

    ledger = await open_ledger(store, write=False)
    checked = await verify_bundle(bundle, ledger, key=KEY.encode())
    assert checked.ok, checked.problems
    wrong = await verify_bundle(bundle, ledger, key=b"another key")
    assert not wrong.ok

    # A key variable that is not set stops the server rather than signing nothing.
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "recensio.mcp",
            "--store",
            store,
            "--key-env",
            "NO_SUCH_KEY_VAR",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode != 0 and "NO_SUCH_KEY_VAR" in done.stderr


async def test_scope_is_pinned(store):
    async with mcp_server("--store", store, "--scope", "team-a") as session:
        await session.initialize()
        res = await session.call_tool(
            "resolve_document",
            {"document": "refunds", "as_of": "2025-10-01", "scope": "team-b"},
        )
        out = res.structured_content
        assert out["scope"] == "team-a" and "60 days" in out["text"]
    async with mcp_server("--store", store) as session:
        await session.initialize()
        res = await session.call_tool(
            "resolve_document", {"document": "refunds", "as_of": "2025-10-01"}
        )
        assert "14 days" in res.structured_content["text"]


async def test_errors_come_back_as_tool_errors(store):
    async with mcp_server("--store", store) as session:
        await session.initialize()
        res = await session.call_tool("search", {"query": "refund", "as_of": "10 Aug"})
        assert res.is_error
        assert "expected YYYY-MM-DD" in res.content[0].text

        res = await session.call_tool("resolve_document", {"document": "nope"})
        assert res.is_error and "no document" in res.content[0].text

        # Write tools do not exist without --write; the store is unchanged.
        res = await session.call_tool(
            "ingest",
            {"document": "refunds", "text": "x", "effective_from": "2026-01-01"},
        )
        assert res.is_error
        assert "ingest" in res.content[0].text

        res = await session.call_tool("document_history", {"document": "refunds"})
        assert len(res.structured_content["versions"]) == 2


async def test_prefix_over_stdio(tmp_path):
    path = tmp_path / "app.sqlite"
    await seed(path, prefix="kb_")
    url = f"sqlite:///{path}"
    async with mcp_server("--store", url, env={"RECENSIO_PREFIX": "kb_"}) as session:
        await session.initialize()
        res = await session.call_tool(
            "resolve_document", {"document": "refunds", "as_of": "2025-08-10"}
        )
        assert "30 days" in res.structured_content["text"]
    async with mcp_server("--store", url, "--prefix", "kb_") as session:
        await session.initialize()
        res = await session.call_tool("document_history", {"document": "refunds"})
        assert len(res.structured_content["versions"]) == 2

    # The wrong prefix stops the server with a hint, before any protocol traffic.
    done = subprocess.run(
        [sys.executable, "-m", "recensio.mcp", "--store", url],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        env={k: v for k, v in os.environ.items() if k != "RECENSIO_PREFIX"},
    )
    assert done.returncode != 0
    assert "Found prefixes: kb_" in done.stderr
    assert done.stdout == ""


HASHING = "recensio.retrieval.embed:HashingEmbedder"


@pytest.mark.skipif(
    importlib.util.find_spec("chromadb") is None, reason="chromadb is not installed"
)
async def test_chroma_is_the_dense_channel(tmp_path):
    import chromadb
    from chromadb.config import Settings

    from recensio import HashingEmbedder
    from recensio.adapters.chroma import ChromaSink
    from recensio.mcp.__main__ import open_ledger

    path = tmp_path / "kb.sqlite"
    await seed(path)
    url = f"sqlite:///{path}"
    chroma = str(tmp_path / "chroma")
    client = chromadb.PersistentClient(
        path=chroma, settings=Settings(anonymized_telemetry=False)
    )
    collection = client.create_collection(
        "kb_chunks",
        embedding_function=None,
        metadata={"hnsw:space": "cosine", "embedder": "hashing"},
    )
    ledger = await open_ledger(url, write=False)
    assert await ledger.replay(ChromaSink(collection, HashingEmbedder())) > 0
    await ledger.store.engine.dispose()
    # A passage only the collection holds, valid from 2025-01-01 to 2025-06-01:
    # if it comes back, the dense channel read Chroma, filtered by date.
    marker = "Chroma only: exchanges need a receipt."
    collection.upsert(
        ids=["chroma-only"],
        documents=[marker],
        embeddings=(await HashingEmbedder().embed([marker])),
        metadatas=[
            {
                "rc_doc": "outside",
                "rc_doc_key": "outside",
                "rc_segment": "outside-1",
                "rc_scope": "__global__",
                "rc_valid_from": 20250101,
                "rc_valid_to": 20250601,
                "rc_version": "outside-v1",
                "rc_version_number": 1,
            }
        ],
    )
    args = ["--store", url, "--chroma", chroma, "--collection", "kb_chunks"]
    log = tmp_path / "stderr.txt"
    with open(log, "w") as err:
        async with mcp_server(*args, "--embedder", HASHING, errlog=err) as session:
            await session.initialize()
            res = await session.call_tool(
                "search",
                {"query": "exchanges need a receipt", "as_of": "2025-03-01"},
            )
            hits = res.structured_content["hits"]
            assert hits[0]["text"] == marker and "dense" in hits[0]["why"]
            res = await session.call_tool(
                "search",
                {"query": "exchanges need a receipt", "as_of": "2025-08-10"},
            )
            texts = [h["text"] for h in res.structured_content["hits"]]
            assert marker not in texts

            # Ledger passages come back from Chroma by date, with provenance.
            for on, days, number in (("2025-08-10", 30, 1), ("2025-10-01", 14, 2)):
                res = await session.call_tool(
                    "search", {"query": "refund window", "as_of": on}
                )
                dense = [
                    h for h in res.structured_content["hits"] if "dense" in h["why"]
                ]
                assert dense
                refund = [h for h in dense if "days" in h["text"]]
                assert [h["version_number"] for h in refund] == [number]
                assert f"{days} days" in refund[0]["text"]
                assert all("60 days" not in h["text"] for h in dense)
    assert "dense channel: Chroma collection 'kb_chunks' (" in log.read_text()
    # With --write (and an embedder), new versions reach the collection.
    before = collection.count()
    async with mcp_server(*args, "--embedder", HASHING, "--write") as session:
        await session.initialize()
        res = await session.call_tool(
            "ingest",
            {
                "document": "refunds",
                "text": "Refunds are accepted within 7 days of purchase.\n"
                "Refunds go back to the original payment method.",
                "effective_from": "2026-01-01",
            },
        )
        assert not res.is_error
        res = await session.call_tool(
            "search", {"query": "refund window", "as_of": "2026-02-01"}
        )
        dense = [h for h in res.structured_content["hits"] if "dense" in h["why"]]
        assert any("7 days" in h["text"] for h in dense)
    assert collection.count() > before

    # The checks run before the server speaks: a missing collection stops it.
    done = subprocess.run(
        [sys.executable, "-m", "recensio.mcp", "--store", url]
        + ["--chroma", chroma, "--collection", "nope"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode != 0 and "no collection 'nope'" in done.stderr


async def test_scopes_in_the_instructions(tmp_path):
    from recensio.store import SqlAlchemyStore

    path = tmp_path / "scoped.sqlite"
    store = SqlAlchemyStore(f"sqlite+aiosqlite:///{path}")
    await store.create_all()
    ledger = Ledger(store, segmenter=Lines())
    for key, scope in (("a1", "team-a"), ("a2", "team-a"), ("b1", "team-b")):
        await ledger.create_document(
            key, key, f"Text of {key}.", effective_from=D(2025, 1, 1), scope=scope
        )
    await store.engine.dispose()
    url = f"sqlite:///{path}"
    async with mcp_server("--store", url) as session:
        init = await session.initialize()
        assert (
            "Scopes in this knowledge base: team-a (2 documents), "
            "team-b (1 documents)." in init.instructions
        )
        res = await session.call_tool(
            "search", {"query": "text", "as_of": "2025-06-01"}
        )
        out = res.structured_content
        assert out["scopes_searched"] == ["team-a", "team-b"]
        assert {h["scope"] for h in out["hits"]} == {"team-a", "team-b"}
        assert "hint" not in out
        res = await session.call_tool("what_changed", {"since_date": "2024-01-01"})
        out = res.structured_content
        assert (
            out["hint"] == "no unscoped documents; pass scope= one of [team-a, team-b]"
        )
    async with mcp_server("--store", url, "--scope", "team-b") as session:
        init = await session.initialize()
        assert "team-b (1 documents)" in init.instructions
        assert "team-a" not in init.instructions
        res = await session.call_tool("list_scopes", {})
        assert res.structured_content["scopes"] == [{"scope": "team-b", "documents": 1}]
