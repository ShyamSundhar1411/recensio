# Tracing with OpenTelemetry, LangSmith and Langfuse

> OpenTelemetry spans for search, resolve, writes, storage, adapters, MCP and evaluation, with OpenTelemetry semantic conventions, shown in Langfuse, LangSmith or any OTLP backend. No document text leaves the process unless you ask for it.
>
> [← Home](index.md)

`recensio.tracing` emits OpenTelemetry spans for search, resolve, writes,
storage calls, vector store adapters, MCP tool calls, FastAPI endpoints,
query parsing and evaluation runs. Langfuse and LangSmith both ingest
OpenTelemetry, so one setup serves either (or any other OTLP backend), and
Recensio's spans nest under whatever span your application has open: an
agent turn, a request, a LangGraph node.

Tracing is off until you call `tracing.instrument()`. Without the extra
installed nothing is imported and every hook is a single check. Recensio
never sets a global tracer provider: it asks the provider you pass (or the
global one) for the tracer `recensio` at the package's version. Spans that
a sampler drops cost no attribute work.

For logs, see [Logging](logging.md); log records carry the `trace_id` and
`span_id` of the span they were written in.

```bash
pip install "recensio[otel]"
pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-http
```

The `otel` extra is the OpenTelemetry API only. Your application picks the
SDK and the exporter, and Recensio's spans go wherever its other spans go.

## Setup

```python
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from recensio import tracing

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # reads OTEL_EXPORTER_OTLP_*
trace.set_tracer_provider(provider)

tracing.instrument()                     # or tracing.instrument(provider, capture_content="retrieval")
```

`instrument(tracer_provider=None, *, capture_content=None, max_chars=1000, backends=None)`
uses the global provider unless you pass one. `backends` picks whose
attributes are written (see [one backend only](#one-backend-only)). `uninstrument()` stops it, and
`enabled()` reports whether it is on.

### One ledger, its own tracing

`instrument()` configures the process. To trace one ledger only, or two
ledgers differently, give a ledger its own `Telemetry`:

```python
from recensio import Ledger, tracing

telemetry = tracing.Telemetry.create(provider, capture_content="none", backends=["otel"])
ledger = Ledger(store, telemetry=telemetry)
```

Its writes, searches, resolves, store calls and the MCP tools and FastAPI
endpoints built on it use that configuration; other ledgers keep the
process-wide one. `with tracing.use(telemetry):` does the same for a block
of your own code.

### Langfuse

Langfuse takes OTLP over HTTP (not gRPC) at `/api/public/otel`, with your
secret key as a Bearer token and the project id in a header
([Langfuse: OpenTelemetry](https://langfuse.com/integrations/native/opentelemetry)):

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="https://cloud.langfuse.com/api/public/otel"   # US: https://us.cloud.langfuse.com/api/public/otel
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer sk-lf-...,langfuse-project-id=<project-id>,x-langfuse-ingestion-version=4"
```

`x-langfuse-ingestion-version=4` makes the spans appear in real time; without
it Langfuse says they can take up to 10 minutes. A self-hosted Langfuse
(v3.22 or later) takes the same at `https://<host>/api/public/otel`; a
self-hosted v4 also accepts Basic auth with `public_key:secret_key`.

Sending only to Langfuse? Use `instrument(provider, backends=("langfuse",))`.
Langfuse copies every raw attribute into the observation's metadata, so with
the default (all backends) each passage would appear there several times.

To read traces back through the API on Langfuse v4, use
`GET /api/public/v2/observations?traceId=<id>`; the v1 `GET /api/public/traces`
is disabled on v4.

### LangSmith

LangSmith takes OTLP at `/otel` with your API key
([LangSmith: trace with OpenTelemetry](https://docs.langchain.com/langsmith/trace-with-opentelemetry)):

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT="https://api.smith.langchain.com/otel"   # EU: https://eu.api.smith.langchain.com/otel
export OTEL_EXPORTER_OTLP_HEADERS="x-api-key=<langsmith-api-key>,Langsmith-Agent-Id=<agent-id>,Langsmith-Agent-Environment=local"
```

The agent headers are optional and go together. Older setups name a
project with `Langsmith-Project=<project>` instead, which LangSmith now calls
legacy; do not send it with the agent headers. A self-hosted LangSmith takes
OTLP at `https://<host>/api/v1/otel`.

## What is captured

`capture_content` decides how much text leaves the process:

| Value | Recorded |
|---|---|
| `"none"` (default) | No query or document text anywhere: ids, dates, scores and counts. |
| `"retrieval"` | The query, and each retrieved passage cut to `max_chars`, on search spans (also as `gen_ai.retrieval.query.text`). Writes and resolve carry ids, version numbers, dates and counts only. |
| `"all"` | Also the text given to `create_document`, `ingest` and `edit`, the text a `resolve` returns, and MCP tool arguments. |

Earlier releases defaulted to `"retrieval"`; pass `capture_content="retrieval"`
(or set `RECENSIO_TRACE_CONTENT=retrieval`) to keep the passages in your
traces. The modes are also `recensio.telemetry.ContentCapture` values.

`True` means `"all"` and `False` means `"none"`. The environment variable
`RECENSIO_TRACE_CONTENT` sets the default when `instrument()` is not given
one. Document keys, entity ids from the query parser and scope names are
recorded under `"retrieval"`; use `"none"` if those are sensitive too.

## The spans

| Span | Kind | What it records |
|---|---|---|
| `recensio.search` | retriever | Input: the query. Attributes: `k`, `as_of`, `known_at`, `scope`, the channels, rounds, hits, dropped, collapsed, rerank, latency. Output: the documents (below). |
| `recensio.plan` | span | A planned search (`optimizer=` given): `optimizer`, `preset`, `fingerprint`, `profile`, the number of `decisions`, `est_ms`; output the decisions. The `recensio.search` span that follows carries the same as `plan.*` attributes. See [Optimizers](optimizers.md). |
| `recensio.channel.<name>` | span | One per channel per round (`exact`, `lexical` for BM25, `dense`, `graph`, `external`): round, depth asked for, hits, latency, and in a planned search the plan's `est_rows` and `est_ms`; output the hit ids and scores. |
| `recensio.filter` | span | The point-in-time filter, applied to each channel's list before fusion: kept, dropped, and dropped per reason (`dropped.superseded`, `dropped.not_yet_valid`, `dropped.wrong_scope`, `dropped.overlaid`, `dropped.no_provenance`); output the dropped ids with reasons and stage (`filter`: a channel returned it; `pushdown`: a filtering channel withheld it, found by an unfiltered lexical probe that runs only while tracing). |
| `recensio.fuse` | span | The fusion (`rrf`, its `k` and weights) and the fused count. |
| `recensio.dedupe` | span | Collapsing repeats: `near`, kept, collapsed (`collapsed.exact`, `collapsed.near`); output each collapsed id, the hit it went into and why. |
| `recensio.rerank` | span | When the pipeline has a reranker: the candidates it got. |
| `recensio.resolve` | span | Document, `as_of`, `known_at`, scope; the version chosen (id, number, effective date), `merged_with`, `conflict`, `compacted`, segment count. |
| `recensio.create`, `.ingest`, `.edit`, `.merge`, `.publish` | span | Document reference, scope, effective date, author; the version written (id, number, status, parents) and its ops (`ops.added`, `ops.removed`, `ops.moved`). An ingest that changes nothing has `changed = false`. |
| `recensio.query.parse` | span | Intent, confidence and its source, entity, time-expression, expansion and sub-query counts, the `as_of` found; output the time expressions (and, under `"retrieval"`, the entities, expansions and sub-queries). |
| `recensio.query.search` | retriever | `ExpandingRetriever.search`: parse and the inner searches as children; output its documents. |
| `recensio.eval.run`, `recensio.eval.query` | span | `evaluate()`: the run's recall, MRR, nDCG and hit rate; per query its recall, reciprocal rank, nDCG, hits and any error. Searches nest under their query. |
| `recensio.withdraw`, `.pin`, `.diff`, `.stats`, `.compact`, `.restore`, `.replay`, `.explain`, `.impact` | span | The ids asked about and counts of what came back (versions withdrawn, segments changed, bytes freed, change sets replayed, ...). |
| `recensio.segment`, `recensio.extract` | span | Inside a write: the segmenter or extractor's class, and how many segments or mentions it produced. |
| `recensio.embed` | embedding | An embedder call: its name, the number of texts, the vector dimensions (`gen_ai.embeddings.dimension.count`), latency. |
| `recensio.sinks` | span | One change set applied to the ledger's sinks: its kind, version id, counts, sinks that failed. |
| `recensio.store.<operation>` | store | Every call to the storage backend (any `LedgerStore`, through `TracedStore`): `db.system.name` (`memory`, `sqlite`, `postgresql`, ...), `db.operation.name`, rows returned. No ids, no text. |
| `recensio.index.<operation>` | store | A vector store adapter call (Qdrant, LanceDB, pgvector, Chroma, your own): `db.system.name`, `db.collection.name`, `db.operation.batch.size`, rows returned. |
| `execute_tool <tool>` | tool | An MCP tool call: `gen_ai.operation.name = execute_tool`, `gen_ai.tool.name`, `mcp.method.name = tools/call`. |
| `recensio.http.<endpoint>` | span | A FastAPI endpoint of `build_router` (your HTTP instrumentation, if any, makes the server span above it). |

A search's documents are
`{"documents": [{"page_content": ..., "metadata": {...}}]}`, the metadata
holding the record id, `document_key`, `document_id`, `version_number`,
`version_id`, `segment_id`, `valid_from`, `valid_to`, `scope`, `score` and
`why` (the channels that found it). `page_content` is empty under `"none"`.

The channel, fuse and filter spans are made by the same code that fills a
[`SearchTrace`](retrieval.md), so the two always agree. Pass `trace=` as
well and you get both. Tracing changes no results.

## How the backends read them

Every span carries each backend's own attributes, the OpenTelemetry
semantic conventions (`otel`), and the OpenInference ones that other tools
read:

| | Langfuse | LangSmith | OpenInference |
|---|---|---|---|
| Kind | `langfuse.observation.type`: `retriever` or `span` | `langsmith.span.kind`: `retriever` or `chain` | `openinference.span.kind`: `RETRIEVER` or `CHAIN` |
| Input | `langfuse.observation.input` (JSON) | `input.value` | `input.value`, `input.mime_type` |
| Output | `langfuse.observation.output` (JSON) | `output.value`; for a retriever also `retrieval.documents.<n>.document.content` and `.metadata` | `output.value`, `retrieval.documents.<n>.document.*` |
| Metadata | `langfuse.observation.metadata.<key>` | `langsmith.metadata.<key>` | |

The same values are also set as `recensio.<key>` for any other backend
(`generic`). The `otel` backend writes the
[OpenTelemetry semantic conventions](https://opentelemetry.io/docs/specs/semconv/):
`gen_ai.operation.name` (`retrieval`, `embeddings`, `execute_tool`),
`gen_ai.request.top_k`, `gen_ai.retrieval.documents` (ids and scores only),
`gen_ai.tool.name`, `db.system.name`, `db.operation.name`,
`db.collection.name`, `db.operation.batch.size`,
`db.response.returned_rows`, `mcp.method.name`, and `error.type` when a
span ends with an exception.
A mapping value, such as `as_of` given per date basis, is flattened to
`as_of.<basis>` keys rather than sent as one JSON string.

### One backend only

By default all five sets are written: `langfuse`, `langsmith`,
`openinference`, `generic` (`recensio.*`) and `otel`. Choose fewer with
`instrument(provider, backends=("langfuse",))`, or set
`RECENSIO_TRACE_BACKENDS=langfuse` (comma separated). LangSmith and
OpenInference share `input.value`, `output.value` and the
`retrieval.documents.*` attributes, so either one keeps them.
Errors are recorded by OpenTelemetry as the span's status and an `exception`
event, which both backends turn into an error.

## Telemetry backends

Each attribute set is a `recensio.telemetry.TelemetryBackend`:
`OTelBackend`, `GenericBackend`, `LangfuseBackend`, `LangSmithBackend` and
`OpenInferenceBackend`. Recensio's span code only reports neutral events (a
span's kind, metadata, input, output, retrieved documents, an error); a
backend spells them for one tool. To support another tool, subclass it:

```python
from recensio import tracing
from recensio.telemetry import TelemetryBackend, register_backend


class AcmeBackend(TelemetryBackend):
    name = "acme"

    def on_start(self, span, kind, name):
        span.set_attribute("acme.kind", kind.value)  # a SpanKind: retriever, tool, store, ...

    def set_metadata(self, span, key, value):
        span.set_attribute(f"acme.meta.{key}", value)

    def set_io(self, span, which, value, text, mime):
        span.set_attribute(f"acme.{which}", text)  # only what capture_content allows

    def set_documents(self, span, documents):  # optional
        span.set_attribute("acme.documents", len(documents))

    def set_error(self, span, error):  # optional
        span.set_attribute("acme.error", type(error).__name__)


tracing.instrument(provider, backends=[AcmeBackend(), "otel"])  # an instance...
register_backend(AcmeBackend)
tracing.instrument(provider, backends=["acme", "otel"])           # ...or a registered name
```

`register_backend(cls_or_instance, name=None, *, replace=False)` refuses a
name already taken unless `replace=True`; `backend_names()` lists them and
`get_backend(name)` returns one. Unknown names in `backends=` or
`RECENSIO_TRACE_BACKENDS` raise `ValueError`.

## With LangChain or LangGraph

`RecensioRetriever` already shows up in LangSmith's native LangChain tracing
as a retriever run with its documents. Choose one of:

- **Native LangChain tracing only.** Do not call `instrument()`. You get the
  retriever run with the query and documents, without the channel breakdown.
- **OpenTelemetry.** Call `instrument()` and send your application's spans
  through the same provider (for LangChain apps LangSmith documents
  `LANGSMITH_OTEL_ENABLED=true`). Recensio's spans nest under whichever
  OpenTelemetry span is current when the search runs, so open one around
  the agent step (as the example below does) if your framework's
  integration does not make its own runs current.

Calling `instrument()` while LangSmith's native tracer also records the
LangChain run gives two retriever entries for one search, in separate traces.

`RetrievalTracer` in [`recensio.eval`](evaluation.md) is the other kind of
trace: a record of every retrieval written to a sink of your own (JSONL, a
database) for offline evaluation. The two can run together.

## Try it without an account

`examples/tracing_otel.py` writes a small
ledger, searches and resolves it inside an application span, and prints each
span on one line with the console exporter:

```bash
uv run --extra otel --with opentelemetry-sdk python examples/tracing_otel.py
uv run --extra otel --with opentelemetry-sdk python examples/tracing_otel.py --full   # every attribute
```

The search prints as `recensio.search` (retriever) with its channel, fuse and
filter spans as children, the filter showing the passage dropped because its
version was not yet in force, all under the application's `agent turn`.
