# Integrations

> Qdrant, LanceDB, pgvector, LangChain and LlamaIndex: Recensio inside the stores and frameworks you already run.
>
> [← Home](index.md)

Each integration is optional and sits behind its own extra; the core still
depends only on pydantic.

| Extra | Module | What you get |
|---|---|---|
| `recensio[qdrant]` | `recensio.adapters.qdrant` | `QdrantSink`, `QdrantIndex`, `QdrantRetriever`, `to_qdrant_filter` |
| `recensio[lancedb]` | `recensio.adapters.lancedb` | `LanceDBSink`, `LanceDBIndex`, `LanceDBRetriever`, `to_lancedb` |
| `recensio[pgvector]` | `recensio.adapters.pgvector` | `PgVectorSink`, `PgVectorIndex`, `PgVectorRetriever`, `to_pgvector` |
| `recensio[langchain]` | `recensio.adapters.langchain` | `RecensioRetriever` (a LangChain `BaseRetriever`), `to_document` |
| `recensio[llamaindex]` | `recensio.adapters.llamaindex` | `RecensioRetriever` (a LlamaIndex `BaseRetriever`), `to_node` |

## How the store adapters fit

Every store adapter has the same four parts as the Chroma one (see
[Integrating with your RAG](integration.md)).

- **A sink** (`...Sink`) mirrors ledger change sets into your store: each
  record is upserted with the `rc_*` metadata (validity dates, scope,
  version). A record that goes out of force has its `rc_valid_to` closed and
  is never deleted; only compaction (`purge`) and stale retirement (`evict`)
  delete. Sinks are idempotent, and `await ledger.replay(sink)` backfills a
  store from the whole history.
- **An index** (`...Index`) implements the `VectorIndex` port, so it can
  serve a `Dense(embedder, index=...)` channel in a Recensio pipeline. Every
  index is a `VectorStoreAdapter` (see
  [Writing your own adapter](#writing-your-own-adapter)).
- **A retriever** (`...Retriever`) has `async search(query, k, where=None)`,
  the shape `ledger.wrap` expects. `where` can be a `recensio.filters` tree
  or a filter already in the store's dialect. The retriever names its
  translator as `retriever.translate` (and its dialect as
  `retriever.where_dialect`), so pass `translate=retriever.translate` to
  `wrap(..., pushdown=True)`, and the store ranks only records in force.
- **A translator** (`to_qdrant_filter`, `to_lancedb`, `to_pgvector`) turns
  `await ledger.filter_for(as_of, scope)` into your store's filter, for
  queries you write yourself.

Sinks and retrievers need an embedder for your model: any object with
`async embed(texts) -> list[list[float]]`, or a plain function
`texts -> vectors` (sync or async). The examples use the offline
`HashingEmbedder` so they run as they are; use your real model instead.

## Writing your own adapter

Every store adapter above is built on two base classes in
`recensio.adapters.base`, so a new backend is one subclass:

- `VectorStoreAdapter` (a `Connection`): implement `_upsert`,
  `_update_metadata`, `_delete`, `_delete_where_segment`, `_search` and
  `_count`, and set `system` (its `db.system.name` on spans) and
  `translate` (a `recensio.filters` tree to your store's filter dialect).
  The base class supplies the public `upsert`, `update_metadata`,
  `delete`, `delete_where_segment`, `search_native`, `query` and `count`;
  it skips empty calls, splits writes into batches of `batch_size`, and
  puts a `recensio.index.<operation>` span and a debug log record around
  each call. `connect()`, `close()`, `ping()`, `health()` and
  `async with` cover the connection's lifecycle (they do nothing by
  default, since a client you pass in is yours to open and close).
- `MirrorSink(index, embedder)` keeps any such index in step with the
  ledger, and `StoreRetriever(index, embedder)` searches it for
  `ledger.wrap`. Both accept an `Embedder` or a plain function as the
  embedder.

```python
from recensio.adapters.base import MirrorSink, StoreRetriever, VectorStoreAdapter
from recensio.filters import matches
from recensio.retrieval.embed import cosine
from recensio.retrieval.index import IndexHit


class DictIndex(VectorStoreAdapter):
    system = "dict"
    batch_size = 500
    # recensio.filters tree -> this store's "dialect": a predicate on metadata
    translate = staticmethod(lambda f: (lambda md: matches(f, md)))

    def __init__(self):
        self.rows = {}

    async def _upsert(self, ids, vectors, texts, metadatas):
        for i, v, t, m in zip(ids, vectors, texts, metadatas):
            self.rows[i] = (list(v), t, dict(m))

    async def _update_metadata(self, ids, metadatas):
        for i, m in zip(ids, metadatas):
            if i in self.rows:
                v, t, old = self.rows[i]
                self.rows[i] = (v, t, {**old, **m})

    async def _delete(self, ids):
        for i in ids:
            self.rows.pop(i, None)

    async def _delete_where_segment(self, segment_ids):
        drop = set(segment_ids)
        self.rows = {i: r for i, r in self.rows.items() if r[2].get("rc_segment") not in drop}

    async def _search(self, vector, k, where):
        keep = where or (lambda md: True)
        hits = [IndexHit(i, cosine(vector, v), t, m) for i, (v, t, m) in self.rows.items() if keep(m)]
        return sorted(hits, key=lambda h: -h.score)[:k]

    async def _count(self):
        return len(self.rows)


index = DictIndex()
ledger.add_sink(MirrorSink(index, embedder))
retriever = StoreRetriever(index, embedder)
retriever.translate = DictIndex.translate
wrapped = ledger.wrap(retriever, pushdown=True, translate=retriever.translate)
```

`QdrantIndex`, `LanceDBIndex`, `PgVectorIndex` and `ChromaIndex` are
written exactly this way; read one of them for a store with a real client.
The typing contracts are the runtime-checkable Protocols `VectorIndex`
(what a `Dense` channel queries) and `MirrorIndex` (what a `MirrorSink`
needs), so an index that does not subclass the base still works.

## Qdrant

```bash
pip install "recensio[qdrant]"
```

```python
import asyncio
from datetime import date

from qdrant_client import QdrantClient

from recensio import HashingEmbedder, Ledger, MemoryStore
from recensio.adapters.qdrant import QdrantRetriever, QdrantSink


async def main():
    client = QdrantClient(":memory:")  # or QdrantClient(url=...), AsyncQdrantClient
    embed = HashingEmbedder()  # your embedding model
    ledger = Ledger(MemoryStore(), sinks=[QdrantSink(client, "policies", embed)])
    doc, _ = await ledger.create_document(
        "refunds", "Refunds", "Refunds within 30 days.", effective_from=date(2025, 1, 1)
    )
    await ledger.ingest(doc.id, "Refunds within 14 days.", effective_from=date(2026, 3, 1))

    retriever = QdrantRetriever(client, "policies", embed)
    pit = ledger.wrap(retriever, pushdown=True, translate=retriever.translate)
    for when in (date(2025, 6, 1), date(2026, 6, 1)):
        hit = (await pit.search("refund window", k=1, as_of=when))[0]
        print(when, hit.text, f"v{hit.version_number}")


asyncio.run(main())
# 2025-06-01 Refunds within 30 days. v1
# 2026-06-01 Refunds within 14 days. v2
```

- The collection is created on the first upsert (cosine distance, size from
  the first vector) if it does not exist.
- Qdrant point ids must be integers or UUIDs, so each record id is mapped to
  a UUID (`point_id(record_id)`) and kept in the payload as `rc_id`. The text
  is in the payload under `text_key` (default `"text"`). Pass `vector_name` for
  a collection with named vectors.
- For your own queries:
  `client.query_points(..., query_filter=to_qdrant_filter(await ledger.filter_for(as_of)))`.
  `recensio.filters.to_qdrant` gives the same filter as a JSON dict.

## LanceDB

```bash
pip install "recensio[lancedb]"
```

```python
import asyncio
from datetime import date

import lancedb

from recensio import HashingEmbedder, Ledger, MemoryStore
from recensio.adapters.lancedb import LanceDBRetriever, LanceDBSink, to_lancedb


async def main():
    db = lancedb.connect("./recensio-lancedb")
    embed = HashingEmbedder()  # your embedding model
    ledger = Ledger(MemoryStore(), sinks=[LanceDBSink(db, embed, "policies")])
    doc, _ = await ledger.create_document(
        "refunds", "Refunds", "Refunds within 30 days.", effective_from=date(2025, 1, 1)
    )
    await ledger.ingest(doc.id, "Refunds within 14 days.", effective_from=date(2026, 3, 1))

    retriever = LanceDBRetriever(db, embed, "policies")
    pit = ledger.wrap(retriever, pushdown=True, translate=to_lancedb)
    for when in (date(2025, 6, 1), date(2026, 6, 1)):
        hit = (await pit.search("refund window", k=1, as_of=when))[0]
        print(when, hit.text, f"v{hit.version_number}")
    print(to_lancedb(await ledger.filter_for(date(2026, 6, 1))))


asyncio.run(main())
# 2025-06-01 Refunds within 30 days. v1
# 2026-06-01 Refunds within 14 days. v2
# (`rc_scope` = '__global__' AND (`rc_valid_from` <= 20260601 AND `rc_valid_to` > 20260601))
```

- LanceDB tables have a fixed schema. The table is created on the first
  upsert with `id`, `text`, `vector`, one column per `rc_*` field, the
  `columns` you declare, and `rc_meta` (the rest of the record metadata, as
  JSON). Filters can only name columns, so declare the fields you filter on:
  `LanceDBSink(db, embed, "policies", columns={"basis": "string"})` for
  per-basis dates (types: `"string"`, `"int64"`, `"float64"`, `"bool"`).
- LanceDB's `where` takes SQL text. `to_lancedb` writes values as SQL
  literals, quoting strings (embedded quotes doubled) and checking the type
  of numbers and booleans; column names are backtick-quoted.
- With a connection, the table is opened afresh for each call, so a sink and
  a retriever see each other's writes.

## pgvector (PostgreSQL)

```bash
pip install "recensio[pgvector]"
```

```python
import asyncio
import os
from datetime import date

import psycopg

from recensio import HashingEmbedder, Ledger, MemoryStore
from recensio.adapters.pgvector import PgVectorRetriever, PgVectorSink, to_pgvector


async def main():
    dsn = os.environ.get("DATABASE_URL", "postgresql://localhost/postgres")
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        embed = HashingEmbedder()  # your embedding model
        ledger = Ledger(MemoryStore(), sinks=[PgVectorSink(conn, embed, "policies")])
        doc, _ = await ledger.create_document(
            "refunds", "Refunds", "Refunds within 30 days.", effective_from=date(2025, 1, 1)
        )
        await ledger.ingest(
            doc.id, "Refunds within 14 days.", effective_from=date(2026, 3, 1)
        )

        retriever = PgVectorRetriever(conn, embed, "policies")
        pit = ledger.wrap(retriever, pushdown=True, translate=to_pgvector)
        for when in (date(2025, 6, 1), date(2026, 6, 1)):
            hit = (await pit.search("refund window", k=1, as_of=when))[0]
            print(when, hit.text, f"v{hit.version_number}")
        print(to_pgvector(await ledger.filter_for(date(2026, 6, 1))))


asyncio.run(main())
# 2025-06-01 Refunds within 30 days. v1
# 2026-06-01 Refunds within 14 days. v2
# ('("rc_scope" = %s AND ("rc_valid_from" <= %s AND "rc_valid_to" > %s))', ['__global__', 20260601, 20260601])
```

- `conn` is a psycopg 3 `AsyncConnection`, an `AsyncConnectionPool`, or a
  connection string (a connection is opened per call).
- The table is created on the first upsert, together with the `vector`
  extension, if it does not exist: `id`, `text`, `embedding vector(n)`, one
  column per `rc_*` field and `metadata jsonb` for the rest. Call
  `await PgVectorIndex(conn, table).create_table(dimensions, extension=False)`
  when your role cannot create extensions. Add an HNSW or IVFFlat index on
  `embedding` (`vector_cosine_ops`) for large tables.
- `to_pgvector` returns a WHERE fragment with `%s` placeholders and its
  parameter list. Values are always bound parameters, never written into the
  SQL. `rc_*` fields map to their columns; any other field (such as `basis`)
  is read from `metadata->>key`, with the key bound too.
- Vectors are sent as pgvector text literals, so nothing beyond psycopg is
  needed.

## LangChain

```bash
pip install "recensio[langchain]"
```

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore
from recensio.adapters.langchain import RecensioRetriever


async def main():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "refunds", "Refunds", "Refunds within 30 days.", effective_from=date(2025, 1, 1)
    )
    await ledger.ingest(doc.id, "Refunds within 14 days.", effective_from=date(2026, 3, 1))

    retriever = RecensioRetriever(ledger=ledger, k=1, as_of=date(2026, 6, 1))
    (now,) = await retriever.ainvoke("refund window")
    (then,) = await retriever.ainvoke("refund window", as_of=date(2025, 6, 1))
    print(now.page_content, "|", now.metadata["citation"])
    print(then.page_content, "| valid to", then.metadata["valid_to"])


asyncio.run(main())
# Refunds within 14 days. | refunds v2, in force from 2026-03-01, segment ... chars 0-23
# Refunds within 30 days. | valid to 2026-03-01
```

- `RecensioRetriever(ledger=...)` searches the ledger's own pipeline;
  `RecensioRetriever(wrapped=ledger.wrap(your_retriever))` searches your
  store through `wrap`.
- `as_of`, `known_at`, `scope` and `k` are fields, and each can be set per
  call: `retriever.ainvoke(query, as_of=..., known_at=...)`. To set them
  through a runnable config, make them configurable:
  `retriever.configurable_fields(as_of=ConfigurableField(id="as_of"))`, then
  `config={"configurable": {"as_of": "2025-06-01"}}`.
- Each `Document` carries the provenance in `metadata`: `version_number`,
  `version_id`, `valid_from`, `valid_to`, `document_key`, `segment_id`,
  `citation`, `why`, and the `as_of` and `known_at` it answered for.

## LlamaIndex

```bash
pip install "recensio[llamaindex]"
```

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore
from recensio.adapters.llamaindex import RecensioRetriever


async def main():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "refunds", "Refunds", "Refunds within 30 days.", effective_from=date(2025, 1, 1)
    )
    await ledger.ingest(doc.id, "Refunds within 14 days.", effective_from=date(2026, 3, 1))

    retriever = RecensioRetriever(ledger, k=1, as_of=date(2026, 6, 1))
    (now,) = await retriever.aretrieve("refund window")
    (then,) = await retriever.at(as_of=date(2025, 6, 1)).aretrieve("refund window")
    print(now.node.get_content(), now.node.metadata["version_number"])
    print(then.node.get_content(), then.node.metadata["valid_to"])


asyncio.run(main())
# Refunds within 14 days. 2
# Refunds within 30 days. 2026-03-01
```

- `RecensioRetriever(ledger)` searches the ledger's own pipeline;
  `RecensioRetriever(wrapped=ledger.wrap(your_retriever))` searches your
  store through `wrap`. Use it wherever LlamaIndex takes a retriever, such as
  `RetrieverQueryEngine.from_args(retriever)`.
- LlamaIndex's `retrieve` takes only the query, so the point in time is set
  on the retriever; `retriever.at(as_of=..., known_at=..., scope=..., k=...)`
  returns a copy for another one.
- Each `NodeWithScore` has the same provenance metadata as the LangChain
  documents. The LLM sees only the `citation` from it, and none of it is
  embedded.
