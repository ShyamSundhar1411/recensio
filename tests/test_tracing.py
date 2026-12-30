"""OpenTelemetry spans: names, nesting, both backends' attributes, content capture."""

import json
import subprocess
import sys
from datetime import date

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from recensio import Ledger, Lines, MemoryStore, Pattern, RegexExtractor, tracing
from recensio.eval import GoldenQuery, LedgerRetriever, evaluate
from recensio.query import ExpandingRetriever, QueryParser
from recensio.retrieval import SearchTrace, hybrid_graph

D = date


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # Most tests read the passages; the default captures none (tested below).
    tracing.instrument(provider, capture_content="retrieval")
    yield exporter, provider
    tracing.uninstrument()


async def make_ledger() -> Ledger:
    ledger = Ledger(
        MemoryStore(),
        segmenter=Lines(),
        extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")]),
    )
    doc, _ = await ledger.create_document(
        "refunds",
        "Refunds",
        "R1 refund window is 30 days\nR2 refunds go to the original card",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "R1 refund window is 14 days\nR2 refunds go to the original card",
        effective_from=D(2026, 3, 1),
    )
    return ledger


def by_name(exporter, name):
    return [s for s in exporter.get_finished_spans() if s.name == name]


def one(exporter, name):
    found = by_name(exporter, name)
    assert len(found) == 1, (name, [s.name for s in exporter.get_finished_spans()])
    return found[0]


def every_value(exporter) -> str:
    return " ".join(
        str(v) for s in exporter.get_finished_spans() for v in s.attributes.values()
    )


async def test_search_span_tree_and_backend_attributes(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    hits = await ledger.search("refund window", k=3, as_of=D(2025, 6, 1))
    search = one(exporter, "recensio.search")
    a = search.attributes
    # Langfuse, LangSmith and OpenInference all see a retriever
    assert a["langfuse.observation.type"] == "retriever"
    assert a["langsmith.span.kind"] == "retriever"
    assert a["openinference.span.kind"] == "RETRIEVER"
    assert json.loads(a["langfuse.observation.input"]) == {"query": "refund window"}
    assert a["input.value"] == a["langfuse.observation.input"]
    assert a["recensio.k"] == 3 and a["recensio.as_of"] == "2025-06-01"
    assert a["langfuse.observation.metadata.k"] == 3
    assert a["langsmith.metadata.k"] == 3
    out = json.loads(a["langfuse.observation.output"])
    assert a["output.value"] == a["langfuse.observation.output"]
    docs = out["documents"]
    assert [d["metadata"]["id"] for d in docs] == [h.id for h in hits]
    assert "30 days" in docs[0]["page_content"]
    assert docs[0]["metadata"]["version_number"] == 1
    assert docs[0]["metadata"]["valid_from"] == "2025-01-01"
    # LangSmith's retriever document attributes
    assert a["retrieval.documents.0.document.content"] == docs[0]["page_content"]
    assert (
        json.loads(a["retrieval.documents.0.document.metadata"]) == docs[0]["metadata"]
    )

    children = [
        s
        for s in exporter.get_finished_spans()
        if s.parent is not None and s.parent.span_id == search.context.span_id
    ]
    names = {s.name for s in children}
    assert {
        "recensio.channel.exact",
        "recensio.channel.lexical",
        "recensio.channel.dense",
        "recensio.channel.graph",
        "recensio.fuse",
        "recensio.filter",
    } <= names
    lexical = by_name(exporter, "recensio.channel.lexical")[0]
    assert lexical.attributes["langsmith.span.kind"] == "chain"
    assert lexical.attributes["langfuse.observation.type"] == "span"
    assert lexical.attributes["recensio.hits"] >= 1
    assert lexical.attributes["recensio.latency_ms"] >= 0
    fuse = by_name(exporter, "recensio.fuse")[0]
    assert fuse.attributes["recensio.fusion"] == "rrf"
    assert fuse.attributes["recensio.rrf_k"] == 60


async def test_spans_nest_under_the_callers_span(spans):
    exporter, provider = spans
    ledger = await make_ledger()
    exporter.clear()
    with provider.get_tracer("app").start_as_current_span("agent turn") as app:
        await ledger.search("refund window", k=2)
    search = one(exporter, "recensio.search")
    assert search.parent.span_id == app.get_span_context().span_id
    assert search.context.trace_id == app.get_span_context().trace_id


async def test_trace_and_spans_agree(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    trace = SearchTrace()
    corpus = await ledger.corpus()
    hits = await hybrid_graph().search(
        "refund window", 3, corpus=corpus, as_of=D(2025, 6, 1), trace=trace
    )
    for rnd_index, rnd in enumerate(trace.rounds, start=1):
        for run in rnd.channels:
            span = [
                s
                for s in by_name(exporter, f"recensio.channel.{run.name}")
                if s.attributes["recensio.round"] == rnd_index
            ][0]
            assert span.attributes["recensio.hits"] == len(run.hits)
            listed = json.loads(span.attributes["output.value"])
            assert [h["id"] for h in listed] == [h.id for h in run.hits][:50]
        flt = [
            s
            for s in by_name(exporter, "recensio.filter")
            if s.attributes["recensio.round"] == rnd_index
        ][0]
        # kept by the filter: what the round kept, plus the repeats collapsed
        assert flt.attributes["recensio.kept"] == len(rnd.kept) + len(rnd.collapsed)
        assert flt.attributes["recensio.dropped"] == len(rnd.dropped)
        dropped = json.loads(flt.attributes["output.value"])["dropped"]
        assert [(d["id"], d["reason"]) for d in dropped] == [
            (d.hit.id, d.reason) for d in rnd.dropped
        ]
    assert any(r.dropped for r in trace.rounds)  # the 2026 version is dropped
    search = one(exporter, "recensio.search")
    assert search.attributes["recensio.rounds"] == len(trace.rounds)
    assert search.attributes["recensio.hits"] == len(hits)


async def test_tracing_changes_no_results(spans):
    ledger = await make_ledger()
    on = await ledger.search("refund window", k=3, as_of=D(2026, 6, 1))
    tracing.uninstrument()
    off = await ledger.search("refund window", k=3, as_of=D(2026, 6, 1))
    assert [(h.id, h.score) for h in on] == [(h.id, h.score) for h in off]


async def test_capture_none_hides_text(spans):
    exporter, provider = spans
    tracing.instrument(provider, capture_content="none")
    ledger = await make_ledger()
    await ledger.search("refund window", k=3)
    await ledger.resolve("refunds")
    QueryParser().parse("refund window in March 2025")
    values = every_value(exporter)
    assert "refund window" not in values
    assert "original card" not in values
    search = by_name(exporter, "recensio.search")[0]
    docs = json.loads(search.attributes["output.value"])["documents"]
    assert docs and all(d["page_content"] == "" for d in docs)
    assert docs[0]["metadata"]["document_key"] == "refunds"


async def test_writes_carry_versions_not_text_by_default(spans):
    exporter, provider = spans
    ledger = await make_ledger()
    create = one(exporter, "recensio.create")
    ingest = one(exporter, "recensio.ingest")
    assert create.attributes["recensio.document"] == "refunds"
    assert ingest.attributes["recensio.version.number"] == 2
    assert ingest.attributes["recensio.ops.added"] == 1
    assert ingest.attributes["recensio.ops.removed"] == 1
    assert ingest.attributes["recensio.version.effective_from"] == "2026-03-01"
    assert "30 days" not in every_value(exporter)
    assert "14 days" not in every_value(exporter)

    tracing.instrument(provider, capture_content="all")
    exporter.clear()
    draft = await ledger.ingest(
        "refunds",
        "R1 refund window is 7 days",
        effective_from=D(2027, 1, 1),
        draft=True,
    )
    await ledger.publish(draft.id)
    ingest = one(exporter, "recensio.ingest")
    assert "7 days" in ingest.attributes["langfuse.observation.input"]
    publish = one(exporter, "recensio.publish")
    assert publish.attributes["recensio.version.id"] == draft.id
    assert publish.attributes["recensio.version.status"] == "published"


async def test_resolve_span(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    await ledger.resolve("refunds", as_of=D(2025, 6, 1))
    span = one(exporter, "recensio.resolve")
    a = span.attributes
    assert a["recensio.document"] == "refunds"
    assert a["recensio.as_of"] == "2025-06-01"
    assert a["recensio.version.number"] == 1
    assert a["recensio.conflict"] is False
    out = json.loads(a["output.value"])
    assert out["version"] == 1 and "text" not in out


async def test_query_parse_and_expanding_search(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    retriever = ExpandingRetriever(
        LedgerRetriever(ledger, hybrid_graph()), QueryParser()
    )
    await retriever.search("refund window in March 2025", k=2)
    outer = one(exporter, "recensio.query.search")
    parse = one(exporter, "recensio.query.parse")
    assert parse.parent.span_id == outer.context.span_id
    assert parse.attributes["recensio.time_expressions"] == 1
    assert parse.attributes["recensio.as_of"] == "2025-03-31"
    search = by_name(exporter, "recensio.search")[0]
    assert search.parent.span_id == outer.context.span_id
    assert outer.attributes["langsmith.span.kind"] == "retriever"


async def test_eval_run_span(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    golden = [GoldenQuery(id="q1", query="refund window", as_of=D(2025, 6, 1))]
    await evaluate(golden, LedgerRetriever(ledger, hybrid_graph()), k=3, warmup=0)
    run = one(exporter, "recensio.eval.run")
    query = one(exporter, "recensio.eval.query")
    assert query.parent.span_id == run.context.span_id
    assert run.attributes["recensio.queries"] == 1
    search = one(exporter, "recensio.search")
    assert search.parent.span_id == query.context.span_id


async def test_off_until_instrumented():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    assert not tracing.enabled()
    ledger = await make_ledger()
    await ledger.search("refund window", k=2)
    assert exporter.get_finished_spans() == ()


def test_works_without_the_extra():
    """With opentelemetry not importable, everything runs; instrument() says why."""
    code = """
import asyncio, sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] == 'opentelemetry':
            raise ImportError('blocked')
sys.meta_path.insert(0, Block())
from recensio import Ledger, MemoryStore, tracing
async def main():
    ledger = Ledger(MemoryStore())
    await ledger.create_document('a', 'A', 'refund window', effective_from=__import__('datetime').date(2025, 1, 1))
    assert await ledger.search('refund', k=1)
asyncio.run(main())
try:
    tracing.instrument()
except ImportError as exc:
    assert 'recensio[otel]' in str(exc)
    print('ok')
"""
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "ok"


def test_capture_content_validation(spans):
    _, provider = spans
    with pytest.raises(ValueError):
        tracing.instrument(provider, capture_content="some")
    tracing.instrument(provider, capture_content=False)
    assert not tracing.captures("retrieval")
    tracing.instrument(provider, capture_content=True)
    assert tracing.captures("all")


async def test_langfuse_only_sends_one_copy(spans):
    exporter, provider = spans
    tracing.instrument(provider, capture_content="retrieval", backends=("langfuse",))
    ledger = await make_ledger()
    exporter.clear()
    await ledger.search("refund window", k=3, as_of=D(2025, 6, 1))
    a = one(exporter, "recensio.search").attributes
    assert a["langfuse.observation.type"] == "retriever"
    assert "langfuse.observation.output" in a
    assert a["langfuse.observation.metadata.k"] == 3
    keys = " ".join(
        k for s in exporter.get_finished_spans() for k in s.attributes.keys()
    )
    for other in ("langsmith.", "openinference.", "recensio.", "input.value"):
        assert other not in keys, other
    assert "retrieval.documents." not in keys


async def test_langsmith_only_keeps_retriever_documents(spans):
    exporter, provider = spans
    tracing.instrument(provider, capture_content="retrieval", backends=["langsmith"])
    ledger = await make_ledger()
    exporter.clear()
    await ledger.search("refund window", k=3, as_of=D(2025, 6, 1))
    a = one(exporter, "recensio.search").attributes
    assert a["langsmith.span.kind"] == "retriever"
    assert "input.value" in a and "retrieval.documents.0.document.content" in a
    assert not any(k.startswith(("langfuse.", "recensio.")) for k in a)


async def test_as_of_by_basis_is_flattened(spans):
    exporter, _ = spans
    ledger = await make_ledger()
    exporter.clear()
    await ledger.search("refund window", k=3, as_of={"effective_from": D(2025, 6, 1)})
    a = one(exporter, "recensio.search").attributes
    assert a["recensio.as_of.effective_from"] == "2025-06-01"
    assert a["langfuse.observation.metadata.as_of.effective_from"] == "2025-06-01"
    assert "recensio.as_of" not in a


def test_backends_validation(spans, monkeypatch):
    _, provider = spans
    with pytest.raises(ValueError):
        tracing.instrument(provider, backends=("datadog",))
    with pytest.raises(ValueError):
        tracing.instrument(provider, backends=())
    monkeypatch.setenv("RECENSIO_TRACE_BACKENDS", "langfuse, generic")
    tracing.instrument(provider)
    assert tracing.active().backend_names == {"langfuse", "generic"}


async def test_dedupe_span_lists_what_was_collapsed(spans):
    exporter, _ = spans
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    await ledger.create_document(
        "a",
        "A",
        "contact support\nrefund window is 14 days",
        effective_from=D(2025, 1, 1),
    )
    await ledger.create_document(
        "b", "B", "contact support\nshipping takes a week", effective_from=D(2025, 1, 1)
    )
    exporter.clear()
    trace = SearchTrace()
    corpus = await ledger.corpus()
    hits = await hybrid_graph().search(
        "contact support", 3, corpus=corpus, as_of=D(2025, 6, 1), trace=trace
    )
    rnd = trace.last
    assert len(rnd.collapsed) == 1
    span = [
        s
        for s in by_name(exporter, "recensio.dedupe")
        if s.attributes["recensio.round"] == len(trace.rounds)
    ][0]
    assert span.attributes["recensio.collapsed"] == 1
    assert span.attributes["recensio.collapsed.exact"] == 1
    assert span.attributes["recensio.kept"] == len(rnd.kept)
    listed = json.loads(span.attributes["output.value"])["collapsed"]
    assert listed == [
        {"id": c.hit.id, "into": c.into, "reason": c.reason} for c in rnd.collapsed
    ]
    assert hits[0].duplicates == [rnd.collapsed[0].hit.id]
    search = one(exporter, "recensio.search")
    assert search.attributes["recensio.collapsed"] == 1
