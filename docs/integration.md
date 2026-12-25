# Integrating with your RAG

> Three ways in, change sets and sinks, storage adapters and the optional HTTP and LangChain layers.
>
> [← Home](index.md)

## Use it on top of your RAG

Keep your chunker, your vector store and your retriever. Recensio versions
the chunks and mirrors them into your index with validity metadata. It then
filters what your retriever returns.

```python
from datetime import date
from recensio import ExternalChunks, Ledger, MemoryStore
from recensio.adapters.chroma import ChromaSink

ledger = Ledger(MemoryStore(), sinks=[ChromaSink(my_collection, my_embedder)])
chunks = ExternalChunks()                      # your chunker defines the units
doc, _ = await ledger.create_document("policy", "Policy", my_chunks_2025,
                                      effective_from=date(2025, 1, 1), segmenter=chunks)
await ledger.ingest(doc.id, my_chunks_2026, effective_from=date(2026, 3, 1),
                    segmenter=chunks)        # stores only what changed
pit = ledger.wrap(my_retriever)              # any `async search(query, k)`
hits = await pit.search("refund window", k=5, as_of=as_of)
for h in hits:
    print(h.text, h.version_number, h.valid_from, h.why)
```

There are three ways in, so any retriever fits:

| Level | Call | Use when |
|---|---|---|
| Push down | `await ledger.filter_for(as_of, scope)`, then `to_chroma`, `to_sql`, `to_elasticsearch` or `to_qdrant` | your index filters on metadata |
| Post-filter | `await ledger.post_filter(hits, as_of, scope)` | your retriever returns only ids or metadata |
| Wrap | `ledger.wrap(retriever)` | you want oversampling, filtering and RRF fusion with the ledger's exact and BM25 channels done for you |

If your retriever's `search` accepts a metadata filter, let `wrap` push the
point-in-time filter into the store instead of filtering afterwards:

```python
from recensio.filters import to_chroma

pit = ledger.wrap(my_retriever, pushdown=True, translate=to_chroma)
```

The store then ranks only records in force, so superseded copies of
near-identical text never take candidate slots; every hit is still checked.
Without `pushdown`, `wrap` asks for `k * oversample` candidates and drops
those not in force.

Qdrant, LanceDB and pgvector have the same sink, a retriever that takes
`where` and a filter translator; see [Integrations](integrations.md).

`examples/overlay_chroma.py` runs the whole path against an existing Chroma
collection: `uv run --with chromadb python examples/overlay_chroma.py`. Without
chromadb installed, the Chroma step is skipped and the rest still runs.

## Write side: change sets and sinks

Every publish or withdrawal emits one `ChangeSet` per affected scope. A change
set holds:

- `added`: new records;
- `updated`: pairs of record id and new `valid_to`;
- `removed`: record ids;
- graph edges: `edges_added`, `edges_updated` and `edges_removed`.

Compaction emits `purge` (the segment ids it garbage-collected), and stale
retirement emits `evict`.

The built-in sinks:

- `CallbackSink(fn)`: anything, such as a queue, a webhook or Neo4j.
- `IndexSink(index, embedder)`: the built-in vector index.
- `ChromaSink(collection, embedder=None)`: upserts records with the rc_*
  metadata and closes `rc_valid_to` on removal. It deletes only on purge and
  evict. Create the collection with `metadata={"hnsw:space": "cosine"}`, so
  scores are cosine similarity. Pass an `embedder` to supply the vectors
  yourself; Chroma then never loads an embedding model of its own.
- `QdrantSink`, `LanceDBSink` and `PgVectorSink` (extras `[qdrant]`,
  `[lancedb]`, `[pgvector]`): the same for those stores, each with an index
  and a `search(query, k, where)` retriever for `wrap`. See
  [Integrations](integrations.md).
- `SqlEdgeSink(engine, prefix="rc_")` (extra `[sqlalchemy]`): keeps the graph
  as an adjacency table, `{prefix}edges`, with validity intervals.
  `await sink.graph(as_of=..., scope=...)` loads the edges valid on a date
  into a `KnowledgeGraph` for traversal, and `count()` gives the edge count.
- `examples/neo4j_sink.py` shows a graph store fed by a `CallbackSink`.
  Recensio has no Neo4j dependency; the example only shows the shape.

Sinks are idempotent: change sets have stable ids, and upserts are keyed by
record id. `await ledger.replay(sink, since=version_id)` re-emits history, to
backfill an index or rebuild one.

**Edge schema** (to mirror into any graph store): `{id, src, relation, dst,
record_id, scope, valid_from, valid_to}`, with dates as above. The relations:

- `mentions`, `defines`, `cites`;
- `references`: a segment that defines A mentions B;
- `parent_of`: hierarchies such as chapter, heading and subheading;
- `supersedes`: an edited segment replaces the old one.

## Storage adapters

- `MemoryStore()`: for tests and notebooks.
- `SqlAlchemyStore(engine_or_url, prefix="rc_")` (extra `[sqlalchemy]`): for
  SQLite or Postgres. It keeps its tables in its own MetaData with a table
  prefix, so it sits beside any schema. Create the tables with
  `await store.create_all()`.
- Anything that implements `recensio.store.LedgerStore`.

## HTTP API (optional)

```python
from recensio.fastapi import build_router
app.include_router(build_router(ledger, prefix="/kb", auth_dependency=require_user,
                                scope_dependency=tenant_of_request))
```

The router covers documents, versions (the DAG), diff, edit ops, ingest,
merge, withdraw, publish, pin, point-in-time search, stats, compaction (a dry
run by default) and archive.

## LangChain (optional)

```python
from recensio.adapters.langchain import RecensioRetriever

retriever = RecensioRetriever(ledger=ledger, k=6, as_of=as_of, scope="tenant-a")
docs = await retriever.ainvoke("refund window")   # Documents with provenance metadata
older = await retriever.ainvoke("refund window", as_of=date(2025, 6, 1))
```

`as_of`, `known_at`, `scope` and `k` can be set per call, and each document
carries its version, validity dates and citation. A LlamaIndex retriever does
the same; see [Integrations](integrations.md).

## Customising for your project

- **Units of change**: pick a segmenter per document (`Lines`, `Paragraphs`,
  `ExternalChunks`), or write one with `split(source) -> list[Piece]`.
- **Normalisation**: `Ledger(normaliser=Normaliser(casefold=True, ...))`.
- **Entities and graph**: write your own `Pattern`s, set
  `metadata["entity"]` per document, or plug in your own extractor.
- **Record metadata**: `Ledger(record_metadata=fn)` adds fields to every
  record, such as a per-line `basis`. The fields flow into sinks and filters.
- **Fusion**: set `RRF(k, weights)`, the order of the channels and an optional
  `rerank`.
- **Storage**: implement `LedgerStore` for another database, `VectorIndex` for
  another vector store, or `ChangeSink` for anything downstream.
- **Retention**: tune the windows in `RetentionPolicy` and the limits in
  `StorageThresholds`.
