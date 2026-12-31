# Changelog

All notable changes to Recensio are recorded here. The project follows
[Semantic Versioning](https://semver.org/).

Each release has a one-line headline, **Why** it was made, its **API changes** (public names and
signatures added, changed or removed; "None" when there are none) and the full
**Changes**. The docs site shows the same entries with a release timeline.

## [0.6.0] - 2026-12-31

> Phase 2, facts and links: typed fact slots on every version, questions about an exact value answered from the slot, versions that end on a date of their own, and versioned links between documents that flag what goes stale; and Phase 4 begins, with a timeline lint and MCP tools for date ranges, slots and links

### Why

A question about an exact value (a fee, a limit, a window in days) was
answered from whichever passage looked most like it. When a document says
"refunds within 30 days" and "exchanges within 60 days", the passage can be
the wrong one, and so can the number. Slots keep the value itself, typed
and versioned with the text, and search answers from them.

A promotion or a temporary rule needed a second, later version to end it,
and nothing recorded that one document was written against a version of
another. Expiry ends a version on its own date; links say what depends on
what, and which of those dependencies have since changed.

Some histories resolve without error yet hide a problem: two versions from
the same date where neither corrects the other, a version that never
applies, a pin on a withdrawn version. The lint finds them before an agent
relies on them.

### API changes

- Added: `Slot`, `SlotType`, `SlotChange`, `Version.slots` and
  `Diff.slots`. `recensio.slots`: `SlotSchema`, `SlotSpec`,
  `SlotExtractor`, `RegexSlotExtractor`, `SlotPattern`, `SlotLexicon`.
- Added: `Ledger(..., slot_schemas=, slot_extractor=, slot_lexicon=)`;
  `slots=` on `create_document`, `ingest`, `edit` and `merge`;
  `Ledger.slots(document, as_of=None, scope=None, known_at=None)`,
  `Ledger.get_slot(document, name, ...)`, `Ledger.set_slots(document,
  slots, ...)` and `Ledger.diff_slots(a, b)`.
- Added: `search(..., slots=True)` and `Hit.slot`; `"slot"` in `Hit.why`.
- Added: `ChangeSet.slots`.
- Added: `Version.expires_on`, `Version.on_expiry` and `ExpiryFallback`
  (`PREVIOUS`, `NONE`); `expires_on=` and `on_expiry=` on `create_document`,
  `ingest` and `edit`; `Ledger.set_expiry(document, expires_on,
  on_expiry=None, ...)`.
- Added: `Link`, `LinkRelation`, `Version.links`; `links=` on
  `create_document`, `ingest` and `edit`; `Ledger.links`,
  `Ledger.backlinks`, `Ledger.stale` and `Ledger.set_links`; `recensio.links`
  (`Backlink`, `StaleLink`). `ImpactReport.dependents` (`Dependent`).
- Added: `recensio.lint`: `Ledger.lint(scope=None, *, document=None,
  rules=None, policy=None) -> list[Finding]`, `Finding`, `Severity`,
  `LintRule`, `TimelineRule`, `register_rule` and the rules
  `same_effective_date`, `never_in_force`, `pin_on_withdrawn` and
  `stale_draft`. `RetentionPolicy.drafts_before`.
- Added: the MCP and agent tools `lint_timeline`, `get_slots` and
  `document_links`; `search` takes `start_date` and `end_date`.
- Changed: MCP version results carry `expires_on`, `on_expiry`, `links` and
  `slots`; `resolve_document` returns the slots in force, `diff_versions`
  the slot changes, and a search hit its `slot`.
- Added: HTTP `GET` and `POST /documents/{ref}/slots`, `POST
  /documents/{ref}/expiry`, and `slots`, `expires_on` and `on_expiry` on
  the create and ingest bodies.

### Changes

- Slots: a named, typed value on a version. Types are int, float, bool,
  str, date, duration and money; without one the type is inferred. A
  duration is in days unless given a unit; money needs a currency and is
  kept as an exact decimal string. A version keeps its parent's slots; a
  write sets a slot or clears it with None, and what the caller passes wins
  over what the extractor reads. An extracted slot names the segment it was
  read from. Each version stores its full set of slots, so it is read
  without its ancestors.
- `set_slots` records a new version of the latest one with the same text
  and date, known from then, so `known_at` reads what was known before.
  Merge is three-way per slot and raises `MergeConflict` when both sides
  change the same slot. Change sets carry slot changes. A slot can expire
  (`Slot.expires_on`). A scope's overlay sees its own slots on newer global
  versions.
- Slot answers: a question names a slot by its words (`refund_window_days`
  answers "refund window") or by a lexicon phrase. The slot in force at
  `as_of` comes first, on the passage it was read from, or as a hit of its
  own when it has no source. A slot question looks 20 text hits deep, and
  the slot of the document with the best hit comes first. The slot index
  is gathered in the pass that builds the corpus, so it costs nothing more.
- Expiry: a version is in force on `[effective_from, expires_on)`. After
  it, the version from an earlier date shows through, or nothing with
  `on_expiry="none"`. A child keeps its parent's expiry while that is still
  ahead of it. Expiry dates are change dates for records, search,
  `history_range`, `bisect` and `impact`.
- Links: versioned and bitemporal like the text, inherited from the parent
  unless a version sets its own. A link pinned to a version that is no
  longer in force is stale; `impact()` lists the documents a draft would
  make stale.
- Sync: a retired document stays empty past an expiry it inherited.
- Lint: findings carry a severity, the versions involved, what the problem
  does to answers and a fix hint. Hosts add their own rules with
  `register_rule`. `never_in_force` fires only on imported data or clocks
  that disagree, since the ledger refuses to write such a version itself.
- MCP: tool descriptions cut to about 40 tokens. `search` over a date range
  returns lineages. The instructions tell the agent to prefer a slot for an
  exact value.
- The hash chain covers expiry, links and slots, each hashed only when set,
  so the hashes of older versions do not change. A 0.5.0 database opens as
  is: the new fields live in the version payload.
- Tests: expiry, links and slots, including property tests with expiries
  checked against `resolve`, SQL round trips, merge, schemas and change
  sets; the lint rules; the new MCP tools.
- Benchmarks: `benchmarks/slots/run.py` (`slot_vs_dense`), 1,200
  questions about one fact of one plan on one date, over 40 seeded plan
  policies with five similar facts each and 200 versions, with
  `BAAI/bge-small-en-v1.5` embeddings. With a phrasing the slot lexicon
  knows, slot answers are exact on all 600 questions; the number in the top
  passage is exact on 97.7% with the dense channel alone and 61.2% with the
  default hybrid pipeline. Other phrasings fall back to text search (85.3%
  dense, 67.0% hybrid). On the 1M-version SQLite ledger from 0.5.0, the
  read stage run three times with this release is within run-to-run noise
  of 0.5.0 (resolve 2.0 to 2.8 ms p50, diff 2.1 to 2.6 ms).
- Docs: "Expiry and links" and "Fact slots" pages that run as tests, "Check
  the timeline" in the history page, `get_slots`, `document_links` and
  `lint_timeline` in the MCP and agent docs, reference pages for
  `recensio.links`, `recensio.lint` and `recensio.slots`, Phase 2 marked
  shipped and Phase 4 in progress on the roadmap.

## [0.5.0] - 2026-12-30

> Phase 1, integrity and history: a hash chain over every version and each document's publish and withdraw events, bisect to find where an answer changed in valid or knowledge time, range queries, and one conformance suite every vector store adapter passes against live stores; and Phase 3 begins, with connectors that keep folders, Git history, web pages, S3 and Notion in step with the ledger

### Why

An evidence bundle proved what an answer relied on, but not that the
history behind it was never rewritten: anyone with write access to the
store could edit a version's text, dates or status and nothing would
notice. Questions about change over time ("when did this answer change,
and which version did it?", "how did this document change this year?")
took a loop of point-in-time calls the caller had to write. And each
vector store adapter was tested on its own, so the adapters could
disagree on the same history; the shared suite found two such cases.

Documents also had to be pushed in by hand: every host wrote its own loop
to notice what changed upstream, choose an effective date, keep edits made
in the ledger, and decide what a deleted file means. The connectors put
those choices in one sync engine, the same for every source.

### API changes

- Added: `recensio.chain`. `Version.hash` and `Version.events`;
  `Tombstone.hashes` and `Tombstone.events`. `Ledger.verify_chain(document=None,
  scope=None, archive=None) -> ChainReport` and `Ledger.seal_history() -> int`.
- Added: `recensio.timeline`. `Ledger.history_range(document, start, end,
  scope=None, known_at=None) -> RangeHistory`, `Ledger.search_range(query,
  start, end, k=8, scope=None, known_at=None) -> list[Lineage]` and
  `Ledger.bisect(check, *, document=None, query=None, over="valid", ...) ->
  BisectResult`.
- Added: `EvidenceSegment.version_hash` and `EvidenceBundle.chain`. Both are
  left out of the payload while empty, so a bundle without them keeps the
  first format and its digest.
- Added: the MCP and agent tool `bisect_answer`.
- Changed: `to_chroma` folds an empty `in` (never true) and `nin` (always
  true) instead of passing them on, which Chroma refuses; a filter that is
  always true becomes None.
- Added: `recensio.connectors`. `SourceConnector` (list and fetch, with
  retries), `SourceItem`, `SourceContent`, `Listing`; `Syncer(ledger,
  connector, policy)` with `SyncPolicy` (`EffectiveFrom`, `OnDelete`,
  `OnConflict`, `Publish`), `SyncReport`, `ItemResult` and `Outcome`.
- Added: `FilesConnector`, `GitConnector`, `WebConnector`, `S3Connector` and
  `NotionConnector` (each in its own module under `recensio.connectors`).
- Added: `recensio.connectors.router.build_sync_router(syncers, *, prefix,
  tags, auth_dependency, cursors)`: `POST /sync/{name}` and `GET /sync`.
- Added: `python -m recensio.sync --config sync.toml --once | --every 10m`.
- Added: `SpanKind.SOURCE`, the span kind for connector calls.

### Changes

- Version hashes: sha256 over canonical JSON of the parents' hashes, the
  document, number, scope, effective date, recorded time, author, note,
  source, metadata, the ops and a sha256 of each added segment's text.
  Status is not part of it: publishing and withdrawing are events, chained
  per document (sequence number, previous event's hash, version and its
  hash, time, reason and who). Every store keeps them without a change:
  they ride on the version, and compaction moves them into the tombstone.
- `verify_chain` recomputes both chains, checks each version's status and
  times against its events, and names every break: version hash, missing
  parent, event hash, event link, fork, event version, status, archive.
  With the compaction archive it checks compacted versions too.
- A ledger from before 0.5.0 has no hashes: `verify_chain` reports its
  versions as unsealed until `seal_history()` hashes them. Events are
  never invented for the past.
- `publish` and `withdraw` take the ledger's write lock, so their events
  chain in order. A cascading withdraw chains one event per version.
- `attest` with a ledger records each version's hash and each document's
  latest event; `verify_bundle` with a ledger reports a rewritten history
  and runs `verify_chain` on every document in the bundle.
- `history_range`: what was in force on the start date, then each change
  (added, removed, changed) on the date it took effect, as known at any
  time. `search_range`: everything in force at some point in a range,
  grouped by lineage (a passage and what took its place), oldest first.
- `bisect`: the first point where a check over an answer flips, over a
  document's change dates (valid time) or its publish and withdraw
  moments (knowledge time, which finds a late correction), for a
  document's resolution or a query's hits. Binary search, or `exhaustive`
  for every flip. A flip names the versions on each side and, for a
  document, the diff.
- `tests/test_conformance.py`: one suite every vector store adapter must
  pass (dict, Qdrant, LanceDB, Chroma, pgvector): upserts, ranking,
  metadata updates, deletes, 17 filter cases checked against `matches`,
  and random histories with overlays, backdated corrections and
  withdrawals mirrored through `MirrorSink` and checked against
  `Ledger.resolve`.
- CI: an `adapters` job runs the suite against live Postgres with pgvector
  and Qdrant (pinned images) and Chroma (installed in the job only, not
  locked), behind the sekisho gate (v2.0.0).
- Tests: the hash chain (tampering with every hashed field, text, parents,
  ops, events and knowledge time; forks; compaction, archive and restore;
  SQL round trip; random histories), range queries, bisect against an
  exhaustive scan on random histories, and `bisect_answer`. The
  concurrency and crash tests also verify the chain.
- Benchmarks: the 1M-version scale benchmark gains `history` (verify,
  ranges, bisect) and `seal` stages; the perf benchmark times
  `search_range`. On SQLite at 1M versions (100,000 documents, seed 7):
  `verify_chain` over the whole ledger takes 190 s and finds 0 breaks; one
  document verifies in 3.4 ms, a two-year `history_range` takes 3.6 ms, and
  `bisect` 12.5 to 12.8 ms (20 to 21 ms checking every point), all p50.
  Build and read rates are not compared with 0.4.0 here: the machine was
  under other load during this run, so those numbers wait for a clean rerun.
- Sync engine: each listed item is skipped when its revision is unchanged,
  created, or ingested against the last synced version with a three-way
  merge, so edits made in the ledger survive the next sync. Sync state
  lives in document and version metadata; nothing new is stored. A
  deletion is seen only on a complete listing. By default a deleted item
  is retired (an empty version from the day it went, history kept);
  `withdraw` and `keep` are the alternatives. A clash with a ledger edit is
  reported by default.
- Files: a folder with glob patterns, content hashes as revisions, the
  modified time as the date (front matter comes with Obsidian). Git: a repository replayed
  commit by commit along the first-parent line, each version carrying its
  commit, author and message, through the `git` command with fixed
  arguments. Web: pages whose extracted text is hashed, so markup and
  tracking ids make no version; 404 and 410 count as deleted. S3: latest
  objects or a versioned bucket's history with delete markers, through the
  client you pass. Notion: pages and databases over the REST API, each
  block keyed by its id. Files, Git, web and Notion need no new
  dependency; HTTP goes through `http.client` (HTTP and HTTPS only).
- Docs: a "History and integrity" page that runs as a test, `bisect_answer`
  in the MCP and agent docs, a reference page for `recensio.chain` and
  `recensio.timeline`, and Phase 1 marked shipped on the roadmap. A
  "Syncing sources" guide, a reference page for the connectors, a Sources
  section on the home page, and Phase 3 in progress on the roadmap.

## [0.4.1] - 2026-12-30

> One sink implementation and the lifecycle enums used everywhere: `IndexSink` now handles removals like every other sink, and op, change and status kinds are no longer compared as strings

### Why

A read-through after 0.4.0 found three places where one thing was written
twice. `IndexSink` copied the mirroring logic of `MirrorSink` but disagreed
with it: on a withdrawal or a backdated rewrite it deleted the record, where
`MirrorSink` and every store sink close it to nothing (`rc_valid_to` 0) and
delete only on purge and evict. The ledger, the DAG, the diff and the edge
store compared op kinds and change kinds as strings instead of `OpType` and
`ChangeType`. And `model.py` kept `Status` and `OpKind` Literals that
repeated the lifecycle enums.

### API changes

- Changed: `IndexSink` is a `MirrorSink`. A withdrawn or rewritten record
  is closed to `rc_valid_to` 0 instead of deleted; purge and evict still
  delete. An index without `delete_where_segment` now logs a warning on a
  purge instead of skipping it silently.
- Changed: `MirrorSink` is defined in `recensio.changes`.
  `recensio.adapters.base` and `recensio.adapters._base` still export it.
- Added: `recensio.errors`, which holds `LedgerError` and `InvalidOps`.
  `recensio.dag` and `recensio` still export both.
- Changed: `Version.status` is typed `VersionStatus` and `Op.kind` is typed
  `OpType`. Both still hold plain strings (`use_enum_values`), so stored
  data and comparisons are unchanged. `recensio.model.Status` and `OpKind`
  are now aliases of the enums.

### Changes

- `MirrorSink.apply` is the only mirroring code; `IndexSink` and
  `ChromaSink`, `QdrantSink`, `LanceDBSink` and `PgVectorSink` all use it.
- `Ledger`, `recensio.dag`, `recensio.diff` and the SQL edge store use
  `OpType` and `ChangeType` (`ChangeType.deletes`) instead of string literals.
- `recensio.lifecycle` no longer imports `recensio.dag`, so `recensio.model`
  imports the lifecycle directly instead of inside each predicate.
- Tests: `IndexSink` closes a withdrawn record instead of deleting it.
- Docs: `IndexSink` in "Integrating with your RAG".

## [0.4.0] - 2026-12-30

> Concurrent writers no longer fork a document or duplicate version numbers, a crash can no longer leave a document without a version, a 1M-version benchmark on SQLite and Postgres, and observability done properly: no document text in traces by default, semantic-convention spans across the public surface, pluggable telemetry backends and log sinks, one base class for vector store adapters, and time, lifecycles and defaults each in one place

### Why

New concurrency and crash-safety tests found three bugs in the write path.
`ingest`, `edit` and `merge` read a document's versions before taking the
write lock, so two writers revising one document (tasks on one `Ledger`,
or separate processes) both wrote version N+1 from the same head: duplicate
numbers and a silent fork. `create_document` checked the key and then wrote
the document and its first version in two transactions: concurrent creates
of one key all succeeded, and a process killed between the two left a
document with no version. Two processes adding the same segment text at
once failed with a unique violation on Postgres.

An audit of tracing, logging and the integration seams found that traces
carried queries and retrieved passages unless the application opted out,
that spans used vendor attributes but no OpenTelemetry semantic
conventions and missed storage, adapters, MCP, HTTP, diff, impact,
compaction and withdrawals, and that the library hardly logged at all (no
`NullHandler`, nothing when a change sink failed after a version was
committed). Vendor attribute sets were written inline in the span code; the
Chroma sink was a copy of the shared mirror sink; time was read with
`date.today()` and `datetime.now()` in several modules, bypassing the
ledger's clock; version status was compared with string literals in four
packages; and defaults were built inside each constructor.

### API changes

- Added: `LedgerStore.add_version(version, ops, segments, document=None)`:
  `document` is a new document written in the same transaction as its first
  version. A custom store must accept it.
- Added: `recensio.store.base.WriteConflict`, raised by `add_version` when
  another writer took the version number or the document key; nothing is
  written.
- Changed: a revision whose parent stopped being the head while it was
  being written raises `HeadConflict` (unless `branch=True`), instead of
  forking the document.
- Changed: tracing records no query or document text by default:
  `capture_content` defaults to `"none"` (was `"retrieval"`). Pass
  `capture_content="retrieval"` or set `RECENSIO_TRACE_CONTENT=retrieval`
  for the old behaviour.
- Changed: `tracing.instrument(...)` returns the process-wide `Telemetry`,
  and `backends=` also accepts `TelemetryBackend` instances and classes. The
  default backends add `"otel"` (OpenTelemetry semantic conventions);
  `tracing.BACKENDS` lists five names.
- Changed: a revision without a parent and no `effective_from`, Studio's
  "today" and the query parser's default "today" use the ledger's clock (or
  the system clock) in UTC, instead of the host's local date.
- Changed: `recensio.changes.apply_all` lets every sink finish with a change
  set, logs each failure, then raises the first (it raised while other sinks
  were still running).
- Changed: `publish` and `withdraw` raise `IllegalTransition` (a subclass of
  `InvalidOps`, same messages) for a move the lifecycle does not allow.
- Added: `recensio.clock`: `Clock`, `SystemClock`, `FixedClock`,
  `ManualClock`, `CallableClock`, `as_clock`, `SYSTEM_CLOCK`, `utcnow`,
  `Timer`. `Ledger(clock=)` also takes a `Clock`; `ledger.clock` is always a
  `Clock` (callable, so `ledger.clock()` still works).
- Added: `recensio.telemetry`: `TelemetryBackend`, `OTelBackend`,
  `GenericBackend`, `LangfuseBackend`, `LangSmithBackend`,
  `OpenInferenceBackend`, `SpanKind`, `ContentCapture`, `register_backend`,
  `get_backend`, `backend_names`, `resolve_backends`, `DEFAULT_BACKENDS`.
- Added: `recensio.tracing.Telemetry`, `active()`, `use()`, `embed()`,
  `traced()`, `scoped()`; `Ledger(telemetry=)`.
- Added: `recensio.logging`: `LogSink`, `LogEvent`, `SinkHandler`,
  `StdlibSink`, `SentrySink`, `attach`, `detach`, `log_extra`, `trace_ids`;
  the `sentry` extra; `--log-level` on `python -m recensio.mcp`,
  `python -m recensio.studio` and `python -m recensio.eval`.
- Added: `recensio.adapters.base`: `Connection`, `VectorStoreAdapter`,
  `MirrorSink`, `StoreRetriever`, `is_neutral` (the last three still import
  from `recensio.adapters._base`). `QdrantIndex`, `LanceDBIndex`,
  `PgVectorIndex` and `ChromaIndex` subclass `VectorStoreAdapter` and gain
  `search_native`, `connect`, `close`, `health` and `async with`;
  `ChromaSink` subclasses `MirrorSink`. Constructors are unchanged.
- Added: `recensio.retrieval.MirrorIndex`; `LedgerStore`, `VectorIndex`,
  `Embedder`, `ChangeSink`, `Segmenter`, `EntityExtractor`, `Channel` and
  `Searchable` are `runtime_checkable`.
- Added: `recensio.store.traced.TracedStore`; the ledger sends its store
  calls through one (`ledger.store` is still the store you passed).
- Added: `recensio.lifecycle`: `VersionStatus`, `OpType`, `ChangeType`,
  `TRANSITIONS`, `IllegalTransition`, `transition`, `check_transition`,
  `can_transition`, `status_of`, `initial_status`, `is_live`, `is_draft`,
  `is_published`, `is_withdrawn`; `Version.is_live`, `Version.is_draft`,
  `Version.is_withdrawn`.
- Added: `recensio.defaults`: `Defaults`, `DEFAULTS`; `Ledger(defaults=)`,
  `evaluate(clock=, timer=)`, `build_server(log_sinks=)`.
- Removed: none.

### Changes

- The ledger re-reads a document under the write lock and numbers a version
  from that read.
- `SqlAlchemyStore` creates a unique constraint on (document, version
  number) and a unique index on (key, scope) for new tables. `create_all`
  does not add them to existing tables; add them yourself (after removing
  any duplicates) to protect a database written by several processes:
  `CREATE UNIQUE INDEX rc_versions_number ON rc_versions (document_id,
  number)` and `CREATE UNIQUE INDEX rc_documents_key_scope ON rc_documents
  (key, coalesce(scope, ''))` (with your table prefix).
- `SqlAlchemyStore` skips a segment a concurrent writer inserted first.
- Tests: concurrent writers and readers (marker `concurrency`) and writers
  killed with SIGKILL at random points (marker `crash`), on SQLite and, with
  `RECENSIO_TEST_PG_URL`, Postgres.
- Benchmark: `benchmarks/scale/`, 1M versions on SQLite and Postgres, and
  pgvector queries with the point-in-time filter pushed down. Docs: "Scale
  and durability" in the performance guide.
- Tracing: new spans for withdraw, pin, diff, stats, compaction, restore,
  replay, explain, impact, segmenting, entity extraction, embedder calls,
  change sinks, every store call (`recensio.store.<operation>`), vector
  store adapter calls (`recensio.index.<operation>`), MCP tool calls
  (`execute_tool <tool>`) and FastAPI endpoints. Spans carry `gen_ai.*`,
  `db.*`, `mcp.*` and `error.type` attributes, skip attribute work when a
  sampler drops them, and OpenTelemetry is still never imported until
  `instrument()`.
- Logging: the `recensio` logger gets a `NullHandler`; modules log
  versions written, write conflicts, storage alerts, compaction, replay,
  failing change sinks, refused filter pushdown, adapter calls and failed
  health checks, MCP tool calls and refused HTTP requests, with ids, counts
  and durations as fields (and `trace_id` / `span_id` when a span is
  active), never document text.
- Every duration and timestamp the package reads goes through
  `recensio.clock`; a test fails if a module reads the system time directly.
- Docs: tracing (content default, semantic conventions, telemetry
  backends, per-ledger telemetry), a new Logging page, a new Extending
  Recensio page (clock and timer, lifecycle, defaults, the seams), and
  "Writing your own adapter" in the integrations guide.

## [0.3.1] - 2026-12-27

> Query parser fixes for vague and relative dates: "early 2011", seasons, decades, calendar "N years ago", and history phrases such as "just before it was last amended" or "two amendments ago"

### Why

A benchmark of questions that state today's date and ask at a vague or
relative time ("thirteen years ago", "in early 2011", "just before it was
last amended", "two amendments ago") found the query parser trailing a
standard date parser. Document titles with a year were refused, pronouns
were not understood, `resolve_relative` used changes made after the stated
today, "the version before the current one" read as now, "in the spring of
2015" became the whole year, "amended in 2018" became the time asked about,
and "N years ago" counted 365-day years.

On held-out questions, phrased differently from those the fixes were
written against, date resolution is now 0.43, against 0.33 for a standard
date parser and 0.25 for 0.2.4 (0.3.0's parser is the same as 0.2.4's).

### API changes

- Added: `resolve_relative(parsed, ledger, scope=None, *, today=None)`:
  only changes on or before `today` count (default: `parsed.today`; with
  neither, every change, as before).
- Added: `ParsedQuery.today`, the parser's `today` if it was given one.
- Changed: `resolve_change(t, dates, *, today=None, first=None)`; was
  `resolve_change(t, dates)`. `first` is the document's first version date,
  for "the original version". A change it cannot find (none by `today`,
  none in the year named) returns `t` unresolved.
- Added: `TimeExpr.change`, `TimeExpr.year` and `TimeExpr.shift` (which
  change a history phrase names, and the span from it) and the
  `TimeExpr.middle` property (the middle day of a range).
- Changed: a history phrase with a pronoun or no name ("before it changed")
  gives a `before_change` expression with `document=None`; it used to give
  no expression. `resolve_relative` resolves it with the one document the
  question names; the `change_dates` hook leaves it unresolved.
- Changed: with a parser `today`, the `change_dates` hook counts only
  changes on or before it.
- Removed: none.

### Changes

- "N years ago" (and months, decades) counts calendar years, so three years
  before 29 February 2016 is 28 February 2013, not 1 March; counts may be
  words ("thirteen", "twenty-one", "a couple of"); "N years back" reads as
  "ago"; "at present" as now.
- "early / mid / late 2011", "mid-2011", seasons ("the spring of 2015",
  northern-hemisphere meteorological), "the start / beginning / middle /
  end of 2011" and decades ("the 2010s", "the late 2000s") are ranges of
  their own instead of the whole year or nothing.
- History phrases ("before the last change to Finance Act 2003 - Part 9",
  "just before it was last amended", "the version before the current one",
  "the previous version", "two amendments ago", "shortly before its 2018
  amendment", "right after X was amended in 2018", "six months after its
  first amendment", "the original version", "when it first came into
  force") parse, with titles that hold a year, pronouns and no name;
  "latest", "current" and an amendment's year inside them are not read as
  the time asked about.
- `resolve_relative` finds a document by the title or key a reference
  holds, or, for a pronoun or no name, by the single title or key the
  question names elsewhere; it ignores changes after today.
- Docs: the query guide lists the new phrases, which date of a range to
  use (`as_of` is the last day; `middle` for one date that stands for a
  vague period), the history fields and `today` in `resolve_relative`.

## [0.3.0] - 2026-12-27

> Safe `wrap` defaults (your retriever's ranking, filter pushed down when it can), property-tested guarantees, Qdrant, LanceDB, pgvector, LangChain and LlamaIndex integrations, faster cached searches with published performance numbers, agent tools for any tool-calling loop, a quickstart and honest guidance on when you need Recensio

### Why

Benchmarks showed the old `wrap` default (fusing the host retriever with
the ledger's exact and BM25 channels, then filtering) could do worse than
the store's own date filter. Ranking the right document and version first,
retrieval only: on UK legislation, where many versions are near-identical,
fusion scored 0.706 against 0.784 for the date filter (a significant drop),
and on news (StreamingQA) 0.730 against 0.790 (also significant). Fusion
helped on one of three datasets (software documentation: 0.573 against
0.523). `wrap` with filtering only and the filter pushed into the store
tied with or beat the date filter every time (0.796, 0.788, 0.530). A user
who calls `ledger.wrap(retriever)` with no options should never do worse
than filtering the store by date, so that is now the default, and fusion is
opt-in.

New users had no short path from `pip install` to a working point-in-time
search on their own retriever, and no measured answer to "is my store's date
filter enough?". The docs site had no sitemap, canonical links or per-page
descriptions, so search engines indexed it poorly and link previews showed
the same line on every page.

Recensio should drop into the vector stores and frameworks people already
run. Until now only Chroma had a sink, and Qdrant and SQL had filter
translators but no way to write records or serve `wrap`, so adopting
Recensio on Qdrant, LanceDB or Postgres meant writing that glue by hand. The
LangChain retriever took its point in time only at construction, and
LlamaIndex had nothing.

No performance figures existed. A benchmark of search overhead, ingestion and
scaling found that `Ledger.search`, `wrap` and `post_filter` rebuilt the
corpus and its indexes on every call. A fused `wrap` search took 276 ms at 10k
records and `Ledger.search` took 937 ms.

The MCP tools were only reachable through an MCP client. An application
that runs its own agent loop (an OpenAI-compatible or Anthropic tool-calling
loop, or a benchmark harness) had to rebuild the tool schemas and call the
handlers by hand. `recensio.agent_tools` gives the same tools as plain tool
definitions and one dispatcher.

### API changes

- Added: `pushdown="auto"` on `Ledger.wrap`, `recensio.retrieval.pipeline.external` and `External`: push the filter when the retriever's `search` accepts `where` and a translator is known, else post-filter.
- Added: `recensio_translate`, an attribute a retriever may set (a callable, or "chroma", "elasticsearch", "qdrant", "recensio") to declare the filter language its `where` takes.
- Added: `translate=` also accepts those dialect names; `recensio.filters.translator`, `recensio.filters.native` and `recensio.filters.TRANSLATORS`.
- Added: `WrappedRetriever.describe()`; `External.translator`, `External.pushable`, `External.mode()`.
- Changed: `Ledger.wrap(retriever, *, with_ledger=False, pushdown="auto", ...)`; the defaults were `with_ledger=True, pushdown=False`. Pass `with_ledger=True` for the old fusion.
- Changed: `recensio.retrieval.pipeline.external(retriever, *, with_ledger=False, pushdown="auto", ...)`; the defaults were `with_ledger=True, pushdown=False`. `External` keeps `pushdown=False`.
- Changed: `recensio.filters.to_sql` passes rows whose field is NULL for `ne` and `nin` (the WHERE text changes).
- Changed: `Record.from_flat` reads `rc_valid_to` 0 (closed to nothing) as an empty interval, never in force; before, it read as open.
- Added: extras `qdrant` (`qdrant-client`), `lancedb` (`lancedb`), `pgvector`
  (`psycopg[binary]`) and `llamaindex` (`llama-index-core`). Each adapter
  imports its client lazily, so the core gains no dependency.
- Added: `recensio.adapters.qdrant`: `QdrantSink(client, collection, embedder,
  *, text_key="text", vector_name=None)`, `QdrantIndex`, `QdrantRetriever`
  (`async search(query, k, where=None)`), `to_qdrant_filter(f)` and
  `point_id(record_id)`.
- Added: `recensio.adapters.lancedb`: `LanceDBSink(db_or_table, embedder,
  name="recensio", *, columns=None)`, `LanceDBIndex`, `LanceDBRetriever` and
  `to_lancedb(f)` (a LanceDB `where` string).
- Added: `recensio.adapters.pgvector`: `PgVectorSink(conn, embedder,
  table="recensio_records")`, `PgVectorIndex` (with `create_table(dimensions,
  extension=True)`), `PgVectorRetriever` and `to_pgvector(f)` (a WHERE
  fragment with `%s` placeholders and its parameters).
- Added: `recensio.adapters.llamaindex`: `RecensioRetriever(ledger=None, *,
  wrapped=None, k=6, as_of=None, known_at=None, scope=None, pipeline=None)`, a
  LlamaIndex `BaseRetriever` with `at(as_of=..., known_at=..., scope=...,
  k=...)`, and `to_node(hit, as_of=None, known_at=None)`.
- Added: each store retriever declares its filter translator as
  `retriever.translate`, its dialect as `retriever.where_dialect`, and
  `recensio_translate = "recensio"` (it translates a `recensio.filters`
  tree itself), so `wrap`'s `pushdown="auto"` pushes the filter into it.
- Changed: `recensio.adapters.langchain.RecensioRetriever` takes `as_of`,
  `known_at`, `scope` and `k` per call (`ainvoke(query, as_of=...)`, or as
  configurable fields), and `ledger` is optional when `wrapped` is given.
  `to_document(hit, as_of=None, known_at=None)` gains the two optional
  arguments.
- Removed: none.

- Added: `recensio.agent_tools` with `openai_tools(names=None, *, read_only=True)`,
  `anthropic_tools(names=None, *, read_only=True)`,
  `await call(ledger, name, arguments, *, read_only=True, raise_errors=False, **options)`,
  `AgentTools(ledger, *, names=None, read_only=True, **options)` (`.openai()`,
  `.anthropic()`, `await .call(name, arguments, *, raise_errors=False)`),
  `parameters(name)`, `description(name)`, `tool_names(read_only=True)`,
  `SYSTEM_PROMPT`, `DATE_NOTE` and the `UnknownTool` error.
- Changed: `INSTRUCTIONS` and `DESCRIPTIONS` now live in `recensio.mcp.tools`
  (no MCP dependency); `recensio.mcp.server` still exports both.
- Removed: none.

### Changes

- `ledger.wrap(retriever)` returns your retriever's hits in its own order,
  only those in force. With `pushdown="auto"`, the point-in-time filter goes
  to the store as `where=` when its `search` accepts `where` and a
  translator is known (`translate=`, or the retriever's
  `recensio_translate`); otherwise `k * oversample` candidates are asked for
  and those not in force dropped. If the store raises on the pushed filter,
  `"auto"` warns and post-filters from then on. `pushdown=True` still raises
  for a store without `where`; `pushdown=False` always post-filters. Every
  hit is still checked afterwards, and `known_at` searches still never push
  down. `describe()` reports the mode and where the filter runs.
- The cost optimizer pushes the filter into an `"auto"` store only when a
  translator is known.
- Fixed: a store kept by `ChromaSink` closes a withdrawn or rewritten
  interval to nothing (`rc_valid_to` 0) instead of deleting it; read back
  from a hit's metadata that meant "open", so a post-filtered `wrap` (and
  `Ledger.post_filter`) returned a withdrawn version's text. Such a record
  now reads as an empty interval. Found by the new property tests.
- Property-based tests (`hypothesis`, a dev dependency) generate random
  histories with backdated corrections and withdrawals and check every
  search against `Ledger.resolve`.
- The Chroma example's host retriever declares `recensio_translate =
  "chroma"`, so `wrap` pushes the date filter into the collection.
- Docs: the new `wrap` defaults and when to turn fusion on.
- New guides: Quickstart in 5 minutes (install, two versions, `as_of`,
  `known_at`, wrapping a Chroma retriever), When do you need Recensio? (when a
  date filter is enough and when it is not, from the VersionQA and
  StreamingQA benchmarks; filter mode first, keyword fusion only after
  measuring) and Recipes (withdraw a wrong version, record a backdated
  correction, attest an answer).
- `tests/test_docs_snippets.py` runs every Python snippet on the quickstart
  and recipes pages and checks the output each one shows.
- Docs site: `sitemap.xml` and `robots.txt`, a meta description, canonical
  link, Open Graph and Twitter card (with a 1200x630 preview image) on every
  page, and `SoftwareSourceCode`/`SoftwareApplication` JSON-LD on the landing
  page. Guides without a summary line (evaluation, query, tracing) got one;
  the overview and changelog pages got descriptions.
- Search-engine ownership tokens can be set with the `GOOGLE_SITE_VERIFICATION`
  and `BING_SITE_VERIFICATION` repository variables, which the docs workflow
  passes to the build.
- The landing page title keeps "AI" in capitals.
- Qdrant, LanceDB and pgvector each get a sink (records upserted with the
  `rc_*` metadata, closed rather than deleted, deleted only on purge and
  evict), a `VectorIndex` for `Dense` channels, a retriever for
  `ledger.wrap(retriever, pushdown=True, translate=retriever.translate)` and
  a filter translator. Retrievers accept a `recensio.filters` tree or a
  filter in the store's own dialect. Sinks and retrievers take an embedder
  or any function `texts -> vectors`.
- `to_pgvector` binds every value (and JSONB key) as a parameter; `to_lancedb`
  writes checked SQL literals with quotes escaped and backtick-quoted
  columns. Both keep rows without a field for `ne` and `nin`, as `matches`
  does.
- `recensio.filters.to_sql` writes `ne` and `nin` as `(col IS NULL OR ...)`:
  SQL's `<>` and `NOT IN` alone dropped rows without the field, so a record
  with no basis lost the `"*"` date of a per-basis `as_of` (as in `matches`,
  a missing field now passes).
- `recensio.filters.to_qdrant` now writes `nin` as `must_not` + `match.any`.
  Qdrant's `match.except` dropped points without the field, so a record with
  no basis lost the `"*"` date of a per-basis `as_of`.
- LangChain documents and LlamaIndex nodes carry the citation, version,
  validity dates and the `as_of` / `known_at` the search answered for. The
  LlamaIndex LLM view shows only the citation. Sync `invoke` / `retrieve`
  work inside a running event loop.
- New guide, Integrations (`docs/integrations.md`), with a runnable snippet
  per integration, in the docs site nav; the new modules are in the API
  reference.
- `Ledger.search` (without an optimizer), `WrappedRetriever.search` and
  `Ledger.post_filter` reuse the corpus cached for the current epoch, as the
  optimizer path already did. Every write starts a new epoch, so a search
  after a write still sees it. At 10k records a fused `wrap` search drops
  from 276 ms to 18 ms and `Ledger.search` from 937 ms to 199 ms (medians).
- `benchmarks/perf/run.py`: a seeded benchmark of raw Chroma queries,
  `wrap` in each mode, `Ledger.search`, ingestion into `MemoryStore` and
  SQLite, and the Chroma sink, at 1k, 10k and 100k records. Results are in
  `benchmarks/perf/results/`.
- A Performance page in the docs: the method, the machine, the results and
  the costs found but not yet fixed (the point-in-time mask for the ledger's
  own channels, the in-memory dense index, rebuilding after a write).

- `recensio.agent_tools` exposes the MCP server's read tools (and, with
  `read_only=False`, its write tools) as JSON-schema tool specs in the
  OpenAI function format and the Anthropic tool format. The schemas come
  from the `RecensioTools` handler signatures; optional arguments are plain
  typed properties (no nullable unions), which every function-calling API
  accepts. Descriptions are the server's, plus a note on every tool that
  takes `as_of` or `known_at` to pass the date the question is about.
- `call` / `AgentTools.call` validate the arguments (a dict or the model's
  JSON string; numbers given for version references are accepted) and run
  the same `RecensioTools` handlers the MCP server registers. An unknown
  tool, invalid arguments or a ledger error come back as
  `{"error": "Type: message"}` for the model to correct, or raise with
  `raise_errors=True`.
- The MCP server's behaviour, tools, schemas and descriptions are
  unchanged.
- Docs: "Use from any agent loop" on the agents page, with a minimal
  tool-calling loop.

## [0.2.4] - 2026-12-26

> `known_at` fixes for wrapped retrievers

### Why

The knowledge-time benchmark showed that a wrapped retriever searched with
`known_at` could still return text recorded after `known_at` (a correction
made later), below rank 1, and that 0.2.3's filter pushdown made it miss the
text that was in force as known then. Both broke the promise that a search
"as known at" a time answers only from what was recorded by then.

### API changes

None. Searches without `known_at` are unchanged.

### Changes

- A wrapped retriever searched with `known_at` drops hits the ledger governs
  but that the snapshot known at `known_at` lacks, so text recorded later (a
  correction made after `known_at`) is no longer returned. Hits the ledger
  does not govern still follow `unknown`.
- `wrap(pushdown=True)` (and an `External` channel with pushdown) no longer
  pushes the filter into the store when `known_at` is given. The store holds
  validity as known now, so a version superseded later by a backdated
  correction would be filtered out although it was in force as known then;
  those searches post-filter instead.

## [0.2.3] - 2026-12-26

> Filter pushdown in `wrap`

### Why

A benchmark on versioned UK legislation showed `wrap` ranking the right document first less often than the same store with a metadata filter. `wrap` asked the host for `k * oversample` candidates and dropped those not in force afterwards; when many versions share near-identical text, superseded copies filled those slots. Pushing the filter into the store removes the gap.

### API changes

- Added: `pushdown` and `translate` keyword arguments on `Ledger.wrap(retriever, *, pushdown=False, translate=None, ...)`.
- Added: the same two keyword arguments on `recensio.retrieval.pipeline.external(retriever, *, pushdown=False, translate=None, ...)`.
- Changed: none. Defaults keep the previous behaviour.
- Removed: none.

### Changes

- `Ledger.wrap(retriever, pushdown=True, translate=...)` passes the
  point-in-time filter to the host store as `where=` (in the store's own
  dialect through `translate`, e.g. `recensio.filters.to_chroma`), so the
  store ranks only records in force instead of returning `k * oversample`
  candidates that are filtered afterwards. Superseded copies no longer take
  candidate slots, which matters when many versions share near-identical
  text. Every hit is still checked afterwards; the default stays
  post-filtering, and `pushdown=True` with a store whose `search` takes no
  `where` raises `ValueError`. `recensio.retrieval.pipeline.external` takes the
  same two options.

## [0.2.2] - 2026-12-24

> PyPI page fixed

### Why

The PyPI project page showed broken images and raw diagram code, and its summary read poorly. This release fixes the published description only.

### API changes

None.

### Changes

- PyPI description: a plain project page (`README.pypi.md`) with absolute
  links and no diagrams, a shorter summary, and classifiers for supported
  Python versions and topics. The GitHub README is unchanged.
- Docs, README, site and error messages install from PyPI
  (`pip install recensio`); the GitHub install stays as the development
  version. The docs site home page shows `pip install recensio` in the hero.
- No code changes from 0.2.1.

## [0.2.1] - 2026-12-24

> On PyPI

### Why

Make Recensio installable with `pip install recensio`: first PyPI release, published automatically from release tags.

### API changes

None.

### Changes

- First release on PyPI (`pip install recensio`). Project links (homepage,
  documentation, changelog, issues) in the package metadata. Releases are
  published from GitHub Actions with PyPI trusted publishing when a `vX.Y.Z`
  tag is pushed. No code changes from 0.2.0.

## [0.2.0] - 2026-12-24

> Snapshot ranking, EXPLAIN, MCP, Studio

### Why

A search at a past date could rank superseded or not-yet-valid copies above the version in force, and nothing explained how a search ran. This release makes retrieval at a date rank like an index of that date's snapshot, adds planned searches with EXPLAIN, and opens Recensio to agents and tooling: MCP, Studio, tracing and evaluation.

### API changes

- Added: `optimizer=` on `Ledger.search`, `Pipeline.search`, `HybridRetriever` and `evaluate`; `Ledger(optimizer=...)`.
- Added: `recensio.plan` (`Plan`, `Decision`, `Preset`, `Tuned`; optimizers `"rule"`, `"cost"`, `"legacy"`, `"fast"`, `"balanced"`, `"audit-exact"`), `Ledger.explain(..., analyze=False)`, `recensio.plan.tune.tune` and `python -m recensio.eval tune`.
- Added: `recensio.query.stopwords.QuestionWords`; `Pipeline(query_rewrite=..., filter_stage=..., dedupe=...)`; `RRF(tiebreak=...)`; `BM25(prefilter=...)`, `Exact(prefilter=...)`; `Dedupe`; `Hit.duplicates`; `Hit.citation()`.
- Added: `External(retriever, pushdown=..., translate=...)`; `attest(..., plan=...)`; `Ledger.epoch`; `Ledger.corpus(cached=True)`; `segment.Windows` and `windows=` on `Ledger`, `Corpus` and `HybridRetriever`.
- Added: `recensio.tracing.instrument(..., capture_content=..., backends=...)`; `recensio.studio` (`mount_studio`); `recensio.query` (`ExpandingRetriever`); `recensio.eval` (`evaluate`, `temporal_probes`, `assert_no_regression`); `Pipeline.search(..., trace=SearchTrace())`; `SqlEdgeSink`; `recensio.impact.impact` and `ImpactReport`.
- Added: MCP tools `list_scopes` and `list_documents`; `build_server(..., scopes=...)`; `recensio.mcp.tools.scope_counts`; `python -m recensio.mcp` options `--chroma`, `--collection`, `--embedder`, `--prefix`, `--write`, `--key-env`.
- Changed: the point-in-time filter applies to each channel before fusion, and BM25 and Exact push it down, so rankings at a date change (`prefilter=False` restores the old candidates).
- Changed: equal RRF scores break on normalised channel scores before the record id; repeated passages are collapsed by default; long records are searched as windows by default.
- Removed: the `chroma` extra (install `chromadb` yourself).

### Changes

- Planned searches with `EXPLAIN` (`recensio.plan`). `optimizer=` on
  `Ledger.search`, `Pipeline.search`, `HybridRetriever` and `evaluate`
  (`Ledger(optimizer=...)` sets a default) plans the search. The options:
  - `"rule"`: the filter pushed into every channel that takes it; exact
    skipped when the query names no entity; question words and list
    markers dropped from the text channels' query; the built-in hashing
    embedder's dense weight halved; repeats collapsed.
  - `"cost"`: rule, plus depth from in-force selectivity, a soft
    `latency_budget_ms` that lowers depth and never drops a channel,
    per-channel estimates learned from its own searches, and filter
    pushdown into external stores that take `where=`.
  - `"legacy"`: the ranking before per-channel filtering.
  - the presets `"fast"`, `"balanced"` and `"audit-exact"`, each
    overridable with `Preset(name, **settings)`.
  - a tuned profile.

  Every choice is a `Decision` in the plan.
  `ledger.explain(...)` returns the `Plan`; `str(plan)` is EXPLAIN and
  `to_dict()` is JSON. `analyze=True` runs it and attaches per-channel
  depth, hits and time, rounds, dropped, collapsed and the hits.
  `plan.fingerprint` identifies everything that can change results. A
  `recensio.plan` span and `plan.*` attributes on the search span record
  it. With no optimizer (the default) nothing is planned and results are
  unchanged.
- Tuned profiles. `python -m recensio.eval tune` (or `recensio.plan.tune.tune`)
  splits a golden set into dev and test by document, deterministically. It
  runs coordinate ascent over RRF weights, `rrf_k`, oversample and the
  dedupe threshold on dev only, maximising nDCG@k (MRR reported) with zero
  temporal violations and no more repeats than at the start. The result is
  a JSON profile with dev and test metrics, split ids, a golden hash and a
  corpus fingerprint. `Tuned` warns on another corpus, and `evaluate`
  refuses a profile's own dev queries. One global profile;
  `ProfileSettings.by_intent` is reserved.
- `recensio.query.stopwords.QuestionWords`, usable without a planner as
  `Pipeline(query_rewrite=QuestionWords())`. `Pipeline(filter_stage="fused")`
  and `RRF(tiebreak="id")` give the old filter placement and tie order.
- Validity masks, and with them BM25 snapshot statistics, are cached per
  revision boundary rather than per date. `ledger.epoch` and
  `ledger.corpus(cached=True)` share one corpus between planned searches
  until the next write.
- `External(retriever, pushdown=True, translate=...)` passes the
  point-in-time filter to a store whose `search` takes `where=`.
- Evidence bundles can carry the search plan (`attest(..., plan=...)`), and
  each hit segment lists the repeats collapsed into it (`duplicates`). Both
  are covered by the digest and left out while empty, so older bundles
  still verify.
- `evaluate(..., optimizer=...)` and `run --optimizer`. Reports name the
  optimizer and profile, and each query records its plan fingerprint.
- Retrieval at a date ranks as an index of that date's snapshot would. The
  point-in-time filter now applies to each channel's list before fusion,
  and BM25 and the exact channel push it down: BM25 scores only records in
  force, with the snapshot's document count, frequencies and mean length.
  Superseded and not-yet-valid copies no longer take ranks from the version
  in force, and a past ranking no longer depends on later text. The trace
  still lists what was withheld (`Dropped.stage == "pushdown"`, from an
  unfiltered lexical probe that runs only when tracing). This changes
  rankings; `BM25(prefilter=False)` and `Exact(prefilter=False)` restore
  their old candidate generation.
- Equal RRF scores break on the weighted sum of min-max normalised channel
  scores before the record id.
- `Dedupe` (on by default; `Pipeline(dedupe=None)` turns it off) collapses
  repeated passages after the filter: the same normalised text, or token-set
  Jaccard >= 0.9. One hit stands for the group at its best rank (with no
  `as_of`, the open, latest copy), keeps every channel that found a copy,
  and lists the others in `Hit.duplicates`. Rounds record `collapsed`, and
  a `recensio.dedupe` span reports it.
- Long records are searched as windows: the corpus cuts records over 1000
  characters (`segment.Windows`) into overlapping windows that end at
  sentence ends, keeping the whole record's validity, version and segment,
  plus `window_of` and `start` / `end` offsets (`rc_window_of`, `rc_start`,
  `rc_end`). Ledger segments, versions and sinks are unchanged;
  `Corpus.record(id)` still finds whole records. `windows=None` on
  `Ledger`, `Corpus` and `HybridRetriever` turns it off.
- `Hit.citation()`: document key and id, version number and id, the date
  the text took effect, segment id and character span, the same from every
  channel. External hits known to the corpus take the ledger's provenance.
  The LangChain document, MCP hit, tracing documents and eval hit views
  carry `start`, `end` and `window_of`.
- `examples/quality/`: a small deterministic ledger and golden set for
  duplicates, a long one-line document and grounding, run through
  `python -m recensio.eval` or as a test.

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

> First release

### Why

First release: a bitemporal ledger for document revisions, so retrieval returns the text in force on a date (and as known at a time) instead of whatever version ranks highest.

### API changes

Initial public API: `Ledger`, segmenters (`Lines`, `Paragraphs`, `ExternalChunks`), sinks (`CallbackSink`, `IndexSink`, `ChromaSink`), filter translators, `post_filter`, `wrap`, retrieval channels and presets, `HybridRetriever`, stores (`MemoryStore`, `SqlAlchemyStore`) and the optional FastAPI router.

### Changes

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
