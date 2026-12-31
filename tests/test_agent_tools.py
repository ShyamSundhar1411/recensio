import importlib.util
import json
from datetime import date

import pytest

from recensio import Ledger, Lines, MemoryStore
from recensio.agent_tools import (
    DATE_NOTE,
    SYSTEM_PROMPT,
    AgentTools,
    UnknownTool,
    anthropic_tools,
    call,
    description,
    openai_tools,
    parameters,
    tool_names,
)
from recensio.mcp import READ_TOOLS, WRITE_TOOLS, RecensioTools
from recensio.mcp.tools import DESCRIPTIONS, INSTRUCTIONS, ToolInputError

D = date
HAS_MCP = importlib.util.find_spec("mcp") is not None


async def manual_ledger():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "manual",
        "Operations manual",
        "Backups run nightly.\nRestore tests run monthly.",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "Backups run hourly.\nRestore tests run monthly.",
        effective_from=D(2025, 6, 1),
        note="tighter RPO",
    )
    await ledger.pin(v1.id, "audit 2025-Q1 relied on it", ref="audit-q1")
    return ledger


def _check_schema(schema: dict) -> None:
    """The shape function-calling APIs accept: an object with typed
    properties, no nullable unions, required names that exist."""
    assert schema["type"] == "object"
    props = schema["properties"]
    assert set(schema.get("required", [])) <= set(props)
    for name, prop in props.items():
        assert "type" in prop or "enum" in prop, name
        assert "anyOf" not in prop, name
        assert "title" not in prop, name
        assert prop.get("description"), name
    json.dumps(schema)


# -- specs -----------------------------------------------------------------------


def test_openai_specs_cover_the_read_tools():
    specs = openai_tools()
    assert [s["function"]["name"] for s in specs] == list(READ_TOOLS)
    for s in specs:
        assert s["type"] == "function"
        fn = s["function"]
        assert fn["description"].startswith(DESCRIPTIONS[fn["name"]])
        _check_schema(fn["parameters"])
    search = next(s["function"] for s in specs if s["function"]["name"] == "search")
    assert search["parameters"]["required"] == ["query"]
    assert search["parameters"]["properties"]["k"]["default"] == 8
    assert search["parameters"]["properties"]["as_of"]["type"] == "string"
    assert DATE_NOTE in search["description"]


def test_anthropic_specs_match_the_openai_ones():
    for a, o in zip(anthropic_tools(), openai_tools()):
        assert set(a) == {"name", "description", "input_schema"}
        assert a["name"] == o["function"]["name"]
        assert a["description"] == o["function"]["description"]
        assert a["input_schema"] == o["function"]["parameters"]


def test_date_note_only_on_tools_that_take_dates():
    for name in READ_TOOLS:
        props = parameters(name)["properties"]
        dated = "as_of" in props or "known_at" in props
        assert (DATE_NOTE in description(name)) is dated, name
    assert DATE_NOTE in description("resolve_document")
    assert DATE_NOTE not in description("document_history")


def test_write_tools_only_when_not_read_only():
    assert tool_names() == READ_TOOLS
    assert tool_names(read_only=False) == READ_TOOLS + WRITE_TOOLS
    names = [s["name"] for s in anthropic_tools(read_only=False)]
    assert names[-3:] == list(WRITE_TOOLS)
    with pytest.raises(UnknownTool, match="read_only=False"):
        openai_tools(["ingest"])
    with pytest.raises(UnknownTool):
        openai_tools(["nope"])
    assert [
        s["function"]["name"] for s in openai_tools(["search", "diff_versions"])
    ] == [
        "search",
        "diff_versions",
    ]
    for s in openai_tools(read_only=False):
        _check_schema(s["function"]["parameters"])


def test_system_prompt_is_the_server_instructions():
    assert SYSTEM_PROMPT == INSTRUCTIONS
    assert "as_of" in SYSTEM_PROMPT


@pytest.mark.skipif(not HAS_MCP, reason="needs the mcp extra")
async def test_specs_match_the_mcp_server_tools():
    from mcp import Client

    from recensio.mcp import build_server

    ledger = await manual_ledger()
    async with Client(build_server(ledger, read_only=False)) as client:
        served = {t.name: t for t in (await client.list_tools()).tools}
    ours = {s["name"]: s for s in anthropic_tools(read_only=False)}
    assert set(served) == set(ours)
    for name, tool in served.items():
        schema = ours[name]["input_schema"]
        assert set(tool.input_schema["properties"]) == set(schema["properties"]), name
        assert set(tool.input_schema.get("required", [])) == set(
            schema.get("required", [])
        ), name
        assert ours[name]["description"].startswith(tool.description), name


# -- dispatcher ----------------------------------------------------------------------


async def test_call_round_trips_every_read_tool():
    ledger = await manual_ledger()
    direct = RecensioTools(ledger)
    calls = {
        "search": {"query": "backups", "as_of": "2025-03-01", "k": 1},
        "list_scopes": {},
        "list_documents": {"key_prefix": "man"},
        "resolve_document": {"document": "manual", "as_of": "2025-07-01"},
        "get_slots": {"document": "manual", "as_of": "2025-07-01"},
        "document_links": {"document": "manual", "as_of": "2025-07-01"},
        "document_history": {"document": "manual"},
        "diff_versions": {"document": "manual", "from_version": 1, "to_version": "v2"},
        "what_changed": {"since_date": "2025-05-01", "until_date": "2025-12-31"},
        "bisect_answer": {"document": "manual", "contains": "backups"},
        "lint_timeline": {"document": "manual"},
        "impact": {"document": "manual", "version": 2},
        "attest": {"query": "backups", "as_of": "2025-07-01", "k": 1},
    }
    assert set(calls) == set(READ_TOOLS)
    for name, args in calls.items():
        out = await call(ledger, name, args)
        assert "error" not in out, (name, out)
        assert json.loads(json.dumps(out)) == out, name
        if name in ("impact", "attest"):  # carry creation times
            continue
        want = {
            k: str(v) if isinstance(v, int) and k.endswith("version") else v
            for k, v in args.items()
        }
        assert out == await getattr(direct, name)(**want), name
    hit = (await call(ledger, "search", calls["search"]))["hits"][0]
    assert hit["text"] == "Backups run nightly."
    later = await call(ledger, "resolve_document", calls["resolve_document"])
    assert later["version"]["number"] == 2
    diff = await call(ledger, "diff_versions", calls["diff_versions"])
    assert [s["text"] for s in diff["added"]] == ["Backups run hourly."]


async def test_call_takes_the_models_json_string():
    ledger = await manual_ledger()
    tools = AgentTools(ledger, names=["search", "resolve_document"])
    assert [s["function"]["name"] for s in tools.openai()] == [
        "search",
        "resolve_document",
    ]
    out = await tools.call(
        "search", '{"query": "backups", "as_of": "2025-07-01", "k": 1}'
    )
    assert out["hits"][0]["text"] == "Backups run hourly."
    assert (await tools.call("list_scopes", {}))["error"].startswith("UnknownTool")


async def test_errors_come_back_as_messages_or_raise():
    ledger = await manual_ledger()
    out = await call(ledger, "nope", {})
    assert out == {"error": out["error"]}
    assert out["error"].startswith("UnknownTool: unknown tool 'nope'")
    with pytest.raises(UnknownTool):
        await call(ledger, "nope", {}, raise_errors=True)
    bad_date = await call(ledger, "search", {"query": "x", "as_of": "1 March"})
    assert bad_date["error"].startswith("ToolInputError: as_of")
    missing = await call(ledger, "resolve_document", {"as_of": "2025-01-01"})
    assert (
        missing["error"] == "ToolInputError: resolve_document: document: Field required"
    )
    too_many = await call(ledger, "search", {"query": "x", "k": 99})
    assert too_many["error"].startswith("ToolInputError: search: k:")
    assert (await call(ledger, "search", "{not json"))["error"].startswith(
        "ToolInputError: arguments are not valid JSON"
    )
    assert (await call(ledger, "search", "[1]"))["error"].startswith("ToolInputError")
    unknown_doc = await call(ledger, "document_history", {"document": "missing"})
    assert unknown_doc["error"].startswith("NotFound")
    with pytest.raises(ToolInputError):
        await call(ledger, "search", {"query": "x", "as_of": "soon"}, raise_errors=True)


async def test_write_tools_need_read_only_false():
    ledger = await manual_ledger()
    refused = await call(
        ledger,
        "ingest",
        {"document": "manual", "text": "x", "effective_from": "2026-01-01"},
    )
    assert "read_only=False" in refused["error"]
    out = await call(
        ledger,
        "ingest",
        {
            "document": "manual",
            "text": "Backups run every minute.",
            "effective_from": "2026-01-01",
        },
        read_only=False,
    )
    assert out["version"]["number"] == 3
