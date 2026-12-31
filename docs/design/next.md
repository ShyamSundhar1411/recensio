# Design: the next phases

> How each roadmap item is meant to work, phase by phase, and the decisions still open.
>
> [← Home](../index.md)

Status: proposal, nothing built. The plan and each item's status are in
[ROADMAP.md](../../ROADMAP.md); this file is the design behind it. Phase 3's
detail is in [connectors.md](connectors.md).

## How the phases depend on each other

An arrow means "is built on", labelled with what is carried across.

```mermaid
flowchart LR
  P1["Phase 1<br/>Integrity and history"]
  P2["Phase 2<br/>Facts and links"]
  P3["Phase 3<br/>Sources"]
  P4["Phase 4<br/>Agents and safety"]
  P5["Phase 5<br/>Scale and portability"]
  P6["Phase 6<br/>More sources"]
  P1 -- "hash chain" --> P4
  P1 -- "hash chain, conformance suite" --> P5
  P2 -- "slots and links" --> P3
  P2 -- "slots and links" --> P4
  P3 -- "connector base" --> P6
```

- Phase 4's redaction and merge order, and Phase 5's signed export, rest on
  the version hash chain.
- Connectors carry slots and links (front matter, properties, wikilinks),
  and merge and lint read them, so Phase 2 comes before Phases 3 and 4.
  Sources can ship first without them and gain them later (decision 1).
- Every later source is a connector on the Phase 3 base.
- New vector stores are held to the Phase 1 conformance suite.

## Principles every phase keeps

- **Change in one place.** A new capability gets one home: a base class or
  Protocol where implementations are swapped, enums for every kind and
  policy, the library's `Clock` and `Timer`, the one telemetry layer and the
  one log-sink layer. Nothing with a single implementation gets an
  abstraction.
- **pydantic stays the only core dependency.** Everything else is behind an
  extra and imported lazily.
- **Bitemporal honesty.** Valid time (`effective_from`) is when something is
  in force. Knowledge time (`published_at`, `withdrawn_at`) is when the
  ledger learned it, and it only moves forward. No feature writes a past
  knowledge time.
- **Backward compatible.** Stored data from earlier releases keeps
  resolving the same way. New `Version` fields are optional; the SQL store
  keeps a version as one JSON payload, so they need no migration. The
  `LedgerStore` protocol changes only where a phase says so.
- **Every phase is measured.** Each ends with the full test suite green on
  Python 3.11 to 3.14, a changelog entry, and the benchmark named in its
  acceptance.

## What already exists, and what this builds on

- Snapshots: every version whose chain since the last snapshot reaches 50
  versions or 2,000 ops stores its full state, and materialising walks back
  only to the nearest one. Reads stay in milliseconds at 1M versions
  ([performance](../performance.md)).
- Pruning: the corpus keeps a validity mask per change date; exact, BM25
  and dense score only the records in force; the filter is pushed into an
  external store as `where=`. The corpus itself is built in memory from
  every record.
- A version DAG with three-way merge, `branch=True`, drafts, scope
  overlays, pins, `impact()`, evidence bundles signed with HMAC-SHA256, and a
  hash-chained compaction archive.

## Phase 1: Integrity and history

Shipped in 0.5.0 (`recensio.chain`, `recensio.timeline`). This section
describes what was built; where it differs from the first design, it says so.

### Version hash chain

Every version gets `hash`, computed once when it is written:

    hash = sha256(canonical({
        format, parents: [parent hashes, in order],
        document_id, number, scope, effective_from, recorded_at,
        author, note, source, metadata,
        ops: [(kind, segment_id, order_key) ...],
        text: {segment_id: sha256(text)} for every segment it adds,
        slots, links, expires_on            # once those exist
    }))

- It commits to text hashes, not text, so a redacted segment (Phase 4) keeps
  the chain valid.
- Status changes (publish, withdraw) are events, not edits of the version:
  one event chain per document, `event_hash = sha256(document_id, seq,
  prev, kind, version_id, version_hash, at, reason, by)`, records them in
  order. Knowledge time is then tamper-evident too. Per document, not
  ledger-wide, so writers to different documents never contend for one
  chain head, and a document's chain can be checked on its own.
- `ledger.verify_chain(document=None, scope=None, archive=None) ->
  ChainReport` recomputes both chains, checks each version's status against
  its events, and names every break (`BreakKind`), the first first.
- Evidence bundles carry the version hash and the event-chain head; a
  ledger-backed `verify_bundle` checks them.
- Versions from earlier releases are hashed by a one-off
  `ledger.seal_history()`; until then their hash is None and verification
  says so.
- Compaction squashes versions: the squashed range is recorded in the
  tombstone with the hashes it replaced, so the chain stays checkable
  across it.

Store: no new methods. A version carries its own events
(`Version.events`), and a tombstone carries the hashes and events of the
versions it replaced, so every existing store chains without a change.

### Bisect

    await ledger.bisect(check, *, document=None, query=None,
                        over=Axis.VALID, start=..., end=..., known_at=None,
                        as_of=None, exhaustive=False) -> BisectResult

- `check` is a predicate over what a point returns: a `Resolution` (or
  None) for a document, the hits for a query. (Not built: a bad/good pair
  of example answers as sugar for a predicate.)
- `over=Axis.VALID` searches the change dates in `[start, end]` from
  `resolve.boundaries()` at one `known_at`. One corpus serves every probe,
  so a query bisect costs one search per step.
- `over=Axis.KNOWN` searches the publish and withdraw events in the range
  at one `as_of`. Each probe needs the corpus as known at that event; the
  existing corpus cache is keyed by `known_at`.
- Binary search assumes the answer flips once. `exhaustive=True` checks
  every change point instead (there are few) and returns every flip.
- `BisectResult`: the flip point (date or moment), the versions on each
  side with their authors and notes, the diff between them for a document,
  and the steps taken. One `recensio.bisect` span; each probe's resolve or
  search is its own span under it. (Not built: the pins on each side.)
- MCP tool `bisect_answer`.

### Range queries

    await ledger.history_range(document, start, end, scope=None, known_at=None)
    await ledger.search_range(query, start, end, k=8, scope=None, known_at=None)

- For a document: what was in force on `start`, then each transition
  `(on, kind, version, before, after)` up to `end` (exclusive), kind one of
  added, removed, changed. An edit's old and new segment are paired by
  their position (`order_key`) in the document.
- For a query: records whose interval overlaps the range, grouped by
  lineage (a segment and what took its place, by position), each group
  oldest first.
- MCP `search` gains `start_date` and `end_date` (Phase 4).

### Adapter conformance suite

Detailed in [connectors.md](connectors.md#one-conformance-suite): one
parametrized suite every vector store adapter must pass, run against fakes
in CI and live stores where available.

Acceptance: chain verification over the 1M-version benchmark ledger;
bisect returns the same flips as an exhaustive scan on the property-test
histories; the four existing adapters pass the suite.

## Phase 2: Facts and links

### Typed fact slots

- A slot is a named, typed value on a version: `Slot(name, value, type,
  unit=None, source=None)`. `SlotType` is an enum: int, float, bool, str,
  date, duration, money.
- Slots live on the version, not on segments. A segment's id is the hash of
  its text, so a slot on a segment could change without the id changing.
  Each version stores only the slots it sets or clears (like ops), and a
  version's slots are its parent's plus its own changes, materialised and
  snapshotted the same way as segments.
- Each slot can name the segment it came from (`source`), so a hit and a
  slot can cite each other.
- A `SlotSchema` per document kind declares names, types and units; values
  are checked on write. No schema: any name, type inferred, recorded.
- Slots come from three places: `ingest(..., slots={...})`, a
  `SlotExtractor` Protocol run on ingest (regex patterns by default, an LLM
  one pluggable, like `EntityExtractor`), and connectors (front matter,
  Notion properties).
- Reads: `ledger.get_slot(document, name, as_of=, known_at=, scope=)`,
  `ledger.slots(document, ...)`, `ledger.diff_slots(a, b)`. `diff()` gains
  `slots`.
- Merge is per slot (three-way, Phase 4 policies apply).
- Change sets carry slot changes, so a sink can mirror them.

Built: `Slot`, `SlotType`, `SlotSchema`, `SlotSpec`, `RegexSlotExtractor`,
`get_slot()`, `slots()`, `set_slots()`, `diff_slots()`, `diff().slots`,
per-slot merge, slot changes in change sets, `Slot.expires_on`, the hash
chain and the HTTP API. Unlike the plan, each version stores its full set of
slots rather than only its changes: a version is read without walking its
ancestors, and a write still sets or clears by name. Not yet: slots from
connectors (front matter, Notion properties) and an LLM extractor (the
`SlotExtractor` Protocol takes one).

### Slot retrieval

- A `Slots` channel: the query parser already finds entities and dates; a
  slot lexicon maps phrases to slot names ("refund window" to
  `refund_window_days`). A match returns the slot's value at `as_of` as a hit
  (with its source segment), pinned first like exact matches.
- Benchmark `slot_vs_dense` (below).

Built as a step of `Ledger.search` rather than a pipeline channel: a record
points at the version where its segment's text started, and a slot can
change without the text changing, so a channel reading records would not
see the slot in force. `SlotLexicon` maps phrases to names, and every slot
name is a phrase of its own words. A slot question searches 20 text hits
deep, and the slot of the document with the best hit comes first.

### Document links

- `Link(target_key, relation, pinned_version=None)` on a version, so links
  are versioned and bitemporal like everything else. `LinkRelation` is an
  enum (depends_on, implements, supersedes, references, cites), open to
  custom values.
- `ledger.links(document, as_of=)`, `ledger.backlinks(document, as_of=)`.
- Stale: a link pinned to a version of the target that is no longer the
  one in force. `ledger.stale(as_of=)` lists them; `impact()` follows
  backlinks, so a change to an upstream document lists the downstream
  documents it makes stale.
- The knowledge graph gets document nodes and these edges alongside the
  entity edges it derives today.

Built: `Link`, `LinkRelation`, `links()`, `backlinks()`, `stale()`,
`set_links()`, and `dependents` in `impact()` (direct backlinks, with the
pinned links a change would make stale). A version's links are its parent's
unless it sets its own. Not yet: the knowledge graph's document nodes and
link edges.

### Expiry

- `Version.expires_on: date | None`: in force on `[effective_from,
  expires_on)`. `resolve.choose` ignores a version on or after its expiry;
  `boundaries()` adds expiry dates; a record's `valid_to` is the earlier of
  the next change and the expiry.
- When the newest version has expired, the document resolves to the
  previous version in force, or to nothing (`ExpiryFallback` enum,
  `PREVIOUS` or `NONE`, set per version as `Version.on_expiry`: decided per
  version rather than per document).
- Changing an expiry is a new version (bitemporal: what was known about the
  expiry is kept).
- Slots can expire too: `Slot.expires_on`.

Built: `expires_on` and `on_expiry` on versions, `set_expiry()`, change
dates, records, search, `impact()` and the HTTP API. "Previous" means the
best version from a strictly earlier effective date, so a correction that
the expired version replaced does not come back. A child keeps its parent's
expiry while it is still ahead of it. Slot expiry comes with slots.

Acceptance: `slot_vs_dense` reaches exact accuracy on slot questions;
property tests with expiries check every search against `resolve`.
Met for questions phrased as the slot lexicon knows them (600 of the 1,200
questions at seed 7: exact on all, no drift); other phrasings fall back to
text search.

## Phase 3: Sources

Detailed in [connectors.md](connectors.md). In short: `SourceConnector`
(list and fetch), one `Syncer` holding every create, update, merge, delete
and conflict rule, `SyncPolicy` enums, sync state on existing document and
version fields, and connectors in order: files and Obsidian, Git, Notion,
S3. Connector content can carry slots and links, so it needs Phase 2.

Source times (a commit's author and commit dates, an S3 object's
`effective-from` metadata) map to `effective_from` where they mean valid
time, and are kept in version metadata otherwise. They never become
knowledge time (see the principles); `git log` order is preserved by
writing commits in order.

Acceptance: `storage_dedup` on 1,000 real revisions; re-syncing an
unchanged source writes nothing.

## Phase 4: Agents and safety

### Ephemeral branches

- `Version.branch: str | None` (None: main). A branch is an overlay, the
  same mechanism scopes use: `visible()` admits a branch's versions only
  when the read names that branch, and `choose()` combines the branch line
  with main by three-way merge.
- `ledger.branch(name, ttl=..., scope=None) -> Branch`; writes take
  `branch=`; `resolve`, `search`, `corpus` and the MCP tools take `branch=`.
- `ledger.merge_branch(name, policy) -> MergeReport` merges every document
  the branch touched into main and publishes. Multi-document atomicity
  needs a store transaction across documents: a new optional
  `LedgerStore.transaction()`; without it the merge is applied document by
  document and the report lists what was applied if one fails.
- `ledger.discard_branch(name)`; an expired branch is discarded by
  compaction.

### Deterministic merge

- `MergePolicy` enum: `HALT_AND_FLAG` (today's behaviour), `LAST_KNOWN_WINS`
  (the side published later), `EXPLICIT_PRIORITY` (an ordered list of
  branches, scopes or authors).
- Parents are merged in a canonical order (by version hash, Phase 1), and
  conflict-free merges are checked to give the same result in any order.
  Today a merge of three or more parents folds left in the order given.
- Policies apply per segment and per slot. A conflict resolved by a policy
  is recorded on the merge version (which policy, which side won), and the
  scope-overlay conflict that today only sets `Resolution.conflict` can use
  the same policies.

### Timeline lint

`ledger.lint(scope=None) -> list[Finding]`, each with a `LintRule` enum, a
`Severity` enum, the documents and versions involved, and a fix hint. Rules:

- two live versions of one line with the same `effective_from`;
- a backdated fix that never takes effect (a later effective date
  supersedes it everywhere);
- an overlay that conflicts with the global version it sits on;
- contradictory slots across linked documents;
- stale links; links to documents that do not exist;
- an expiry that has passed with no successor; drafts older than the
  retention policy; pins on withdrawn versions.

Rules are a registry like telemetry backends, so a host adds its own. MCP
tool `lint_timeline`.

### Redaction

- `ledger.redact(segment_id, reason, actor)` replaces the segment's text in
  storage with nothing and records a `Redaction` (id, reason, actor, at,
  the text's sha256). Ids, ops, versions and both hash chains are unchanged
  and still verify.
- A segment's text is shared by every version and document that contains
  it; `redact` lists them first and needs `confirm=True` when there is more
  than one.
- Reads return a placeholder segment marked redacted; search never returns
  it; a `ChangeType.REDACT` change set deletes it from every mirrored index.
- Evidence bundles that contained it still verify on their own; a
  ledger-backed verify reports "redacted" instead of "text changed".
- The compaction archive stores segment text inside the chained lines, so
  redacting archived text would break that chain. The archive format moves
  segment text out of the chained entry (the entry keeps the hash), in a
  new archive version that `restore` reads alongside the old one.

### MCP upgrades

`search` gains `start_date`, `end_date` and `branch`; `diff_versions` returns
slot diffs; new tools `bisect_answer`, `get_slot`, `lint_timeline`; every
tool description is cut to about 40 tokens, with details in the parameter
descriptions.

Acceptance: `branch_and_impact` (merge determinism over shuffled parents,
impact precision and recall over links).

## Phase 5: Scale and portability

### Interval pruning in the store

Today `Ledger.search` builds a corpus of every record in memory; at 100k
records a search takes 1.6 s with the default in-memory dense channel, and
the validity mask over every record is most of what fusion costs
([performance](../performance.md)). The change:

- A `RecordIndex` Protocol: the records and their intervals, kept by the
  change sets the ledger already emits (it is a sink), and queried with
  the point-in-time filter inside the database: a composite index on
  `(scope, valid_from, valid_to)` in SQLite, a `daterange` with GiST in
  Postgres, full-text search (FTS5, `tsvector`) for the lexical channel,
  pgvector for dense.
- The channels take their candidates from it instead of the in-memory
  corpus when one is configured; the in-memory corpus stays the default for
  small ledgers.
- `known_at` searches: the index holds records as known now; a past
  `known_at` falls back to the corpus as known then, as `wrap` does today.

### Snapshot export

    await ledger.export(path, known_at=None, as_of=None, sign_with=None)
    ledger = await Ledger.open_bundle(path)        # read-only

- A bundle is a directory or a zip: canonical JSONL (documents, versions,
  ops, segments, slots, links, events) plus a manifest with each file's
  sha256, the version-chain and event-chain heads, and the cut.
- `known_at` cuts what was known then; `as_of` (optional) keeps only what
  resolves on that date, for a small "brain at a moment".
- Byte-identical for the same ledger and cut (sorted, canonical JSON), so a
  CI job can diff two exports.
- Signed with HMAC like evidence bundles; an Ed25519 signature behind an
  extra for verification without a shared key.
- `open_bundle` is a read-only `LedgerStore` over the files.

### More vector stores

Elasticsearch and OpenSearch, Pinecone, Weaviate, Milvus, on the existing
`VectorStoreAdapter`, each passing the conformance suite. Details in
[connectors.md](connectors.md#part-2-more-vector-stores).

Acceptance: `resolve_scaling` and `search_scaling` meet their targets.

## Phase 6: More sources

On the Phase 3 connector base, each behind an extra:

- **API schema watcher**: fetches an OpenAPI or GraphQL schema; each
  endpoint or type becomes a segment, breaking changes and deprecations
  become slots (`deprecated`, `removed_in`, `breaking`) and links from
  dependent documents, so `impact()` and lint alert on them.
- **Issues and decision records**: Linear and GitHub issues as documents,
  with links from the specs and decision records that cite them, so "why
  did the rate limit change" returns the policy and the ticket.
- **Chat decisions**: pinned messages and decision channels from Slack and
  Discord, one document per thread, each message a segment.
- **Web and policy pages**: fetched on a schedule, normalised, and ingested
  only when segments change (the ledger already writes nothing for an
  unchanged text).
- **Confluence, Google Drive, SharePoint**.

## Benchmarks

Each phase's acceptance names one of these. They extend the existing
`benchmarks/perf` harness and the retrieval benchmarks; targets are the
owner's and are recorded with the results, never assumed.

1. `resolve_scaling`: `resolve` at 10 to 50k versions a document, with and
   without snapshots; p50, p95, p99. Target: p95 under 5 ms on SQLite and
   10 ms on Postgres at 50k.
2. `search_scaling`: four-channel search over 100k+ historical records with
   store-side pruning; p50, p95, QPS. Target: p95 under 25 ms, flat as
   history grows tenfold.
3. `storage_dedup`: 1,000 real revisions with small edits; bytes a revision
   and ratio against full copies. Target: over 80% smaller, nothing written
   for an unchanged re-ingest.
4. `channel_ablation`: each channel alone and fused, on the existing QA
   sets; recall@1, recall@10, MRR, stale@10. Target: fusion beats every
   single channel, stale@10 stays 0.
5. `slot_vs_dense`: exact-value questions answered by slots and by dense
   retrieval; exact accuracy and number drift. Target: exact on slot
   questions, no drift.
6. `branch_and_impact`: concurrent branch merges, backdated conflicts and
   three-hop link traversal; merge determinism, impact precision and
   recall, p95 traversal.

## Adding to the plan

A new requirement goes to the "Ideas inbox" in ROADMAP.md first, then into
a phase with a section here. A phase can be split or reordered; its status
line in ROADMAP.md is what the docs site shows.

## Decisions (owner, pending)

1. Phase order: as listed, or Phase 3 (sources) before Phase 2. Sources
   without slots and links can ship first and gain them later.
2. Knowledge time from sources: never backfilled (proposed), or allowed
   behind an explicit option.
3. Redaction scope: global per text (proposed, as content is shared), or
   per document by re-keying the segment on redaction.
4. Branch merge atomicity: require `LedgerStore.transaction()` for
   `merge_branch`, or allow the document-by-document fallback.
5. Snapshot export signing: HMAC only, or Ed25519 behind an extra too.
