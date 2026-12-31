import importlib.util
from datetime import date, datetime, time, timezone

import pytest

from recensio import Ledger, Lines, MemoryStore
from recensio.attest import EvidenceBundle, verify_bundle
from recensio.ledger import NotFound
from recensio.mcp import READ_TOOLS, WRITE_TOOLS, RecensioTools
from recensio.mcp.tools import ToolInputError, parse_datetime

D = date


async def manual_ledger():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "manual",
        "Operations manual",
        "Backups run nightly.\nRestore tests run monthly.",
        effective_from=D(2025, 1, 1),
    )
    v2 = await ledger.ingest(
        doc.id,
        "Backups run hourly.\nRestore tests run monthly.",
        effective_from=D(2025, 6, 1),
        note="tighter RPO",
    )
    await ledger.pin(v1.id, "audit 2025-Q1 relied on it", ref="audit-q1")
    return ledger, doc, v1, v2


# -- handlers, no MCP dependency ---------------------------------------------------


async def test_bisect_answer_over_valid_and_known_time():
    ledger, doc, v1, v2 = await manual_ledger()
    tools = RecensioTools(ledger)
    out = await tools.bisect_answer("nightly", document="manual")
    assert out["contains_at_start"] is True
    (flip,) = out["flips"]
    assert (flip["before"], flip["after"]) == ("2025-01-01", "2025-06-01")
    assert flip["contains_after"] is False
    assert flip["versions_after"][0]["note"] == "tighter RPO"
    assert [s["text"] for s in flip["added"]] == ["Backups run hourly."]

    hits = await tools.bisect_answer("hourly", query="backups", k=1)
    assert hits["flips"][0]["after"] == "2025-06-01"

    # a late correction to January, found over knowledge time
    fix = await ledger.ingest(
        doc.id,
        "Backups run every 4 hours.\nRestore tests run monthly.",
        effective_from=D(2025, 1, 1),
        parent=v1.id,
        branch=True,
        note="January was wrong",
    )
    late = await tools.bisect_answer(
        "nightly", document="manual", over="known", as_of="2025-03-01"
    )
    (flip,) = late["flips"]
    assert flip["after"] == fix.published_at.isoformat()
    assert flip["versions_after"][0]["note"] == "January was wrong"

    with pytest.raises(ToolInputError):
        await tools.bisect_answer("x")


async def test_lint_timeline_reports_findings():
    ledger, doc, v1, v2 = await manual_ledger()
    tools = RecensioTools(ledger)
    clean = await tools.lint_timeline()
    assert clean["findings"] == [] and "hint" not in clean
    assert clean["counts"] == {"error": 0, "warning": 0, "info": 0}
    assert "never_in_force" in clean["rules"]
    await ledger.ingest(
        doc.id,
        "Backups run twice a day.\nRestore tests run monthly.",
        effective_from=D(2025, 6, 1),
        parent=v1.id,
        branch=True,
    )
    await ledger.withdraw(v1.id, "wrong", cascade=True)
    out = await tools.lint_timeline(document="manual")
    assert out["document"]["key"] == "manual"
    assert out["counts"] == {"error": 1, "warning": 0, "info": 0}
    (f,) = out["findings"]
    assert f["rule"] == "pin_on_withdrawn" and f["severity"] == "error"
    assert f["versions"] == [{"id": v1.id, "number": 1}]
    assert "audit 2025-Q1" in f["message"] and f["hint"]
    only = await tools.lint_timeline(rules=["stale_draft"])
    assert only["rules"] == ["stale_draft"] and only["findings"] == []
    with pytest.raises(ValueError, match="unknown lint rule"):
        await tools.lint_timeline(rules=["nope"])


async def test_search_over_a_date_range():
    ledger, doc, v1, v2 = await manual_ledger()
    tools = RecensioTools(ledger)
    out = await tools.search(
        "backups", start_date="2025-01-01", end_date="2025-12-31", k=1
    )
    assert (out["start_date"], out["end_date"]) == ("2025-01-01", "2025-12-31")
    (lineage,) = out["lineages"]
    assert lineage["document_key"] == "manual"
    assert [
        (r["text"], r["valid_from"], r["valid_to"]) for r in lineage["records"]
    ] == [
        ("Backups run nightly.", "2025-01-01", "2025-06-01"),
        ("Backups run hourly.", "2025-06-01", None),
    ]
    # the end date is inclusive: a range ending the day v2 took effect has it
    edge = await tools.search(
        "backups", start_date="2025-05-01", end_date="2025-06-01", k=1
    )
    assert len(edge["lineages"][0]["records"]) == 2
    before = await tools.search(
        "backups", start_date="2025-05-01", end_date="2025-05-31", k=1
    )
    assert len(before["lineages"][0]["records"]) == 1
    with pytest.raises(ToolInputError, match="both"):
        await tools.search("backups", start_date="2025-01-01")
    with pytest.raises(ToolInputError, match="before"):
        await tools.search("backups", start_date="2025-02-01", end_date="2025-01-01")
    with pytest.raises(ToolInputError, match="not both"):
        await tools.search(
            "backups",
            as_of="2025-03-01",
            start_date="2025-01-01",
            end_date="2025-02-01",
        )


async def test_handlers_answer_by_date():
    ledger, doc, _, _ = await manual_ledger()
    tools = RecensioTools(ledger)
    early = await tools.search("backups", as_of="2025-03-01", k=1)
    late = await tools.search("backups", as_of="2025-07-01", k=1)
    assert early["hits"][0]["text"] == "Backups run nightly."
    assert late["hits"][0]["text"] == "Backups run hourly."
    assert late["hits"][0]["version_number"] == 2
    assert late["hits"][0]["valid_from"] == "2025-06-01"
    r = await tools.resolve_document("manual", as_of="2024-12-31")
    assert r["found"] is False
    history = await tools.document_history("manual")
    assert [v["number"] for v in history["versions"]] == [1, 2]
    assert history["pins"][0]["ref"] == "audit-q1"
    diff = await tools.diff_versions("manual", "1", "v2")
    assert [s["text"] for s in diff["added"]] == ["Backups run hourly."]
    with pytest.raises(ToolInputError):
        await tools.search("x", as_of="1 March")
    with pytest.raises(ToolInputError, match="read-only"):
        await tools.ingest("manual", "x", "2025-01-01")
    assert parse_datetime("2025-03-01", "k") == datetime.combine(
        D(2025, 3, 1), time.max, tzinfo=timezone.utc
    )


async def test_what_changed_by_effective_and_published_date():
    ledger, _, _, _ = await manual_ledger()
    tools = RecensioTools(ledger)
    out = await tools.what_changed("2025-05-01", "2025-12-31")
    assert [(c["event"], c["version"]["number"]) for c in out["changes"]] == [
        ("in_force", 2)
    ]
    assert out["changes"][0]["added_text"] == ["Backups run hourly."]
    assert out["changes"][0]["removed_text"] == ["Backups run nightly."]
    today = ledger.clock().date().isoformat()
    published = await tools.what_changed(today, today, by="published")
    assert {c["version"]["number"] for c in published["changes"]} == {1, 2}


async def test_scope_resolver_overrides_the_requested_scope():
    ledger, doc, _, _ = await manual_ledger()
    await ledger.ingest(
        doc.id,
        "Backups run every five minutes.\nRestore tests run monthly.",
        effective_from=D(2025, 6, 1),
        scope="team-a",
    )
    seen = []

    async def only_team_a(requested):
        seen.append(requested)
        return "team-a"

    tools = RecensioTools(ledger, scope_resolver=only_team_a)
    r = await tools.resolve_document("manual", as_of="2025-07-01", scope="team-b")
    assert r["scope"] == "team-a" and "five minutes" in r["text"]
    assert seen == ["team-b"]


# -- through the SDK's in-memory client ------------------------------------------------

needs_mcp = pytest.mark.skipif(
    importlib.util.find_spec("mcp") is None, reason="the mcp extra is not installed"
)


@needs_mcp
async def test_read_only_server_lists_read_tools_only():
    from mcp import Client

    from recensio.mcp import build_server

    ledger, _, _, _ = await manual_ledger()
    async with Client(build_server(ledger)) as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == set(READ_TOOLS)
        by_name = {t.name: t for t in tools}
        assert "as_of" in by_name["search"].input_schema["properties"]
        assert "date" in by_name["search"].description.lower()
        assert by_name["search"].annotations.read_only_hint is True
    async with Client(build_server(ledger, read_only=False)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert names == set(READ_TOOLS) | set(WRITE_TOOLS)


@needs_mcp
async def test_tools_over_mcp():
    from mcp import Client

    from recensio.mcp import build_server

    ledger, doc, _, v2 = await manual_ledger()
    draft = await ledger.ingest(
        doc.id,
        "Backups run hourly.\nRestore tests run weekly.",
        effective_from=D(2026, 1, 1),
        draft=True,
    )
    server = build_server(ledger, attest_key=b"host-key")
    async with Client(server) as client:
        res = await client.call_tool(
            "search", {"query": "backups", "as_of": "2025-03-01", "k": 1}
        )
        assert not res.is_error
        hit = res.structured_content["hits"][0]
        assert hit["text"] == "Backups run nightly." and hit["why"]

        res = await client.call_tool(
            "resolve_document", {"document": "manual", "as_of": "2025-07-01"}
        )
        assert res.structured_content["version"]["number"] == 2

        res = await client.call_tool("resolve_document", {"document": "nope"})
        assert res.is_error and "no document" in res.content[0].text

        res = await client.call_tool(
            "diff_versions",
            {"document": "manual", "from_version": "2", "to_version": "3"},
        )
        assert [s["text"] for s in res.structured_content["added"]] == [
            "Restore tests run weekly."
        ]

        res = await client.call_tool(
            "impact",
            {"document": "manual", "version": draft.id, "saved_queries": ["restore"]},
        )
        report = res.structured_content
        assert report["version_number"] == 3 and report["summary"]
        assert report["queries"][0]["changed"] is True

        res = await client.call_tool(
            "attest", {"query": "backups", "as_of": "2025-07-01", "subject": "t-9"}
        )
        bundle = EvidenceBundle.model_validate(res.structured_content)
        assert bundle.subject == "t-9" and bundle.signature
        checked = await verify_bundle(bundle, ledger, key=b"host-key")
        assert checked.ok, checked.problems
        assert bundle.segments[0].version_id == v2.id


@needs_mcp
async def test_write_tools_over_mcp():
    from mcp import Client

    from recensio.mcp import build_server

    ledger, _, _, _ = await manual_ledger()
    async with Client(build_server(ledger, read_only=False)) as client:
        res = await client.call_tool(
            "ingest",
            {
                "document": "runbook",
                "title": "Runbook",
                "text": "Page the on-call engineer.",
                "effective_from": "2025-01-01",
            },
        )
        assert res.structured_content["created"] is True
        res = await client.call_tool(
            "ingest",
            {
                "document": "runbook",
                "text": "Page the on-call engineer.",
                "effective_from": "2025-02-01",
            },
        )
        assert res.structured_content["unchanged"] is True
        res = await client.call_tool(
            "resolve_document", {"document": "runbook", "as_of": "2025-03-01"}
        )
        first = res.structured_content["segments"][0]["segment_id"]
        res = await client.call_tool(
            "publish_ops",
            {
                "document": "runbook",
                "ops": [
                    {"op": "edit", "segment_id": first, "text": "Page two engineers."}
                ],
                "effective_from": "2025-04-01",
            },
        )
        assert res.structured_content["version"]["number"] == 2
        res = await client.call_tool(
            "withdraw",
            {"document": "runbook", "version": "2", "reason": "entered in error"},
        )
        assert res.structured_content["withdrawn"][0]["status"] == "withdrawn"
    r = await ledger.resolve("runbook", D(2025, 5, 1))
    assert r.text == "Page the on-call engineer."


# -- opening a store: --prefix ---------------------------------------------------------

needs_sqlalchemy = pytest.mark.skipif(
    importlib.util.find_spec("sqlalchemy") is None
    or importlib.util.find_spec("aiosqlite") is None,
    reason="the sqlalchemy extra is not installed",
)


async def seed_prefixed(path, prefix):
    from recensio.store import SqlAlchemyStore

    store = SqlAlchemyStore(f"sqlite+aiosqlite:///{path}", prefix=prefix)
    await store.create_all()
    ledger = Ledger(store, segmenter=Lines())
    await ledger.create_document(
        "manual",
        "Operations manual",
        "Backups run nightly.",
        effective_from=D(2025, 1, 1),
    )
    await store.engine.dispose()


@needs_sqlalchemy
async def test_prefix_opens_an_existing_store_read_only(tmp_path):
    from recensio.mcp.__main__ import NoStore, open_ledger

    path = tmp_path / "app.sqlite"
    await seed_prefixed(path, "kb_")
    url = f"sqlite:///{path}"

    ledger = await open_ledger(url, prefix="kb_", write=False)
    r = await ledger.resolve("manual", D(2025, 3, 1))
    assert r.text == "Backups run nightly."
    with pytest.raises(Exception, match="readonly"):
        await ledger.ingest(
            r.document.id, "Backups run hourly.", effective_from=D(2025, 6, 1)
        )

    # The default prefix finds no tables, but names the prefix that has them,
    # rather than creating an empty rc_ store next to the real one.
    with pytest.raises(NoStore, match="Found prefixes: kb_"):
        await open_ledger(url, write=False)

    # Writable when asked.
    ledger = await open_ledger(url, prefix="kb_", write=True)
    v2 = await ledger.ingest(
        r.document.id, "Backups run hourly.", effective_from=D(2025, 6, 1)
    )
    assert v2.number == 2


@needs_sqlalchemy
async def test_a_fresh_store_is_created_under_the_prefix(tmp_path):
    import sqlite3

    from recensio.mcp.__main__ import open_ledger

    path = tmp_path / "new.sqlite"
    ledger = await open_ledger(f"sqlite:///{path}", prefix="kb_", write=False)
    assert await ledger.store.list_documents() == []
    tables = {
        row[0]
        for row in sqlite3.connect(path).execute(
            "select name from sqlite_master where type='table'"
        )
    }
    assert "kb_documents" in tables and "rc_documents" not in tables


def test_prefix_flag_and_env(monkeypatch):
    from recensio.mcp.__main__ import parse_args

    monkeypatch.delenv("RECENSIO_PREFIX", raising=False)
    assert parse_args([]).prefix == "rc_"
    assert parse_args(["--prefix", "kb_"]).prefix == "kb_"
    monkeypatch.setenv("RECENSIO_PREFIX", "env_")
    assert parse_args([]).prefix == "env_"
    assert parse_args(["--prefix", "kb_"]).prefix == "kb_"


needs_chromadb = pytest.mark.skipif(
    importlib.util.find_spec("chromadb") is None, reason="chromadb is not installed"
)


def test_dense_flags_and_env(monkeypatch):
    from recensio.mcp.__main__ import parse_args

    for var in ("RECENSIO_CHROMA", "RECENSIO_COLLECTION", "RECENSIO_EMBEDDER"):
        monkeypatch.delenv(var, raising=False)
    args = parse_args([])
    assert (args.chroma, args.collection, args.embedder) == (None, None, None)
    args = parse_args(
        ["--chroma", "/c", "--collection", "kb_chunks", "--embedder", "m:factory"]
    )
    assert (args.chroma, args.collection, args.embedder) == (
        "/c",
        "kb_chunks",
        "m:factory",
    )
    monkeypatch.setenv("RECENSIO_CHROMA", "/env")
    monkeypatch.setenv("RECENSIO_COLLECTION", "env_kb")
    monkeypatch.setenv("RECENSIO_EMBEDDER", "env:factory")
    args = parse_args([])
    assert (args.chroma, args.collection, args.embedder) == (
        "/env",
        "env_kb",
        "env:factory",
    )
    assert parse_args(["--collection", "kb_chunks"]).collection == "kb_chunks"


def test_dense_options_are_checked(tmp_path, monkeypatch):
    from recensio.cli import dense
    from recensio.mcp.__main__ import parse_args

    for var in ("RECENSIO_CHROMA", "RECENSIO_COLLECTION", "RECENSIO_EMBEDDER"):
        monkeypatch.delenv(var, raising=False)
    assert dense(parse_args([])) == (None, None)
    embedder, index = dense(
        parse_args(["--embedder", "recensio.retrieval.embed:HashingEmbedder"])
    )
    assert embedder.name == "hashing" and index is None
    with pytest.raises(SystemExit, match="--collection needs --chroma"):
        dense(parse_args(["--collection", "kb_chunks"]))
    with pytest.raises(SystemExit, match="--chroma needs --collection"):
        dense(parse_args(["--chroma", str(tmp_path)]))
    with pytest.raises(SystemExit, match="expected module:attribute"):
        dense(parse_args(["--embedder", "recensio.retrieval.embed"]))
    # A missing directory is refused, not created.
    missing = tmp_path / "nope"
    if importlib.util.find_spec("chromadb") is not None:
        with pytest.raises(SystemExit, match="no such directory"):
            dense(parse_args(["--chroma", str(missing), "--collection", "kb_chunks"]))
        assert not missing.exists()


@needs_chromadb
def test_dense_opens_an_existing_collection_only(tmp_path, capsys):
    import chromadb
    from chromadb.config import Settings

    from recensio.adapters.chroma import ChromaIndex
    from recensio.cli import dense
    from recensio.mcp.__main__ import parse_args

    path = str(tmp_path / "chroma")
    client = chromadb.PersistentClient(
        path=path, settings=Settings(anonymized_telemetry=False)
    )
    client.create_collection(
        "kb_chunks",
        embedding_function=None,
        metadata={"hnsw:space": "cosine", "embedder": "hashing"},
    )
    with pytest.raises(SystemExit, match="no collection 'other'.*Found: kb_chunks"):
        dense(parse_args(["--chroma", path, "--collection", "other"]))

    hashing = "recensio.retrieval.embed:HashingEmbedder"
    embedder, index = dense(
        parse_args(
            ["--chroma", path, "--collection", "kb_chunks", "--embedder", hashing]
        )
    )
    assert isinstance(index, ChromaIndex) and embedder.name == "hashing"
    assert "warning" not in capsys.readouterr().err

    client.delete_collection("kb_chunks")
    client.create_collection(
        "kb_chunks", embedding_function=None, metadata={"embedder": "bge-small"}
    )
    dense(
        parse_args(
            ["--chroma", path, "--collection", "kb_chunks", "--embedder", hashing]
        )
    )
    err = capsys.readouterr().err
    assert "filled by 'bge-small', queries use 'hashing'" in err
    dense(parse_args(["--chroma", path, "--collection", "kb_chunks"]))
    assert "pass --embedder" in capsys.readouterr().err


async def scoped_ledger():
    """Every document in a scope: drone rules, and SDK release notes."""
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await ledger.create_document(
        "part-107",
        "Small drones",
        "Night flight needs a waiver.",
        effective_from=D(2016, 8, 29),
        scope="drones",
    )
    await ledger.ingest(
        doc.id,
        "Night flight is allowed with anti-collision lights.",
        effective_from=D(2021, 4, 21),
        scope="drones",
    )
    for key, on in (("release/1.0", D(2023, 1, 5)), ("release/2.0", D(2024, 2, 1))):
        await ledger.create_document(
            key,
            f"SDK {key}",
            f"Changes in {key}.",
            effective_from=on,
            kind="release-notes",
            scope="sdk",
        )
    await ledger.create_document(
        "readme",
        "SDK readme",
        "Install the SDK.",
        effective_from=D(2023, 1, 1),
        scope="sdk",
    )
    return ledger


async def test_scope_hint_when_every_document_is_scoped():
    ledger = await scoped_ledger()
    tools = RecensioTools(ledger)
    hint = "no unscoped documents; pass scope= one of [drones, sdk]"

    # A search without a scope covers every scope; each hit names its own.
    out = await tools.search("night flight", as_of="2022-01-01")
    assert out["hits"] and "hint" not in out
    assert out["scopes_searched"] == ["drones", "sdk"]
    assert {h["scope"] for h in out["hits"]} <= {"drones", "sdk"}
    assert sum(out["hits_per_scope"].values()) == len(out["hits"])
    out = await tools.search("night flight", as_of="2022-01-01", scope="drones")
    assert out["hits"] and "hint" not in out
    out = await tools.search("no such words anywhere", as_of="2022-01-01", scope="sdk")
    assert "hint" not in out

    out = await tools.what_changed("2016-01-01", "2025-01-01")
    assert out["changes"] == [] and out["hint"] == hint
    out = await tools.what_changed("2016-01-01", "2025-01-01", scope="drones")
    assert len(out["changes"]) == 2 and "hint" not in out

    with pytest.raises(NotFound, match=r"no document 'part-107'.*pass scope="):
        await tools.resolve_document("part-107", as_of="2022-01-01")
    with pytest.raises(NotFound, match="pass scope="):
        await tools.document_history("part-107")
    r = await tools.resolve_document("part-107", as_of="2022-01-01", scope="drones")
    assert "anti-collision" in r["text"]

    # Once an unscoped document exists, an empty result is just empty.
    await ledger.create_document(
        "global", "Global", "Applies everywhere.", effective_from=D(2016, 1, 1)
    )
    out = await tools.search("night flight", as_of="2022-01-01")
    assert "hint" not in out and "scopes_searched" not in out
    with pytest.raises(NotFound) as e:
        await tools.resolve_document("part-107", as_of="2022-01-01")
    assert "pass scope=" not in str(e.value)


async def test_list_scopes_and_documents():
    ledger = await scoped_ledger()
    tools = RecensioTools(ledger)
    assert await tools.list_scopes() == {
        "scopes": [
            {"scope": "drones", "documents": 1},
            {"scope": "sdk", "documents": 3},
        ],
        "unscoped_documents": 0,
    }

    out = await tools.list_documents()
    assert out["total"] == 0 and out["documents"] == [] and "pass scope=" in out["hint"]

    out = await tools.list_documents(scope="sdk")
    assert [d["key"] for d in out["documents"]] == [
        "readme",
        "release/1.0",
        "release/2.0",
    ]
    out = await tools.list_documents(scope="sdk", kind="release-notes")
    assert [d["key"] for d in out["documents"]] == ["release/1.0", "release/2.0"]
    out = await tools.list_documents(
        scope="sdk",
        key_prefix="release/",
        effective_since="2023-06-01",
        effective_until="2024-06-01",
    )
    assert out["total"] == 1 and "hint" not in out
    (doc,) = out["documents"]
    assert doc["key"] == "release/2.0" and doc["title"] == "SDK release/2.0"
    assert doc["kind"] == "release-notes" and doc["scope"] == "sdk"
    assert doc["versions"] == 1 and doc["latest_effective_from"] == "2024-02-01"

    out = await tools.list_documents(scope="drones")
    (doc,) = out["documents"]
    assert doc["versions"] == 2 and doc["latest_effective_from"] == "2021-04-21"
    out = await tools.list_documents(scope="drones", effective_since="2021-05-01")
    assert out["total"] == 0 and "hint" not in out

    out = await tools.list_documents(scope="sdk", limit=1, offset=1)
    assert out["total"] == 3 and [d["key"] for d in out["documents"]] == ["release/1.0"]
    with pytest.raises(ToolInputError, match="before effective_since"):
        await tools.list_documents(
            effective_since="2024-01-01", effective_until="2023-01-01"
        )


async def test_a_pinned_scope_hides_the_others():
    ledger = await scoped_ledger()
    tools = RecensioTools(ledger, scope_resolver=lambda _requested: "drones")
    assert await tools.list_scopes() == {
        "scopes": [{"scope": "drones", "documents": 1}],
        "unscoped_documents": 0,
    }
    out = await tools.list_documents(scope="sdk")
    assert out["scope"] == "drones" and [d["key"] for d in out["documents"]] == [
        "part-107"
    ]
    out = await tools.search("no such words anywhere", as_of="2022-01-01")
    assert "hint" not in out


@needs_mcp
async def test_instructions_name_the_scopes():
    from mcp import Client

    from recensio.mcp import build_server
    from recensio.mcp.tools import scope_counts

    ledger = await scoped_ledger()
    counts = await scope_counts(ledger)
    assert counts == {"drones": 1, "sdk": 3}
    async with Client(build_server(ledger, scopes=counts)) as client:
        text = client.instructions
        assert "Scopes in this knowledge base: drones (1 documents), sdk (3" in text
        assert "A search without one covers every scope" in text
        res = await client.call_tool("list_scopes", {})
        assert res.structured_content["scopes"][1] == {"scope": "sdk", "documents": 3}
        res = await client.call_tool(
            "list_documents", {"scope": "sdk", "key_prefix": "release/"}
        )
        assert res.structured_content["total"] == 2
    async with Client(build_server(ledger, scopes={None: 2, "sdk": 1})) as client:
        text = client.instructions
        assert "2 unscoped documents are visible from every scope" in text
    async with Client(build_server(ledger)) as client:
        assert "Scopes in" not in client.instructions


async def test_slots_and_links_over_tools():
    from recensio import Link

    ledger = Ledger(MemoryStore(), segmenter=Lines())
    spec, s1 = await ledger.create_document(
        "spec",
        "Spec",
        "Rate limit: 100 a minute.",
        effective_from=D(2025, 1, 1),
        slots={"rate_limit": 100},
    )
    await ledger.create_document(
        "runbook",
        "Runbook",
        "Page above 100 a minute.",
        effective_from=D(2025, 1, 1),
        links=[Link(target="spec", relation="depends_on", pinned_version=s1.id)],
    )
    s2 = await ledger.ingest(
        spec.id,
        "Rate limit: 120 a minute.",
        effective_from=D(2025, 6, 1),
        slots={"rate_limit": 120},
    )
    tools = RecensioTools(ledger)
    got = await tools.get_slots("spec", as_of="2025-03-01")
    assert [(x["name"], x["value"]) for x in got["slots"]] == [("rate_limit", 100)]
    missing = await tools.get_slots("spec", names=["fee"], as_of="2025-07-01")
    assert missing["missing"] == ["fee"] and "rate_limit" in missing["hint"]
    res = await tools.resolve_document("spec", as_of="2025-07-01")
    assert res["slots"][0]["value"] == 120 and res["version"]["slots"]
    diff = await tools.diff_versions("spec", "1", "2")
    assert [
        (c["name"], c["before"]["value"], c["after"]["value"]) for c in diff["slots"]
    ] == [("rate_limit", 100, 120)]
    [hit, *_] = (await tools.search("rate limit", as_of="2025-07-01"))["hits"]
    assert hit["slot"]["value"] == 120 and "slot" in hit["why"]
    before = await tools.document_links("runbook", as_of="2025-03-01")
    assert before["links"][0]["target"] == "spec" and before["stale"] == []
    after = await tools.document_links(as_of="2025-07-01")
    assert [(x["document_key"], x["target_version_id"]) for x in after["stale"]] == [
        ("runbook", s2.id)
    ]
    spec_side = await tools.document_links("spec", as_of="2025-07-01")
    assert spec_side["backlinks"][0]["document_key"] == "runbook"
    assert len(spec_side["stale"]) == 1
