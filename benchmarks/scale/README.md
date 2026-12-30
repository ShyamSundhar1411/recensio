# Scale benchmark: 1M versions

Ingest throughput, database size and read latency of a `Ledger` on
`SqlAlchemyStore` with 1,000,000 versions (100,000 documents with 10 versions
each), on SQLite and Postgres, pgvector query latency with the
point-in-time filter pushed down into SQL, and the hash chain and history
reads (verify, ranges, bisect, sealing an older ledger). Results:
[`results/results.json`](results/results.json), summarised in
[docs/performance.md](../../docs/performance.md#scale-and-durability).

## Corpus

Seeded (`--seed 7`). A first version has 4 to 8 paragraphs of 50 to 110 words
from a Zipf-weighted vocabulary of 6,000 synthetic words. Each later version
replaces one paragraph (70%), two (20%) or appends one (10%), and comes into
force 30 to 365 days after the previous one. Writes go in passes: pass 0
creates every document, pass k writes version k+1 of every document. One
process writes, one version at a time, through the public API
(`create_document`, then `ingest`, which stores the set difference).

## Reproduce

Needs Docker for Postgres. Everything heavy runs under `nice -n 15`, one
stage at a time. `WORK` holds the databases; delete it afterwards.

```bash
uv sync --all-extras
WORK=/tmp/recensio-scale
PG=postgresql+psycopg://rc:rc@127.0.0.1:55432/rc
docker run --rm -d --name recensio-scale-pg -p 127.0.0.1:55432:5432 \
    -e POSTGRES_USER=rc -e POSTGRES_PASSWORD=rc -e POSTGRES_DB=rc \
    pgvector/pgvector:pg17

R="nice -n 15 uv run python benchmarks/scale/run.py"
$R build    --backend sqlite   --work $WORK
$R measure  --backend sqlite   --work $WORK
$R history  --backend sqlite   --work $WORK
$R seal     --backend sqlite   --work $WORK
$R build    --backend postgres --work $WORK --pg-url $PG
$R measure  --backend postgres --work $WORK --pg-url $PG
$R history  --backend postgres --work $WORK --pg-url $PG
$R seal     --backend postgres --work $WORK --pg-url $PG
$R pushdown                    --work $WORK --pg-url $PG

docker stop recensio-scale-pg
rm -rf $WORK
```

`build` is resumable: run it again after an interruption and it continues
from the number of versions stored. `--docs` and `--versions` make a smaller
corpus.

## What is measured

- **Ingest**: one writer. Throughput is versions over the wall time of
  the build loop, which includes generating each text; write latency is
  the time of each `create_document` or `ingest` call alone. Both per pass
  and overall.
- **Size**: the SQLite file; on Postgres, `pg_total_relation_size` of the
  `rc_*` tables (data, indexes and TOAST).
- **Reads**, 1,000 timed after 50 warm-up, random document, random `as_of`
  date from 2015 to 2030: `resolve(as_of=...)`, `resolve()` (latest),
  `resolve(as_of=..., known_at=...)` with `known_at` at the end of pass 4
  (each document as known with 5 of its 10 versions), `versions()`
  (history) and `diff()` between two random versions of one document.
- **Pushdown** (Postgres): every document's records (a segment over one
  validity interval, from `Ledger._doc_records`) in a pgvector table with an
  HNSW index (pgvector defaults), and `PgVectorIndex.query(k=10)` with and
  without `point_in_time(as_of)` translated to SQL by `to_pgvector`. Vectors
  are Recensio's `HashingEmbedder` at 64 dimensions: a deterministic hash of
  the words, not a model, so the numbers measure Recensio and Postgres. Add
  your model's query latency to every row.

- **History** (`history`), 1,000 timed after 50 warm-up, random document:
  `verify_chain()` over the whole ledger once, then `verify_chain(document)`,
  `history_range` over two years from a random date, and `bisect` over valid
  time and over knowledge time (as of 2040, so every version is in force and
  the publish moments decide), binary and `exhaustive`, with a check that
  flips once (the version in force is at most a random number). The binary
  flips are compared with the exhaustive ones.
- **Seal** (`seal`, run last: it rewrites every version): removes every
  version's hash in SQL, as a ledger written before 0.5.0 has none, times
  `seal_history()` hashing all of them, and checks a sample of 200
  documents gets the same hashes back.

Postgres runs in Docker with its default configuration (`shared_buffers`
128 MB) inside the Docker Desktop VM; SQLite uses Recensio's defaults
(rollback journal, `synchronous=FULL`).
