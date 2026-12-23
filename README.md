# Recensio

**Recensio: versioned, point-in-time knowledge for agents. Revisions are stored as differences, every answer is pinned to the version in force on its date, and it runs on top of any RAG.**

*The name: Latin* recensio, *a critically revised version of a text.*

Policies, contracts, manuals and rulebooks get revised. A RAG index that is
re-ingested whole answers every question with the latest text. So when two
cases are handled on the same day, one dated before a revision and one after,
both are judged by the new rule. Recensio keeps every revision as a small set
of changes in a version DAG. It knows when each version was in force and when
you learned about it, and it filters retrieval to the version in force on each
case's own date.

> **Status: alpha (0.1.x).** The API may change before 1.0. Tested by its own suite; first used in production-shaped code by a customs-compliance agent.

## Why Recensio exists

Most retrieval stacks treat a document as one thing with one current text. They chunk it, embed it, and replace everything when a new revision arrives. That works until the *date* of a question matters, which it does wherever rules change:

- **Wrong version, same day.** A policy changes on 1 March. On 2 March you process two cases, one dated 28 February and one dated 2 March. A re-ingested index answers both with the new text, so the first case is judged by a rule that did not apply to it.
- **No audit trail.** Six months later someone asks why a decision was made. The text the agent relied on has since been overwritten, and nobody can show what it said then.
- **Re-ingestion churn.** Every upload of a lightly edited PDF re-embeds the whole document. Costs grow with document size × revisions, and the index fills with near-duplicates.
- **Late corrections.** A correction published today but effective last month needs two timelines: when a rule was in force, and when you learned it. Overwriting loses one of them.

Recensio fixes this at the knowledge layer, not inside each agent:

1. **Revisions are differences.** Ingesting a revised document stores only the segments that changed, as a new version in a DAG, so branches and merges are possible. Identical or merely re-wrapped text stores nothing.
2. **Every answer is pinned to a date.** Retrieval is filtered to the version in force on the case's own date. It is bitemporal, so it can also answer as known at a past moment.
3. **It sits on top of what you have.** Keep your chunker, vector store and retriever. Recensio mirrors records into your index with validity metadata and filters what your retriever returns. You can also use its own hybrid pipeline: exact entities, BM25, dense and a versioned link graph.
4. **History stays affordable.** Snapshots bound rebuild cost, pins protect what decisions relied on, and compaction archives the rest with a hash chain, so it can still be audited and restored.

## How it compares

| Approach | Point-in-time answers | Stores only changes | Audit of what an answer relied on | Works with your existing RAG |
|---|---|---|---|---|
| Re-ingest the whole document | No: latest text only | No | No | Yes |
| Keep every revision as a separate document | Only by hand-written filters | No: full copies | Partly | Yes |
| Temporal tables / bitemporal databases | Yes, for rows | No (row versions) | Yes | No: no retrieval layer |
| Git for the source files | History only, not queryable by date at retrieval time | Yes | Yes | No |
| **Recensio** | **Yes, per case date, bitemporal** | **Yes: segment-level differences** | **Yes: pins and version provenance on every hit** | **Yes: filter, post-filter or wrap** |

## Design principles

- **Content is the source of truth; indexes are derived.** The ledger holds segments, versions and dates. Any vector index can be rebuilt from it with `replay`.
- **Never silently wrong.** Compaction never changes what `resolve(date)` returns. A question it cannot answer exactly, such as one inside a squashed range, says so (`compacted=True`).
- **No framework lock-in.** The core is plain Python and pydantic. Storage, vectors, HTTP and LangChain are optional extras behind small protocols.
- **Explainable retrieval.** Every hit carries why it was found (exact, lexical, dense, graph, external), the graph path when there is one, and the version it came from.
- **Deterministic by default.** The default normaliser, diff, BM25 and hashing embedder are deterministic, so tests and audits are reproducible. Learned components are opt-in.

## Install

```bash
pip install "recensio[sqlalchemy,chroma]"   # or: uv add "recensio[sqlalchemy,chroma]"
```

The core is just `recensio`. The extras are `sqlalchemy`, `chroma`, `fastapi`, `langchain` and `mcp`.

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
hits = await pit.search("refund window", k=5, as_of=case_date)
for h in hits:
    print(h.text, h.version_number, h.valid_from, h.why)
```

There are three ways in, so any retriever fits:

| Level | Call | Use when |
|---|---|---|
| Push down | `await ledger.filter_for(as_of, scope)`, then `to_chroma`, `to_sql`, `to_elasticsearch` or `to_qdrant` | your index filters on metadata |
| Post-filter | `await ledger.post_filter(hits, as_of, scope)` | your retriever returns only ids or metadata |
| Wrap | `ledger.wrap(retriever)` | you want oversampling, filtering and RRF fusion with the ledger's exact and BM25 channels done for you |

`examples/overlay_chroma.py` runs the whole path against an existing Chroma
collection: `uv run --extra chroma python examples/overlay_chroma.py`. Without
chromadb installed, the Chroma step is skipped and the rest still runs.

## Concepts

- **Document**: a versioned text with a stable `key`. It is either global
  (`scope=None`) or owned by one scope, such as a tenant or a team.
- **Segment**: the unit of change. Its id is a hash of its *normalised* text
  (Unicode NFC and collapsed whitespace by default), plus an optional stable
  key. Re-wrapping a document or uploading it again therefore creates nothing.
  There are three segmenters:
  - `Lines(unwrap=False|True)`. The ledger's default is unwrapped logical
    lines.
  - `Paragraphs()`.
  - `ExternalChunks()`: your own chunks, with optional keys.
- **Version**: ops (`add`, `remove`, `move`) against its first parent. It has
  an `effective_from` date (valid time) and a `published_at` time (transaction
  time). Revisions are diffed with a patience (LIS) diff. A moved paragraph is
  one move, and an edited line is one remove plus one add at the same order
  key. Order keys are fractional, so an insert never renumbers anything.
  Edit ops apply in order, and `add` goes directly after its anchor (no anchor
  means the top).
- **DAG**: branches hold backdated fixes and scope overlays. Merges are
  three-way against the lowest common ancestor. A merge is refused when both
  sides edited the same segment, or when one side edited a segment the other
  deleted. See `recensio/dag.py`.
- **Resolution**: `resolve(doc, as_of, scope, known_at)` picks the visible
  version with the greatest `effective_from <= as_of`. On a tie, the latest
  published version wins.
  - Drafts never resolve.
  - A withdrawn version stops resolving from the moment it is withdrawn. This
    is bitemporal: ask "as known at" an earlier time and it still answers.
  - A scope's overlay is carried forward onto newer global versions with a
    three-way merge.

  The head of a line is its latest published version with no published child
  in that line.
- **Record**: one segment over one validity interval, per scope. Records are
  what an index stores.

## Metadata schema (to reproduce in any index)

| Field | Type | Meaning |
|---|---|---|
| `rc_doc` | str | document id |
| `rc_doc_key` | str | document key |
| `rc_segment` | str | segment id (content hash) |
| `rc_scope` | str | `"__global__"` or the scope |
| `rc_valid_from` | int YYYYMMDD | inclusive |
| `rc_valid_to` | int YYYYMMDD | exclusive. `99991231` while open; `0` for an interval that a backdated change rewrote |
| `rc_version` / `rc_version_number` | str / int | the version in force at `rc_valid_from` |
| host fields | scalar | for example `basis` (see per-basis dates below), `kind`, `entity` |

The record id is `{doc}:{scope}:{segment}:{valid_from}`. In pgvector, Qdrant,
Pinecone, Elasticsearch or Weaviate, store the same fields as columns or as
payload. For JSONB, use `to_sql(filter, column=lambda f: f"metadata->>'{f}'")`.

**Per-basis dates.** Different documents can be governed by different dates
of one case: a contract's signing date for some clauses, its renewal date for
others. Give each record a `basis`, then pass
`as_of={"signed": d1, "renewal": d2, "*": fallback}`.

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

## Read side: a composable pipeline

```python
from recensio import Pipeline, Exact, BM25, Dense, Graph, RRF, PointInTime, HashingEmbedder

pipe = Pipeline(
    channels=[Exact(), BM25(), Dense(HashingEmbedder()), Graph(hops=2, decay=0.5)],
    fuse=RRF(k=60, weights={"exact": 2.0, "lexical": 1.0, "dense": 1.0, "graph": 0.7}),
    filter=PointInTime(),
)
hits = await ledger.search("C1", as_of=case_date, pipeline=pipe)
```

The channels:

- `Exact`: the entities the query names (ids, codes, keys), found by the
  extractor. Records that define an entity come first, then records that
  mention it, then its ancestors in a hierarchy. Exact hits always rank first.
- `BM25`: a deterministic BM25. Its tokenizer keeps `8518.30`, `R7`, `CIF` and
  `snake_case_keys` intact.
- `Dense(embedder, index=None)`: cosine similarity in memory, or over any
  `VectorIndex` such as `ChromaIndex`, with the point-in-time filter pushed
  down.
- `Graph(hops, decay)`: a decayed walk from the query's entities and the top
  linear hits. It follows only edges valid at `as_of`, and its hits carry
  their `paths`.
- `External(retriever)`: any existing RAG.

There are two presets: `linear()` (exact, BM25 and dense) and `hybrid_graph()`
(the same plus graph). `hybrid_graph()` is the default for `ledger.search`.
Each channel is asked for `k * oversample` candidates before filtering. If the
filter leaves too few, the channels are asked again, deeper. Every hit says
`why` it was found and which version it came from.

Two more ways to retrieve:

- `HybridRetriever`: the same machinery for records you build yourself,
  without a ledger (worked examples, FAQs).
- `recensio.adapters.langchain.RecensioRetriever`: a LangChain
  `BaseRetriever`.

**Entities.** `RegexExtractor([Pattern(kind, regex, relation, normalise,
hierarchy, when)])` finds entities with regular expressions. A document's own
`metadata["entity"]` counts as defined by the document's segments. To plug in
your own extractor (an LLM-based one, say), give it the same
`extract(text, metadata)` method. `CompositeExtractor` combines extractors.

## Storage growth

Because versions are diffs, storage grows with the size of the changes, not
the number of versions. For long histories, Recensio adds the following.

- **Snapshots**: a full copy of the state every `snapshot_every` versions or
  `snapshot_ops` ops. Materialising a version walks back only to the nearest
  snapshot.
- **Pins**: `await ledger.pin(version_id, reason, ref)` marks a version that a
  recorded decision relied on. Pinned versions are never compacted.
- **Compaction**: `await ledger.compact(RetentionPolicy(...), dry_run=True)`
  returns a `CompactionPlan`: what it would squash and archive, purge counts,
  and the bytes and rows it would free. `dry_run=False, archive="kb.jsonl"`
  applies the plan. Compaction:
  - squashes runs of unpinned versions that share an effective date;
  - removes old drafts and withdrawn leaves;
  - garbage-collects orphaned segments.

  It never changes what `resolve(date)` returns. "As known at" questions
  inside a squashed range come back with `compacted=True`.
- **Archive**: removed history is first written to a hash-chained JSONL file.
  `await ledger.restore(path)` verifies the chain and puts the history back.
- **Tiers**:
  - hot: the vector index;
  - warm: the store, still resolvable;
  - cold: the archive.

  Records superseded long ago and not retrieved or cited recently leave the
  hot index (`evict`). Count usage with `ledger.touch(...)`; `flush_usage()`
  writes the counts in batches.
- **Stats**: `await ledger.stats()` reports per document, with a weekly growth
  rate. `StorageThresholds` and an `on_alert` hook raise `StorageAlert`s.

## Storage adapters

- `MemoryStore()`: for tests and notebooks.
- `SqlAlchemyStore(engine_or_url, prefix="rc_")` (extra `[sqlalchemy]`): for
  SQLite or Postgres. It keeps its tables in its own MetaData with a table
  prefix, so it sits beside any schema. Create the tables with
  `await store.create_all()`.
- Anything that implements `recensio.store.LedgerStore`.

## API reference

The most used calls, all on `Ledger` unless the table says otherwise. All
are async except `segments`, `touch`, `wrap` and `add_sink`.

**Writing**

| Call | Returns | Notes |
|---|---|---|
| `create_document(key, title, content, *, effective_from, kind, scope, metadata, segmenter, author, note, source, draft)` | `(Document, Version)` | `DocumentExists` if the key is taken in that scope |
| `ingest(document, content, *, effective_from, scope, parent, branch, since, segmenter, ...)` | `Version` or `None` | `None`: nothing changed after normalisation. `since`: a three-way merge from the version the text was revised from |
| `edit(document, [Edit(...)], *, parent, effective_from, scope, branch, ...)` | `Version` | `Edit("add", text, after=...)`, `Edit("remove", segment_id=...)`, `Edit("edit", text, segment_id=...)`, applied in order. `HeadConflict` when `parent` is not the head and `branch` is false |
| `merge(document, [version_a, version_b], ...)` | `Version` | `MergeConflict` lists the clashing segments |
| `publish(version_id)` / `withdraw(version_id, reason, by, cascade)` | `Version` / `list[Version]` | withdrawal is bitemporal |
| `pin(version_id, reason, ref)` / `pins(document_id)` | `Pin` / `list[Pin]` | pinned versions are never compacted |

**Reading**

| Call | Returns | Notes |
|---|---|---|
| `resolve(document, as_of, scope, known_at)` | `Resolution` or `None` | the version in force and its segments; `None` when nothing is in force |
| `versions(document, scope)` / `head(document, scope)` / `get_version(id)` | `Version`s | `parents` give the DAG |
| `materialise(version_id)` / `diff(a, b)` | `list[SegmentView]` / `Diff` | the full text of any version; added, removed, moved, unchanged |
| `search(query, k, *, as_of, scope, known_at, pipeline)` | `list[Hit]` | `hybrid_graph()` by default |
| `filter_for(as_of, scope)` / `post_filter(hits, as_of, scope)` / `wrap(retriever)` | `Filter` / `list[Hit]` / `WrappedRetriever` | the three ways onto an existing RAG |
| `records(scope, known_at)` / `corpus(scope, known_at)` | `list[Record]` / `Corpus` | what an index holds |

**Operating**

| Call | Returns | Notes |
|---|---|---|
| `replay(sink, since)` | `int` (change sets sent) | backfill or rebuild an index or a graph |
| `stats()` | `LedgerStats` | per document, with growth and alerts |
| `compact(policy, dry_run=True, archive=None)` | `CompactionPlan` | `dry_run=False` applies it |
| `restore(path)` | `int` | puts archived history back after verifying the hash chain |
| `touch(segment_ids, cited)` / `flush_usage()` | | usage counts for stale retirement |

**Filters and translators** (`recensio.filters`): `point_in_time(as_of,
scope, overlaid, basis_field)` and `matches(filter, metadata)`. Translators:
`to_chroma`, `to_sql(style="named"|"numeric", column=...)`,
`to_elasticsearch` and `to_qdrant`.

**Retrieval** (`recensio.retrieval`):

- the `Pipeline` and the presets `linear()`, `hybrid_graph()` and
  `external(retriever)`;
- the channels `Exact`, `BM25`, `Dense`, `Graph` and `External`;
- `RRF(k, weights)` and `PointInTime()`;
- `HybridRetriever`;
- the embedders `HashingEmbedder` and `CachedEmbedder`;
- the indexes `BruteForceIndex` and `recensio.adapters.chroma.ChromaIndex`.

## LangChain (optional)

```python
from recensio.adapters.langchain import RecensioRetriever

retriever = RecensioRetriever(ledger=ledger, k=6, as_of=case_date, scope="tenant-a")
docs = await retriever.ainvoke("refund window")   # Documents with rc_* metadata
```

## HTTP API (optional)

```python
from recensio.fastapi import build_router
app.include_router(build_router(ledger, prefix="/kb", auth_dependency=require_user,
                                scope_dependency=tenant_of_request))
```

The router covers documents, versions (the DAG), diff, edit ops, ingest,
merge, withdraw, publish, pin, point-in-time search, stats, compaction (a dry
run by default) and archive.

## Impact analysis

Before a draft is published, ask what it would touch. `impact` is read-only:

```python
from recensio.impact import impact, SavedQuery

draft = await ledger.ingest(doc.id, revised_text, effective_from=date(2026, 3, 1), draft=True)
report = await impact(ledger, "refund-policy", draft.id,
                      saved_queries=["refund window", SavedQuery(text="late returns", k=3)])
print(report.summary())
```

The `ImpactReport` holds:

- the segments the version adds, removes and moves against its first parent;
- the entities whose defining segments change (and those only mentioned);
- graph neighbours of those entities, one or two hops away (`hops=`), over
  edges in force on the version's `effective_from`, each with its path;
- pinned versions of the document it would supersede on or after
  `effective_from`, with each pin's reason and ref and the dates affected, so
  the decisions that relied on them can be re-checked;
- for each saved query (text, `k`, optional `offset_days`), the top-k the day
  before and the day of `effective_from`, and what entered or left.

A draft is analysed as if it were published now; nothing is written.

## Evidence bundles

`attest` turns what an answer relied on into a portable, verifiable record:

```python
from recensio.attest import attest, verify_bundle, EvidenceBundle

hits = await ledger.search("notice period", as_of=case_date)
bundle = await attest(hits, ledger, subject="case-1042", query="notice period",
                      as_of=case_date, key=signing_key)        # key is optional
save(bundle.to_json())
...
result = await verify_bundle(EvidenceBundle.from_json(raw), ledger, key=signing_key)
assert result.ok, result.problems
```

A bundle carries each segment's exact text and sha256, its document, version
id and number, `valid_from`/`valid_to`, why it was found and its graph path,
plus the `as_of`, `known_at` and scope used and the creation time. A
`Resolution` can be attested too. `to_json()` is canonical (sorted keys, no
whitespace) and `digest` is the sha256 of the content. With a key, an
HMAC-SHA256 `signature` covers the digest; the key is the caller's and is
never stored. `verify_bundle` re-checks the digest and signature and, given a
ledger, that each segment's text still matches the store and that the
document still resolves the same way (it reports a withdrawn version or a
backdated correction).

The bundle is tamper-evident; the stored history is not yet. A hash chain
across versions, so a verified bundle also proves the history it came from
was not rewritten, is a planned core change.

## Use from agents (MCP)

`recensio.mcp` (extra `[mcp]`, the official `mcp` Python SDK) exposes a
ledger as MCP tools:

```python
from recensio.mcp import build_server

server = build_server(ledger, scope_resolver=lambda requested: "team-a",
                      read_only=True, attest_key=None)
server.run()   # stdio
```

| Tool | Use it to |
|---|---|
| `search(query, as_of?, known_at?, k?, scope?)` | find passages in force on a date, with version, dates, why and paths |
| `resolve_document(document, as_of?, known_at?)` | read a whole document as it stood on a date |
| `document_history(document)` | list versions, dates, statuses and pins |
| `diff_versions(document, from_version, to_version)` | see what changed between two versions (ids or numbers) |
| `what_changed(since_date, until_date?, scope?, by?)` | list changes in force (or published) in a date range |
| `impact(document, version, saved_queries?)` | analyse a draft before publishing it |
| `attest(query, as_of?, ...)` | search and return a signed-if-keyed evidence bundle |
| `ingest`, `publish_ops`, `withdraw` | write tools, only with `read_only=False` |

The descriptions tell agents that `as_of` should be the case's own date, not
today. `scope_resolver(requested)` (sync or async) decides the scope of every
call, for example to pin a server to one tenant. Without the SDK,
`recensio.mcp.RecensioTools` gives the same handlers as plain async methods.

Run one locally over stdio:

```bash
python -m recensio.mcp --store sqlite:///kb.sqlite            # read-only
python -m recensio.mcp --store sqlite:///kb.sqlite --write    # plus write tools
```

and point an MCP client at it:

```json
{
  "mcpServers": {
    "recensio": {
      "command": "uv",
      "args": ["run", "--extra", "mcp", "--extra", "sqlalchemy",
               "python", "-m", "recensio.mcp", "--store", "sqlite:///kb.sqlite"]
    }
  }
}
```

`examples/mcp_server.py` calls the tools through the SDK's in-process client:
`uv run --extra mcp python examples/mcp_server.py`.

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

## Development

```bash
uv sync                      # installs the dev tools too
uv run pytest                # runs the test suite
uv run --extra chroma python examples/overlay_chroma.py
pre-commit run --all-files   # flake8, isort (black profile), black
```

**Testing.** The suite is plain pytest with `asyncio_mode = "auto"`. It
covers:

- the DAG: branches, three-way merges and conflicts;
- withdrawal and bitemporal `known_at`;
- scope overlays and their isolation;
- the minimality of the set difference;
- retrieval: exact ranking, paraphrase through the dense channel, and
  superseded text never returned;
- sinks and their idempotency, and the SQL store and edge table;
- compaction, the archive and restore;
- the FastAPI router and the LangChain adapter.

The live Chroma test is skipped unless `chromadb` is installed.

**Measured** on an Apple M5 with Python 3.12, `uv run pytest -q
--durations=3`:

- The whole suite (66 tests) runs in about 0.5 s. The slowest test, the
  SQLAlchemy store on SQLite, takes 0.08 s.
- `test_snapshots_bound_the_materialise_walk` publishes 300 versions with
  `snapshot_every=25`. It asserts that materialising any of them walks at
  most 26 versions back, to the nearest snapshot.

No other performance figures are claimed yet. The roadmap's evaluation
harness is where they will come from.

Versioning is semantic, starting at 0.1.0. To release a version:

1. Bump `version` in `pyproject.toml` and `__version__` in
   `src/recensio/__init__.py`.
2. Add a `CHANGELOG.md` entry.
3. Tag `vX.Y.Z`.

While the version is below 1.0, a breaking change to the record metadata
schema or to the store tables bumps the minor version.

## Roadmap

- **Retrieval quality harness:** golden sets generated from version history, plus recall@k, MRR, nDCG, temporal correctness and per-channel contribution, and a diff against a baseline in CI.
- **Query understanding and a cost-based retrieval planner** with `EXPLAIN`, date-filter pushdown, validity-aware BM25 postings, epoch-keyed caches, and fusion weights learned per query type.
- **Loaders:** a source manifest synced on a schedule (fetch, archive fallback, extract, ingest the difference) with pluggable extractors.

## Security

The core depends only on `pydantic`. The optional `chroma` extra pulls in
`chromadb`, and with it `orjson`. Both currently have open advisories with no
patched release. If you use the Chroma adapter, follow those advisories and
upgrade when fixes ship. Recensio never parses untrusted data with either
package itself.

## License

MIT. See [LICENSE](LICENSE).
