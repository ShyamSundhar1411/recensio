"""Telemetry backends, the registry, semantic conventions, store and tool
spans, the privacy default, and a ledger's own Telemetry."""

import json
import subprocess
import sys
from datetime import date

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF

from recensio import Ledger, Lines, MemoryStore, tracing
from recensio.telemetry import (
    ContentCapture,
    OTelBackend,
    SpanKind,
    TelemetryBackend,
    backend_names,
    get_backend,
    register_backend,
)

D = date
TEXT = "R1 refund window is 30 days\nR2 refunds go to the original card"


def provider_and_exporter(**kw):
    exporter = InMemorySpanExporter()
    provider = TracerProvider(**kw)
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


@pytest.fixture
def spans():
    provider, exporter = provider_and_exporter()
    tracing.instrument(provider)  # the defaults: no content, every built-in
    yield exporter, provider
    tracing.uninstrument()


async def ledger_with_doc(**kw) -> Ledger:
    ledger = Ledger(MemoryStore(), segmenter=Lines(), **kw)
    await ledger.create_document(
        "refunds", "Refunds", TEXT, effective_from=D(2025, 1, 1)
    )
    return ledger


def named(exporter, name):
    return [s for s in exporter.get_finished_spans() if s.name == name]


def all_values(exporter) -> str:
    return " ".join(
        str(v) for s in exporter.get_finished_spans() for v in s.attributes.values()
    )


async def test_default_captures_no_text(spans):
    exporter, _ = spans
    assert tracing.active().content is ContentCapture.NONE
    ledger = await ledger_with_doc()
    await ledger.search("refund window", k=2)
    await ledger.resolve("refunds")
    values = all_values(exporter)
    assert "refund window" not in values and "original card" not in values
    search = named(exporter, "recensio.search")[0]
    docs = json.loads(search.attributes["output.value"])["documents"]
    assert docs and all(d["page_content"] == "" for d in docs)


async def test_semantic_conventions(spans):
    exporter, _ = spans
    ledger = await ledger_with_doc()
    exporter.clear()
    await ledger.search("refund window", k=2)
    a = named(exporter, "recensio.search")[0].attributes
    assert a["gen_ai.operation.name"] == "retrieval"
    assert a["gen_ai.request.top_k"] == 2
    docs = json.loads(a["gen_ai.retrieval.documents"])
    assert docs and set(docs[0]) == {"id", "score"}
    assert "gen_ai.retrieval.query.text" not in a  # content is opt-in
    embed = named(exporter, "recensio.embed")
    assert embed and embed[0].attributes["gen_ai.operation.name"] == "embeddings"
    assert embed[0].attributes["gen_ai.embeddings.dimension.count"] > 0


async def test_query_text_only_when_opted_in(spans):
    exporter, provider = spans
    tracing.instrument(provider, capture_content="retrieval", backends=["otel"])
    ledger = await ledger_with_doc()
    await ledger.search("refund window", k=2)
    a = named(exporter, "recensio.search")[0].attributes
    assert a["gen_ai.retrieval.query.text"] == "refund window"
    assert not any(k.startswith(("langfuse.", "recensio.", "input.")) for k in a)


async def test_store_calls_are_spans(spans):
    exporter, _ = spans
    await ledger_with_doc()
    stores = [
        s for s in exporter.get_finished_spans() if s.name.startswith("recensio.store.")
    ]
    assert stores
    add = named(exporter, "recensio.store.add_version")[0]
    assert add.attributes["db.system.name"] == "memory"
    assert add.attributes["db.operation.name"] == "add_version"
    create = named(exporter, "recensio.create")[0]
    assert add.parent.span_id == create.context.span_id


async def test_write_path_spans(spans):
    exporter, _ = spans
    ledger = await ledger_with_doc()
    seg = named(exporter, "recensio.segment")[0]
    assert seg.attributes["recensio.segments"] == 2
    v = await ledger.ingest(
        "refunds", TEXT.replace("30", "14"), effective_from=D(2026, 1, 1)
    )
    exporter.clear()
    await ledger.diff(v.parents[0], v.id)
    await ledger.withdraw(v.id, "mistake")
    await ledger.stats()
    for name in ("recensio.diff", "recensio.withdraw", "recensio.stats"):
        assert named(exporter, name), name
    assert named(exporter, "recensio.withdraw")[0].attributes["recensio.withdrawn"] == 1


async def test_errors_carry_error_type(spans):
    exporter, _ = spans
    ledger = Ledger(MemoryStore())
    with pytest.raises(Exception) as info:
        await ledger.diff("nope", "nada")
    span = named(exporter, "recensio.diff")[0]
    expected = info.type.__qualname__
    assert span.attributes["error.type"] == expected
    assert not span.status.is_ok


async def test_unsampled_spans_record_nothing():
    provider, exporter = provider_and_exporter(sampler=ALWAYS_OFF)
    tracing.instrument(provider)
    try:
        ledger = await ledger_with_doc()
        assert await ledger.search("refund", k=1)
    finally:
        tracing.uninstrument()
    assert exporter.get_finished_spans() == ()


class AcmeBackend(TelemetryBackend):
    name = "acme-test"

    def on_start(self, span, kind, name):
        span.set_attribute("acme.kind", kind.value)

    def set_metadata(self, span, key, value):
        if key == "k":
            span.set_attribute("acme.top_k", value)

    def set_io(self, span, which, value, text, mime):
        span.set_attribute(f"acme.{which}.mime", mime)

    def set_error(self, span, error):
        span.set_attribute("acme.failed", True)


async def test_a_custom_backend_by_instance_and_by_registered_name():
    provider, exporter = provider_and_exporter()
    tracing.instrument(provider, backends=[AcmeBackend()])
    try:
        ledger = await ledger_with_doc()
        exporter.clear()
        await ledger.search("refund", k=4)
        a = named(exporter, "recensio.search")[0].attributes
        assert a["acme.kind"] == "retriever" and a["acme.top_k"] == 4
        assert a["acme.output.mime"] == "application/json"
        assert not any(k.startswith(("langfuse.", "gen_ai.", "recensio.")) for k in a)

        register_backend(AcmeBackend)
        assert "acme-test" in backend_names()
        assert isinstance(get_backend("acme-test"), AcmeBackend)
        tracing.instrument(provider, backends=["acme-test", "otel"])
        exporter.clear()
        await ledger.search("refund", k=4)
        a = named(exporter, "recensio.search")[0].attributes
        assert a["acme.top_k"] == 4 and a["gen_ai.request.top_k"] == 4
    finally:
        tracing.uninstrument()


def test_registry_rules():
    with pytest.raises(ValueError):
        register_backend(OTelBackend, "otel-dup-check") and register_backend(
            AcmeBackend, "otel-dup-check"
        )
    with pytest.raises(TypeError):
        register_backend(object, "nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        get_backend("no-such-vendor")
    with pytest.raises(TypeError):
        TelemetryBackend()  # type: ignore[abstract]


def test_kinds_and_modes_are_strings():
    assert SpanKind.RETRIEVER == "retriever" and ContentCapture.ALL == "all"
    assert tracing.CONTENT_MODES == ("none", "retrieval", "all")


async def test_a_ledger_can_bring_its_own_telemetry():
    """Injected Telemetry: spans of that ledger only, global tracing left off."""
    provider, exporter = provider_and_exporter()
    own = tracing.Telemetry.create(provider, backends=["otel"])
    assert not tracing.enabled()
    ledger = await ledger_with_doc(telemetry=own)
    await ledger.search("refund", k=1)
    names = {s.name for s in exporter.get_finished_spans()}
    assert {"recensio.create", "recensio.search", "recensio.store.add_version"} <= names
    other = await ledger_with_doc()
    exporter.clear()
    await other.search("refund", k=1)
    assert exporter.get_finished_spans() == ()


async def test_mcp_tool_calls_are_execute_tool_spans(spans):
    pytest.importorskip("mcp")
    from recensio.mcp.server import _guard
    from recensio.mcp.tools import RecensioTools

    exporter, _ = spans
    ledger = await ledger_with_doc()
    tools = RecensioTools(ledger)
    exporter.clear()
    await _guard(tools.list_documents)()
    span = named(exporter, "execute_tool list_documents")[0]
    assert span.attributes["gen_ai.operation.name"] == "execute_tool"
    assert span.attributes["gen_ai.tool.name"] == "list_documents"
    assert span.attributes["mcp.method.name"] == "tools/call"


async def test_fastapi_endpoints_are_spans(spans):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from recensio.fastapi import build_router

    exporter, _ = spans
    ledger = await ledger_with_doc()
    app = FastAPI()
    app.include_router(build_router(ledger))
    exporter.clear()
    TestClient(app).get("/documents/refunds/versions")
    assert named(exporter, "recensio.http.versions")


def test_no_opentelemetry_import_until_instrumented():
    code = (
        "import sys, asyncio, datetime\n"
        "from recensio import Ledger, MemoryStore\n"
        "async def main():\n"
        "    l = Ledger(MemoryStore())\n"
        "    await l.create_document('a', 'A', 'x', effective_from=datetime.date(2025, 1, 1))\n"
        "    await l.search('x', k=1)\n"
        "asyncio.run(main())\n"
        "assert not any(m.startswith('opentelemetry') for m in sys.modules)\n"
        "print('ok')\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "ok"
