# Design: source connectors and more vector store adapters

> How documents come in from where they live, and how more vector stores take the ledger's records out.
>
> [← Home](../index.md)

Status: Part 1 built (see [Syncing sources](../sources.md)) except Obsidian,
which waits for Phase 2. Where the build differs from this proposal:

- `OnDelete.RETIRE` (a new, empty version from the deletion date, history
  kept) is the default; `WITHDRAW` would make a deleted page look as if it
  never applied.
- Web pages moved up from Phase 6, built with the standard library.
- No extras: S3 takes the caller's client (Recensio never imports boto3),
  and Notion is called over `urllib` (it has no official Python client).
- Not built yet: rename detection for path-based sources (a rename is a
  deletion and a creation).
- `SourceContent` gained `author` and `note`, so a commit's author and
  subject become the version's.

Roadmap: Phase 3 (Sources) and Phase 6
(More sources), the adapter conformance suite in Phase 1, more vector stores
in Phase 5. The other phases are in [next.md](next.md).

Two halves, one shape. Recensio already has the outbound half: a
`VectorStoreAdapter` base that Chroma, Qdrant, LanceDB and pgvector
implement, mirrored by `MirrorSink` and searched through `StoreRetriever`.
The inbound half does not exist: a host calls `create_document` or `ingest`
with text it fetched itself. This design adds the inbound half on the same
pattern (a base class that holds the shared behaviour, a few methods per
source) and widens the outbound half.

## Goals and constraints

- **Change in one place.** Lifecycle, retries, batching, spans and logs live
  in the base class; the sync rules (create, update, delete, conflict) live
  in one sync engine. A connector only lists and fetches.
- **Idempotent.** Running a sync twice with no upstream change writes
  nothing. `ingest` already returns None when the text did not change.
- **No store change.** Sync state rides on fields documents and versions
  already have. The `LedgerStore` protocol is unchanged, so custom stores
  keep working.
- **Bitemporal honesty.** `published_at` stays "when Recensio learned it".
  The source's own timestamps are kept as metadata, never as knowledge time.
- **Ledger edits survive.** An upstream change is merged against the version
  it was last synced from, so edits made inside the ledger since then are
  kept, and a clash is reported rather than overwritten.
- **No secrets in the library.** A connector takes a client or a token from
  the caller; Recensio never reads environment variables for credentials or
  stores them.
- **Lean public API.** New names live under `recensio.connectors`; nothing
  existing changes signature.

## Part 1: source connectors

### The base class

`recensio.connectors.base.SourceConnector(Connection)`. `Connection` (from
`recensio.adapters.base`) already gives `connect`, `close`, `ping`, `health`
and `async with`. A connector implements two methods:

    async def _list(self, cursor: str | None) -> Listing
    async def _fetch(self, item: SourceItem) -> SourceContent

- `SourceItem`: `external_id` (stable across renames where the source has
  one: a Notion page id, a Drive file id; a path where it does not), `revision`
  (an etag, a modified time or a commit sha: anything that changes when the
  content changes), `title`, `url`, `modified_at`, `metadata`.
- `Listing`: the items, and `cursor`, an opaque token for the next
  incremental listing (None: list everything next time).
- `SourceContent`: `text`, or `pieces` (text and key pairs, segmented with
  `ExternalChunks` so a source's own blocks become the units), optional
  `effective_from` read from the source (a property, front matter), and
  optional `slots` and `links` (front matter, database properties,
  wikilinks), once Phase 2 has them.

The base class gives every connector the public `list` and `fetch`, retries
with backoff on errors the connector marks retryable, a concurrency limit
for fetches, a `recensio.source.<operation>` span (a new `SpanKind.SOURCE`)
and a debug log record per call with `log_extra` fields, never content.

### The sync engine

`recensio.connectors.sync.Syncer(ledger, connector, policy)` and
`await syncer.sync(cursor=None) -> SyncReport`. For each listed item:

1. Find the document by key. The key comes from `policy.key(item)`; the
   default is `<connector name>/<external_id>`. `find_document` is an indexed
   lookup, so there is no scan.
2. New key: `create_document(key, title, content, effective_from=...,
   source=<connector name>, version_metadata={"source": {...}})`.
3. Known key, same revision as the last synced version: skip.
4. Known key, new revision: `ingest(doc, content, since=<last synced
   version>, ...)`. The three-way merge keeps ledger edits; a
   `MergeConflict` goes to `policy.on_conflict`.
5. After the listing, documents of this connector whose item is gone go to
   `policy.on_delete`. Only a full listing (no cursor) can see deletions; an
   incremental listing reports them only if the source does (Drive and
   Notion change feeds do).

One failing item is recorded in the report and the sync goes on.
`SyncReport` holds the counts (created, updated, unchanged, withdrawn,
conflicted, failed), the per-item errors, the new cursor, and the timer's
duration. The whole run is one `recensio.sync` span.

### Where sync state lives

- On the document: `Document.metadata["source"] = {"connector", "external_id",
  "url"}`.
- On each synced version: `Version.source = <connector name>` and
  `Version.metadata["source"] = {"revision", "modified_at"}`. The last synced
  version is the newest version carrying a revision.
- The cursor is returned in the report and passed back by the caller. The
  library keeps no cursor table; a scheduler or the CLI persists it.

### Policies

A `SyncPolicy` dataclass, every choice an enum:

- `EffectiveFrom`: `SOURCE_MODIFIED` (the item's modified date), `SYNC_DATE`
  (the clock's today), `FIELD` (from the content, falling back to
  `SYNC_DATE`). Default `SOURCE_MODIFIED`.
- `OnDelete`: `WITHDRAW` (reason "deleted at source") or `KEEP`. Default
  `WITHDRAW`.
- `OnConflict`: `REPORT` (leave the head, count it), `SOURCE_WINS` (ingest
  against the head, dropping the clashing ledger edit), `LEDGER_WINS` (skip
  this revision). Default `REPORT`.
- `Publish`: `AUTO` or `DRAFT`. With `DRAFT`, every upstream change arrives
  as a draft, so `impact()` can show what it would change before someone
  publishes it.
- `scope`: one scope for the connector, or a callable from item to scope.
- `key`, `segmenter`, `include` and `exclude` filters.

Renames: a source with stable ids sees an edit. A path-based source (files,
GitHub) sees a delete and a create; when the created item's content hash
equals the deleted one's, the engine records a rename instead (the old
document is withdrawn with reason "renamed to <key>", the new one links back
in metadata).

### Triggers

- Pull: `await syncer.sync()`, scheduled by the host.
- Push: `build_sync_router(syncers)` for FastAPI, `POST /sync/{connector}`,
  for webhooks. It runs an incremental sync; it does not trust the payload's
  content.
- CLI: `python -m recensio.sync --config sync.toml [--once | --every 10m]`,
  like the other `python -m` entry points. The config names connectors,
  policies and the environment variables holding credentials, and stores
  cursors in a state file next to it.

### Connectors, in order

Each is behind its own extra.

Phase 3:

1. `files` (no extra): a directory and glob. Path ids, modified-time and
   content-hash revisions. The reference implementation and the test bed.
2. `obsidian` (no extra): a vault on top of `files`; YAML front matter as
   slots and `effective_from`, `[[wikilinks]]` as document links.
3. `git`: a repository's history, written commit by commit in order. The
   author date can map to `effective_from`; the commit date is kept in
   metadata (never as knowledge time). Commit shas as revisions.
4. `notion`: pages and databases, blocks rendered as markdown, properties
   as slots and as an `effective_from` field.
5. `s3`: objects and their versions (`list_object_versions`), with an
   `effective-from` user metadata key read as `effective_from`.

Phase 6: an OpenAPI and GraphQL schema watcher, Linear and GitHub issues,
Slack and Discord decision threads, web and policy pages, Confluence,
Google Drive and SharePoint. HTML, PDF and DOCX conversion goes behind a
converter extra; the Phase 3 connectors are text-native.

## Part 2: more vector stores

Every new store is a `VectorStoreAdapter` subclass with the six methods and
`translate`, plus `<Store>Sink(MirrorSink)` and `<Store>Retriever(
StoreRetriever)`, the same as the four built today.

1. Elasticsearch and OpenSearch: the filter translator already exists.
2. Pinecone, Weaviate, Milvus.
3. Possibly MongoDB Atlas Vector Search and Redis.

Before each, check in the store's own documentation whether it can update
metadata in place, delete by a metadata filter, and how it filters on a
missing field. Where it cannot, the adapter falls back (for example, delete
by ids looked up first) and the conformance suite proves the result is the
same.

### One conformance suite

Today each adapter has its own test file and nothing holds them to one
contract. A parametrized suite, `tests/adapters/conformance.py`, that every
adapter must pass:

- upsert, update metadata, close a record to `rc_valid_to` 0, delete, purge by
  segment, count;
- filter translation: every `recensio.filters` operator, including a missing
  field;
- point in time: random histories with backdated corrections and
  withdrawals, mirrored through the sink, and every search at a date checked
  against `Ledger.resolve` (the property tests, pointed at a store).

It runs against an in-memory fake of each client in CI, and against the
live store when the environment provides one. That also gives pgvector the
live run it has never had.

## Rollout

In the roadmap's phases:

- **Phase 1:** the conformance suite over the four existing adapters. Tests
  only, no API change; it fixes the contract before anything new is
  written.
- **Phase 3, first release:** `SourceConnector`, `Syncer`, `SyncPolicy`,
  `SyncReport`, `files` and `obsidian`, `SpanKind.SOURCE`, docs (a "Syncing
  sources" guide and "Writing your own connector" in extending).
- **Phase 3, following releases:** `git`, `notion`, `s3`, one at a time,
  each with its extra, docs section and tests against recorded responses;
  then the sync router and the `python -m recensio.sync` CLI.
- **Phase 5:** Elasticsearch and OpenSearch, then Pinecone, Weaviate and
  Milvus.
- **Phase 6:** the sources listed above.

Each release ends with the full suite green on Python 3.11 to 3.14 and a
changelog entry.

## Decisions (owner, pending)

1. Backfill: import a source's revision history (Git, S3 versions,
   Confluence, Drive) as versions? Proposed: yes, in order, published now;
   source times map to `effective_from` where they mean valid time and are
   kept in metadata otherwise, never as knowledge time.
2. Source permissions: proposed: one connector maps to one scope; per-user
   access mirroring is out of scope for now.
3. Which connectors ship in the open library: proposed: all of the above.
4. The vector store order after Elasticsearch.
5. Release shape: the phases above.
