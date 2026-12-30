<p align="center">
  <img src="https://shyamsundhar1411.github.io/recensio/banner.svg" alt="Recensio" width="100%">
</p>

# Recensio

A bitemporal knowledge ledger for retrieval-augmented generation (RAG).

Recensio stores each revision of a document as the segments that changed,
records when every version took effect and when it was recorded, and
retrieves the text that was in force on the date a question is about. It
works alongside an existing RAG stack: the chunker, vector store and
retriever stay as they are.

- **Documentation:** https://shyamsundhar1411.github.io/recensio/
- **Source:** https://github.com/ShyamSundhar1411/recensio
- **Changelog:** https://github.com/ShyamSundhar1411/recensio/blob/master/CHANGELOG.md

## Installation

```bash
pip install recensio
```

Python 3.11 or later. The core depends only on `pydantic`. Optional extras:

| Extra | Adds |
|---|---|
| `sqlalchemy` | SQL storage through SQLAlchemy (SQLite by default) |
| `mcp` | An MCP server for AI assistants |
| `studio` | A web console for version history and retrieval debugging |
| `fastapi` | An HTTP router |
| `langchain` | A LangChain retriever |
| `llamaindex` | A LlamaIndex retriever |
| `qdrant` | Qdrant sink, retriever and filter |
| `lancedb` | LanceDB sink, retriever and filter |
| `pgvector` | PostgreSQL + pgvector sink, retriever and filter (psycopg 3) |
| `otel` | OpenTelemetry tracing |
| `sentry` | A log sink that sends Recensio's log records to Sentry |

```bash
pip install "recensio[sqlalchemy,mcp]"
```

## Example

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore


async def main():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "refund-policy",
        "Refund policy",
        "Refunds are accepted within 30 days.\nReceipts are required.",
        effective_from=date(2025, 1, 1),
    )
    # A revision in force from 1 March 2026; only the changed line is stored.
    await ledger.ingest(
        doc.id,
        "Refunds are accepted within 14 days.\nReceipts are required.",
        effective_from=date(2026, 3, 1),
    )
    for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
        hits = await ledger.search("how many days are refunds accepted", k=1, as_of=as_of)
        print(f"{as_of}  v{hits[0].version_number}  {hits[0].text}")


asyncio.run(main())
```

```text
2026-02-28  v1  Refunds are accepted within 30 days. Receipts are required.
2026-03-02  v2  Refunds are accepted within 14 days. Receipts are required.
```

## Features

- **Point-in-time queries.** `as_of` selects the version in force on a date;
  `known_at` selects what had been recorded by a given time, so corrections
  never rewrite the past.
- **Revisions as differences.** Versions form a DAG of segment-level changes,
  with branches for backdated fixes and three-way merges.
- **Hybrid retrieval.** Exact matching, BM25, dense vectors and a versioned
  link graph, fused with reciprocal rank fusion and restricted to the
  requested date.
- **Query planner.** Rule-based, cost-based and tuned optimizers, with
  `EXPLAIN` output for every search.
- **Integrations.** Sinks, retrievers and date filters for Chroma, Qdrant,
  LanceDB and pgvector, filters for SQL and Elasticsearch, or any retriever
  wrapped; LangChain, LlamaIndex and FastAPI adapters.
- **MCP server.** Search as of a date, document resolution, history, diffs,
  change listings, impact analysis and evidence bundles as tools for AI
  assistants, read-only by default.
- **Provenance.** Each result carries its document, version, validity dates
  and the reason it was retrieved.

## Status

Alpha. The API may change between minor versions until 1.0.

## License

MIT
