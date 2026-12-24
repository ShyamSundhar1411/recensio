# Changelog

All notable changes to Recensio are recorded here. The project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

- MCP: `list_scopes` (scope -> document count) and `list_documents` (filter by
  scope, kind, key prefix and the dates versions came into force; key,
  title, kind, version count and latest effective date; paged) tools. The
  server's instructions name the store's scopes at startup. When every
  document is scoped, `search` without a scope searches every scope, ranks
  the merged hits by the embedder's similarity to the query and reports
  `scopes_searched` and `hits_per_scope`; `what_changed` and
  `list_documents` without a scope return their empty result with a `hint`
  naming the scopes (document lookups add it to the "no document" error). Results with a
  scope, or in a store with unscoped documents, are unchanged; a pinned
  `--scope` names only itself. `build_server(..., scopes=...)` and
  `recensio.mcp.tools.scope_counts(ledger)`.
- `python -m recensio.mcp --chroma PATH --collection NAME --embedder
  module:factory` (or `RECENSIO_CHROMA`, `RECENSIO_COLLECTION`,
  `RECENSIO_EMBEDDER`): the MCP `search` tool uses an existing persistent
  Chroma collection as its dense channel, with the point-in-time filter
  pushed down, as Studio does. The options are parsed and opened by a module
  shared with Studio (`recensio.cli`), so Studio gains the same environment
  variables and checks: the directory and collection must exist (a missing
  collection is refused with the names found, nothing is created), and an
  embedder other than the one the collection records is warned about, now
  also when `--embedder` is left out. With `--write`, the MCP server mirrors
  new versions into the collection. See `docs/mcp.md`.
- `tracing.instrument(..., backends=("langfuse",))` (or
  `RECENSIO_TRACE_BACKENDS`) writes only the chosen backends' attributes, so
  Langfuse, which keeps every raw attribute as metadata, no longer gets each
  passage three times. Mapping attributes such as `as_of` per date basis are
  flattened to `as_of.<basis>` keys instead of one JSON string. The tracing
  guide notes Basic auth on self-hosted Langfuse v4 and reading traces back
  through `/api/public/v2/observations`.
- `python -m recensio.mcp --prefix P` (or `RECENSIO_PREFIX`) opens an
  existing store whose tables carry a prefix, through the same path as
  Studio: read-only SQLite connection unless `--write`, and a store with
  Recensio tables under another prefix is refused with the prefixes found
  instead of getting an empty `rc_` store beside it. `--key-env` naming an
  unset variable now stops the server instead of leaving bundles unsigned.
- `docs/mcp.md`: using Recensio from an AI assistant over MCP (Claude Code,
  Claude Desktop, Cursor, VS Code), every tool with an example, evidence
  bundles, security, the MCP Inspector, troubleshooting. End-to-end tests
  drive the stdio server with the official MCP client.
- `recensio.tracing` (extra `[otel]`, the OpenTelemetry API only):
  `instrument()` emits spans for search (a retriever span with its documents,
  and per-channel, fuse, filter and rerank children), resolve, create, ingest,
  edit, merge, publish, query parsing and evaluation runs, with the attributes
  Langfuse and LangSmith read over OTLP. They nest under the caller's current
  span. `capture_content` ("retrieval" by default, "all" or "none") decides
  how much text is recorded. Off until called; results are unchanged. See
  `docs/tracing.md` and `examples/tracing_otel.py`.
- `recensio.studio` (extra `[studio]`): a web console over any ledger
  (overview, documents with version graph, as-of and known-at sliders and
  diffs, timeline, entity graph, retrieval playground with per-channel scores
  and dropped candidates, evaluation reports, impact), read-only by default;
  `python -m recensio.studio --store URL` or `--demo`, and `mount_studio(app,
  ledger, ...)` with `auth_dependency`, `scope_resolver` and `roles` hooks.
  See `docs/studio.md`.
- `recensio.query`: a query parser for dates (absolute, relative, ranges,
  "before the last change"), entities, intent, expansions with a weighted
  lexicon and light morphology, sub-queries; `ExpandingRetriever` wraps any
  retriever with the expansions.
- `recensio.eval`: measure any retriever against a golden set (JSONL, or
  `temporal_probes(ledger)` derived from version history): recall@k, MRR,
  nDCG, temporal violations, duplicates, per-channel finds, latency; reports,
  diffs and `assert_no_regression` for CI; `python -m recensio.eval`.
- `Pipeline.search(..., trace=SearchTrace())`: an optional debug trace of each
  round's channel runs, fused list, kept and dropped candidates (with the
  reason) and timings. Off by default; results are unchanged.
- Removed the `chroma` extra. The Chroma adapter never imported `chromadb`: it
  works with any collection you pass it. Install `chromadb` yourself if you use
  it. This also drops `chromadb` and `orjson` from Recensio's dependency tree.
- `SqlEdgeSink`: the knowledge graph as an SQL adjacency table with validity
  intervals; `graph(as_of, scope)` loads it back into a `KnowledgeGraph`.
- `examples/neo4j_sink.py`: mirroring edges into a graph store with a
  `CallbackSink` (no dependency).
- The live Chroma test and the overlay example create cosine-space
  collections, so scores are cosine similarity.
- `recensio.impact.impact`: read-only impact analysis of a draft or version
  (segments changed, entities redefined, graph neighbours over edges valid on
  its effective date, pins it would supersede, saved-query top-k changes) as
  an `ImpactReport` with `summary()`.
- `recensio.attest`: evidence bundles (`attest`, `EvidenceBundle`,
  `verify_bundle`) with canonical JSON, a sha256 digest, an optional
  HMAC-SHA256 signature over a caller-provided key, and ledger-backed
  verification.
- `recensio.mcp` (extra `[mcp]`): `build_server(ledger, ...)` exposes search,
  resolve, history, diff, what-changed, impact and attest as MCP tools (write
  tools when `read_only=False`); `python -m recensio.mcp --store URL` runs it
  over stdio. `examples/mcp_server.py`.

## [0.1.0] - 2026-12-23

First release.

- Version DAG of documents stored as segment-level set differences
  (add, remove, move) with fractional order keys; patience diff; three-way
  merge against the lowest common ancestor that refuses conflicts.
- Bitemporal resolution (`effective_from` and `published_at`), drafts,
  withdrawal with cascade, scope overlays carried forward onto global
  revisions.
- Segmenters: `Lines`, `Paragraphs`, `ExternalChunks`; normalisation before
  hashing so re-formatted re-ingests are no-ops; `ingest(..., since=)` for
  upstream syncs.
- Write side: `ChangeSet`s per publish and withdrawal, `CallbackSink`,
  `IndexSink`, `ChromaSink`, `replay`.
- Read side: backend-neutral point-in-time filter with Chroma, SQL,
  Elasticsearch and Qdrant translators; `post_filter`; `wrap`.
- Retrieval pipeline: `Exact`, `BM25`, `Dense`, `Graph`, `External` channels,
  RRF fusion, oversampled point-in-time filtering, presets `linear()` and
  `hybrid_graph()`, `HybridRetriever`, LangChain retriever.
- Versioned knowledge graph derived from segments with pluggable entity
  extraction (`RegexExtractor`).
- Storage: snapshots, pins, compaction plans, hash-chained archive and
  restore, stale retirement, stats and alerts.
- Stores: `MemoryStore`, `SqlAlchemyStore` (prefix-configurable tables).
- Optional FastAPI router.
