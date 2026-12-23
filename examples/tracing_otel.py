"""Recensio's OpenTelemetry spans, printed to the console (no network).

    uv run --extra otel --with opentelemetry-sdk python examples/tracing_otel.py
    uv run --extra otel --with opentelemetry-sdk python examples/tracing_otel.py --full

A small ledger is written (create, a revision), then searched and resolved
inside an "agent turn" span of the application's own, so the Recensio spans
appear as its children. By default each span is printed on one line with its
`recensio.*` attributes; `--full` prints the console exporter's JSON, with every
attribute Langfuse and LangSmith read. Swap the console exporter for an OTLP
exporter to send the same spans to either (see docs/tracing.md).
"""

import asyncio
import sys
from datetime import date

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

from recensio import Ledger, Lines, MemoryStore, tracing


def short(span_id: int) -> str:
    return f"{span_id:016x}"[-6:]


def one_line(span: ReadableSpan) -> str:
    """name, LangSmith run type, duration, span id, parent id, recensio.* attributes."""
    a = span.attributes or {}
    ms = ((span.end_time or 0) - (span.start_time or 0)) / 1e6
    own = {k[len("recensio.") :]: v for k, v in a.items() if k.startswith("recensio.")}
    parent = short(span.parent.span_id) if span.parent else "-"
    kind = a.get("langsmith.span.kind", "")
    ids = f"{short(span.context.span_id)} <- {parent}"
    return f"{span.name:<25} {kind:<9} {ms:6.2f} ms  {ids}  {own}\n"


async def main(full: bool) -> None:
    exporter = (
        ConsoleSpanExporter() if full else ConsoleSpanExporter(formatter=one_line)
    )
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    tracing.instrument()  # the global provider; capture_content="retrieval"

    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await ledger.create_document(
        "travel-policy",
        "Travel policy",
        "Economy class for flights under 6 hours.\nHotels up to 150 per night.",
        effective_from=date(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "Economy class for flights under 6 hours.\nHotels up to 180 per night.",
        effective_from=date(2026, 1, 1),
    )

    tracer = trace.get_tracer("my-agent")
    with tracer.start_as_current_span("agent turn"):
        hits = await ledger.search("hotel per night", k=2, as_of=date(2025, 6, 1))
        await ledger.resolve("travel-policy", as_of=date(2026, 2, 1))
    print(f"\nanswer pinned to v{hits[0].version_number}: {hits[0].text}")


if __name__ == "__main__":
    asyncio.run(main("--full" in sys.argv))
