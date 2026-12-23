import importlib.util
from datetime import date, datetime, time, timezone

import pytest

from recensio import Ledger, Lines, MemoryStore
from recensio.attest import EvidenceBundle, verify_bundle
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
