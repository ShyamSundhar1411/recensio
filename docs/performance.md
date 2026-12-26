# Performance

> What Recensio adds to a search, how fast it ingests, and how both scale.
>
> [← Home](index.md)

## In short

Measured on an Apple M5 laptop with 1k, 10k and 100k records in Chroma (k=10,
medians):

- **`wrap` with post-filtering adds about 2 ms** to a Chroma query, and that
  stays flat from 1k to 100k records (+1.65, +1.96 and +1.73 ms). Its p95 is
  12 to 20 ms: when filtering leaves fewer than k hits, the pipeline asks the
  store again with twice the depth.
- **`wrap` with pushdown costs what Chroma's own `where` filter costs.** A
  filtered Chroma query takes 1.9, 19 and 233 ms at 1k, 10k and 100k records,
  against 0.6 to 1.2 ms without a filter. Recensio's share on top of the same
  filtered query (40 results) is 1.8 ms at 1k, 2.4 ms at 10k and 4.4 ms at
  100k records.
- **With `known_at`, pushdown post-filters** (since 0.2.4), so it costs the
  same as post-filtering: +1.6 to +1.9 ms.
- **Fusion with the ledger's channels adds 4 ms at 1k, 17 ms at 10k and
  126 ms at 100k records.** Most of it is the point-in-time mask over every
  record (see [Known costs](#known-costs)).
- **`Ledger.search`** takes 22 ms at 1k, 199 ms at 10k and 1.6 s at 100k
  records. Its default dense channel is an exact in-memory search in pure
  Python, meant for tens of thousands of records. Above that, give it your
  vector store as the dense index.
- **Ingestion**: 13k to 20k versions a second into `MemoryStore` (0.05 ms
  median a version), and about 410 to 430 a second into SQLite (2.3 ms
  median). The median write time stays the same as the ledger grows to 41k
  versions. `MemoryStore` throughput still falls from 20k to 13k a second,
  because creating a document scans all documents (see
  [Known costs](#known-costs)). Mirroring
  into a persistent Chroma collection through `ChromaSink` runs at 271, 218
  and 146 records a second, so Chroma's writes, not the ledger, limit
  ingestion with a sink.

0.3.0 fixes one problem the benchmark found. On 0.2.4, `Ledger.search`,
`wrap` and `post_filter` rebuilt the corpus and its indexes on every call. A
fused `wrap` search took 276 ms at 10k records, and now takes 18 ms.
`Ledger.search` took 937 ms, and now takes 199 ms.

## Method

`benchmarks/perf/run.py` generates a seeded synthetic corpus and measures it:

```bash
OMP_NUM_THREADS=3 nice -n 15 uv run --all-extras --with chromadb \
    python benchmarks/perf/run.py --sizes 1000 10000 100000
```

- **Corpus.** N documents with 4 versions each. A first version has 6
  paragraphs of 50 to 110 words (from a Zipf-weighted vocabulary of 6,000
  words). Each later version replaces one or two paragraphs or appends one.
  First effective dates are spread over 2015 to 2021, and later versions come
  60 to 540 days apart. One document in ten gets a backdated correction: a
  branch from a version that is not the head, recorded after everything
  else, effective between that version and the next. A size is a target
  number of records (a segment over one validity interval, which is what
  goes into Chroma); the actual counts are in the tables.
- **Embeddings.** Chroma gets Recensio's `HashingEmbedder` vectors (hashed
  bag of words, 512 dimensions), and every query vector is computed before
  timing starts. The numbers measure Recensio and Chroma, not an embedding
  model. Add your model's query latency to every row.
- **Chroma.** A persistent collection (cosine space) in a temporary
  directory, filled by `ledger.replay(ChromaSink(collection, embedder))`, the
  same change sets a live sink receives. The host retriever is a plain
  `collection.query`.
- **Queries.** 7 words from a random paragraph of a random version (one
  dropped), with a random `as_of` date from 2015 to 2026. The `known_at`
  rows use a moment after the documents and before the corrections. Each
  row gets 30 warm-up queries, then 300 timed ones, and the median and p95
  are reported. The Chroma and `wrap` rows run on each query in turn, in a
  rotating order, so background load on the machine falls on all of them
  alike. `Ledger.search` rows stop after 60 seconds, and its first search is
  timed on its own.
- **Modes.** Every option is passed explicitly:
  - post-filter: `wrap(r, with_ledger=False, pushdown=False)`;
  - pushdown: `wrap(r, with_ledger=False, pushdown=True, translate=to_chroma)`;
  - fusion: `wrap(r, with_ledger=True, pushdown=False)`.

  All three use `oversample=4`, so they ask the store for 40 candidates.
  That is why the table also has Chroma rows with 40 results.
- **Ingestion.** The same writes go into a `Ledger(MemoryStore())` and a
  `Ledger(SqlAlchemyStore("sqlite+aiosqlite:///..."))`, with no sinks. Each
  version (`create_document`, `ingest`, and the corrections) is timed. The
  Chroma sink rate is the time spent in `ChromaSink.apply`.
- **Memory.** Each size runs in its own process and reports
  `ru_maxrss`.

Results go to `benchmarks/perf/results/results.json`, with the machine,
package versions and git commit. `results.md` is generated from that file
(`--report-only` regenerates it). `baseline-v0.2.4.*` is the same benchmark
on 0.2.4, before the fix.

## Machine

Apple M5 (10 cores), 16 GB RAM, macOS (Darwin 27.2.0, arm64), Python 3.12.13,
chromadb 1.5.9, pydantic 2.14.4, SQLAlchemy 2.1.10, aiosqlite 0.22.1, numpy
2.5.5. Recensio at `c0169c6` (0.2.4 plus the corpus caching fix). The
benchmark ran under `nice -n 15` with `OMP_NUM_THREADS=3` on a laptop doing
other work, so expect some noise in the p95 column.

## Results

### Corpus

| Target | Documents | Versions | Records | Chroma rows | RSS after ledger ingest (MB) | Peak RSS (MB) |
|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 101 | 414 | 978 | 978 | 47.30 | 307 |
| 10,000 | 1,010 | 4,141 | 9,881 | 9,881 | 92.50 | 927 |
| 100,000 | 10,101 | 41,414 | 98,769 | 98,769 | 550 | 3,019 |

RSS after ledger ingest: the process with the plan and the in-memory ledger. Peak RSS adds in-process Chroma and the benchmark's own table of precomputed vectors (Python lists), so it overstates what Recensio needs.

### Search latency, median / p95 (ms)

| Method | 978 records | 9,881 records | 98,769 records |
|---|---:|---:|---:|
| Chroma, no filter | 0.62 / 0.72 | 0.91 / 1.30 | 1.15 / 1.45 |
| Chroma, `where` date filter | 1.92 / 2.21 | 19.37 / 24.65 | 233 / 259 |
| Chroma, no filter, 40 results | 1.08 / 1.20 | 1.45 / 1.90 | 1.64 / 1.89 |
| Chroma, `where` date filter, 40 results | 2.37 / 2.68 | 19.29 / 25.44 | 233 / 257 |
| wrap: post-filter | 2.27 / 16.57 | 2.87 / 12.03 | 2.88 / 20.26 |
| wrap: pushdown | 4.19 / 4.70 | 21.70 / 28.07 | 237 / 258 |
| wrap: fusion | 4.75 / 10.79 | 17.66 / 22.75 | 127 / 146 |
| wrap: post-filter, + known_at | 2.21 / 16.66 | 2.70 / 11.75 | 2.64 / 18.48 |
| wrap: pushdown, + known_at | 2.24 / 16.21 | 2.82 / 11.49 | 2.79 / 19.42 |
| wrap: fusion, + known_at | 4.66 / 10.72 | 17.45 / 22.39 | 124 / 143 |
| Ledger.search | 22.11 / 26.84 | 199 / 260 | 1,607 / 2,166 |
| Ledger.search, + known_at | 24.20 / 28.42 | 189 / 248 | 1,591 / 2,184 |

### Added to a search: median over the raw Chroma query (ms)

| Method | 978 records | 9,881 records | 98,769 records |
|---|---:|---:|---:|
| Chroma, `where` date filter | +1.30 | +18.46 | +232.08 |
| Chroma, no filter, 40 results | +0.46 | +0.54 | +0.49 |
| Chroma, `where` date filter, 40 results | +1.75 | +18.38 | +231.87 |
| wrap: post-filter | +1.65 | +1.96 | +1.73 |
| wrap: pushdown | +3.57 | +20.79 | +236.30 |
| wrap: fusion | +4.13 | +16.74 | +126.23 |
| wrap: post-filter, + known_at | +1.59 | +1.79 | +1.49 |
| wrap: pushdown, + known_at | +1.62 | +1.91 | +1.65 |
| wrap: fusion, + known_at | +4.04 | +16.54 | +123.23 |

### Ingestion

| Records | Memory: versions/s | Memory: median / p95 ms | SQLite: versions/s | SQLite: median / p95 ms | Chroma sink: records/s | Chroma sink: change sets/s |
|---:|---:|---:|---:|---:|---:|---:|
| 978 | 20,446 | 0.05 / 0.06 | 414 | 2.37 / 2.81 | 271 | 115 |
| 9,881 | 17,280 | 0.05 / 0.07 | 409 | 2.30 / 3.13 | 218 | 91.40 |
| 98,769 | 13,313 | 0.05 / 0.20 | 428 | 2.29 / 2.54 | 146 | 61.40 |

### Corpus build

Every write starts a new epoch and clears the cached records, so the first
search after a write (or with a new `known_at`) pays the cold build. Searches
at the same epoch reuse the corpus.

| Records | Retrieval windows | Rebuild, records cached (ms) | Cold build: after a write or a new known_at (ms) | First Ledger.search (ms) |
|---:|---:|---:|---:|---:|
| 978 | 978 | 0.26 | 5.00 | 95.60 |
| 9,881 | 9,881 | 3.05 | 56.50 | 1,018 |
| 98,769 | 98,769 | 42.64 | 3,626 | 11,462 |

### Before the fix (0.2.4)

The same benchmark on 0.2.4, at 1k and 10k records. In this run the rows were
timed one after another, not taken in turn. Median / p95, ms:

| Method | 978 records | 9,881 records |
|---|---:|---:|
| wrap: post-filter | 2.43 / 16.64 | 5.61 / 13.15 |
| wrap: pushdown | 4.43 / 5.00 | 24.57 / 27.57 |
| wrap: fusion | 26.15 / 43.20 | 276 / 453 |
| Ledger.search | 49.49 / 71.45 | 937 / 1,477 |

## Known costs

These costs were measured but are not fixed yet:

- **The point-in-time mask.** The ledger's exact and BM25 channels (fusion
  and `Ledger.search`) check every record against the date filter. The mask
  is cached by validity bucket (the interval between two dates where any
  record starts or ends). With thousands of documents, each with its own
  revision dates, most query dates fall into a bucket not seen before, so
  most searches rebuild the mask. The cost grows with the record count: it is
  most of fusion's +17 ms at 10k and +126 ms at 100k records. A profile at
  10k records puts most of fusion's time in `filters.matches` and
  `Record.flat`, called once per record.
- **The dense channel of `Ledger.search`.** By default it is a
  `BruteForceIndex`: exact cosine over every record in pure Python, built on
  the first search of each epoch (11.5 s at 100k records, which includes
  hashing every text). Pass your vector store as the index (for example
  `hybrid_graph(embedder, ChromaIndex(collection))`) above tens of
  thousands of records.
- **Rebuilding after a write.** A write clears the cached records of every
  document, not just the one it changed. The next search rebuilds them all:
  56 ms at 10k and 3.6 s at 100k records. A workload that writes and
  searches in turn pays that on each search after a write.
- **Chroma's metadata filter.** A filtered Chroma query is 20 times slower
  than an unfiltered one at 10k records and 200 times slower at 100k on this
  setup. Pushdown inherits that cost, and buys ranking quality with it (see
  0.2.3 in the changelog). Post-filtering stays at about 2 ms.
- **`MemoryStore.find_document`** scans every document, so
  `create_document` slows down as documents accumulate. The scan does not
  show in the median, but it is likely what raises the p95 at 100k records
  (0.20 ms, against 0.06 ms at 1k). `SqlAlchemyStore` uses an index.

## Not measured

- **1M records.** The Chroma backfill alone took 679 s at 100k records, and
  it slows down as the collection grows. Peak RSS was 3 GB at 100k records.
  1M records would take hours on this laptop and more memory than it has, so
  the benchmark skips it.
- **A real embedding model.** Its query latency adds to every row.
  sentence-transformers is not a dependency, and the benchmark skips it.
- **Other stores.** Results for pgvector, Qdrant or Elasticsearch
  (`to_sql`, `to_qdrant`, `to_elasticsearch`) depend on how each store
  filters. The post-filter overhead should carry over; the pushdown cost is
  the store's.
