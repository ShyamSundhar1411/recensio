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
| Wrap | `ledger.wrap(retriever)` | you want the filtering (and, optionally, fusion with the ledger's exact and BM25 channels) done for you |

### What `wrap` does by default

`ledger.wrap(retriever)` keeps your retriever's own ranking and returns only
records in force, so it never does worse than filtering the store by date
yourself. Where the point-in-time filter runs is set by `pushdown`:

| `pushdown` | The filter |
|---|---|
| `"auto"` (default) | goes to the store as `where=` when its `search` accepts `where` and a translator is known; otherwise `wrap` asks for `k * oversample` candidates and drops those not in force |
| `True` | always goes to the store as `where=` (raises if `search` takes no `where`) |
| `False` | always runs afterwards |

A translator is known when you pass one, or when your retriever declares
the filter language its `where` takes:

```python
pit = ledger.wrap(my_retriever, translate="chroma")   # or recensio.filters.to_chroma

class MyRetriever:
    recensio_translate = "chroma"   # "chroma", "elasticsearch", "qdrant", "recensio" or a callable
    async def search(self, query, k, where=None): ...
```

With the filter in the store, it ranks only records in force, so superseded
copies of near-identical text never take candidate slots. If the store
raises on the filter, `"auto"` warns once and filters afterwards from then
on. Either way every hit is checked again, and a `known_at` search always
filters afterwards: the store holds each record's validity as known now,
not as known then. `pit.describe()` says which mode runs:

```python
>>> pit.describe()
{'mode': 'retriever only', 'channels': ['external'],
 'filter': 'pushdown (to_chroma; known_at searches post-filter)', 'oversample': 4}
```

### Speed: pushdown or post-filter

With pushdown, a search costs what your store's own filtered query costs:
in the [performance benchmark](performance.md), Chroma's `where` filter
took 1.9 ms at 1k records, 19 ms at 10k and 233 ms at 100k, and `wrap` adds
2 to 4 ms on top. Post-filtering (`pushdown=False`) asks the store for
`k * oversample` unfiltered hits and drops those not in force: about 3 ms
at every size, but when many superseded copies share near-identical text
they can crowd the version in force out of those candidates (on UK
legislation, pushdown ranked the right document first more often). Keep
the default when ranking matters; choose `pushdown=False` when latency at
large scale matters more, and check the difference on your data.

### When to turn fusion on

`ledger.wrap(retriever, with_ledger=True)` also fuses the ledger's exact and
BM25 channels with your retriever by reciprocal rank fusion (the default
before 0.3.0). On three benchmarks (retrieval only, rank 1 right document
and version) it helped on one and hurt on two:

- software documentation: fusion 0.573 against 0.523 for the store's date
  filter;
- UK legislation, many near-identical versions: fusion 0.706 against 0.784
  (filter-only `wrap` with pushdown: 0.796);
- news (StreamingQA): fusion 0.730 against 0.790 (filter-only `wrap`:
  0.788).

Fusion tends to help when queries name identifiers or rare terms your
embeddings miss, and to hurt when many versions share near-identical text.
Decide on your own data: build one factory per setting and compare them on
a golden set:

```bash
python -m recensio.eval run --golden golden.jsonl --pipeline mymod:filtered --out a.json
python -m recensio.eval run --golden golden.jsonl --pipeline mymod:fused --out b.json
python -m recensio.eval diff a.json b.json
```

Here `mymod:filtered` returns `ledger.wrap(store)` and `mymod:fused`
returns `ledger.wrap(store, with_ledger=True)`. `python -m recensio.eval
tune --pipeline mymod:fused ...` also accepts a wrapped retriever and shows
how far tuned fusion weights move nDCG on a held-out split, but the
`run`/`diff` comparison is what decides. See [Evaluation](evaluation.md).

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
- `IndexSink(index, embedder)`: the built-in vector index. It is a
  `MirrorSink`, so it treats removals the same way as the store sinks below.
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
