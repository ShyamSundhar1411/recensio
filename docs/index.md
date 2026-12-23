# Recensio

![Recensio: a temporal knowledge base for AI agents](assets/banner.svg)

**Recensio is a temporal knowledge base for AI agents.** Every document keeps
its full history as a chain of small changes, and any question can be asked
**as of any date**:

- what it said then;
- what changed since;
- what applies next;
- what was known at the time;
- which version an answer relied on.

It runs on top of the RAG you already have.

**Time is settled before the agent sees anything.** Instead of a mix of old and
new versions, superseded text and corrections it has to untangle, the agent
receives only what was valid at the requested time, from one consistent
snapshot, each passage tagged with its version and why it was found. It gets
less context, all of it grounded, and nothing to reconcile.

## Install

```bash
pip install recensio                              # core: depends only on pydantic
pip install "recensio[sqlalchemy,mcp]"            # SQL storage, MCP server
pip install chromadb                              # only if you use the Chroma adapter
```

## Sixty seconds

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore


async def main():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "refund-policy", "Refund policy",
        "Refunds are accepted within 30 days.\nReceipts are required.",
        effective_from=date(2025, 1, 1),
    )
    # a revision from 1 Mar 2026: only the changed line is stored
    await ledger.ingest(
        doc.id,
        "Refunds are accepted within 14 days.\nReceipts are required.",
        effective_from=date(2026, 3, 1),
    )
    # the same question, asked as of two dates
    for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
        hits = await ledger.search("how many days are refunds accepted", k=1, as_of=as_of)
        print(f"{as_of}  v{hits[0].version_number}  {hits[0].text}")


asyncio.run(main())
```

```text
2026-02-28  v1  Refunds are accepted within 30 days. Receipts are required.
2026-03-02  v2  Refunds are accepted within 14 days. Receipts are required.
```

## Where to next

| Guide | What's inside |
|---|---|
| [Concepts](concepts.md) | Documents, segments, versions, the DAG, resolution, the metadata schema |
| [Integrating with your RAG](integration.md) | Filter, post-filter or wrap; change sets and sinks; stores; HTTP; LangChain |
| [Retrieval](retrieval.md) | Channels, fusion, presets, entities and the graph |
| [Storage growth](storage.md) | Snapshots, pins, compaction, archive, tiers, stats |
| [For agents](agents.md) | Impact analysis, evidence bundles, the MCP server |
| [API reference](reference/ledger.md) | Generated from the code's docstrings |
| [Development](development.md) | Tests, tooling, releases |
