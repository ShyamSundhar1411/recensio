# Roadmap

What is planned for Recensio, in phases. A phase ships as one or more
releases; the [changelog](CHANGELOG.md) records what each release did. The
full design of every item is in [docs/design/next.md](docs/design/next.md).

Each phase has a status: `shipped`, `in progress`, `next` or `planned`. An item
is checked when it is released. New ideas go to the inbox at the bottom until
they are placed in a phase.

## Phase 1: Integrity and history

> Prove the history was not rewritten, and find where an answer changed.

Status: shipped

- [x] **Version hash chain**: every version commits to its parents' hashes, its ops and the hashes of its text, so a verified evidence bundle also proves the history it came from
- [x] **Bisect**: give a question and a check, and get the first version, date or moment where the answer flipped, in valid time or in knowledge time
- [x] **Range queries**: how something changed between two dates, as one list of transitions
- [x] **Adapter conformance suite**: one set of tests every vector store adapter must pass, run live where a store is available

## Phase 2: Facts and links

> Exact values and explicit dependencies, versioned like the text.

Status: in progress

- [x] **Typed fact slots**: named, typed values (numbers, flags, dates, text) on each version, with `get_slot` at any date and slot diffs between versions
- [x] **Slot retrieval**: questions about an exact value answered from the slot, not from similar text
- [x] **Document links**: explicit links between documents, optionally pinned to a version, that flag a document as stale when what it depends on changes
- [x] **Expiry**: a version can end on a date of its own (a promotion, a waiver, a temporary rule) without a later delete

## Phase 3: Sources

> Sync documents from where they live, with change detection.

Status: in progress

- [x] **Connector base and sync engine**: list and fetch per source; create, update, merge, delete and conflict rules in one place; incremental cursors
- [x] **Files**: a folder of text files, content hashes as revisions
- [ ] **Obsidian**: vaults on top of files, front matter as slots and dates, wikilinks as document links (needs Phase 2)
- [x] **Git**: a repository's history, commit by commit
- [x] **Notion**: pages and databases, blocks as keyed units (properties as slots with Phase 2)
- [x] **S3**: latest objects, or a versioned bucket's history
- [x] **Web pages**: terms, SLA and pricing pages, recorded only when their text changes
- [x] **Sync CLI and webhooks**: scheduled syncs from the command line, and an HTTP route a source can call

## Phase 4: Agents and safety

> Let agents work in isolation, merge safely, and check the timeline before they read it.

Status: in progress

- [ ] **Ephemeral branches**: a named, expiring set of changes across documents that searches can see before anything is published
- [ ] **Deterministic merge**: the same result whatever the order of parents, with conflict policies (last known wins, explicit priority, halt and flag), per segment and per slot
- [ ] **Timeline lint**: flags overlapping effective dates, contradictory slots across linked documents, backdated fixes that never take effect, stale links and expired rules (the slot, link and expiry rules come with Phase 2)
- [ ] **Redaction**: remove a segment's text from storage while its id, the version history and the hash chain stay verifiable
- [ ] **MCP upgrades**: date ranges and branches in search, slot diffs in version diffs, shorter tool descriptions

## Phase 5: Scale and portability

> Flat latency as history grows, and a ledger you can carry offline.

Status: planned

- [ ] **Interval pruning in the store**: search only the records in force, filtered by the database's own indexes, instead of an in-memory corpus of the whole history
- [ ] **Snapshot export**: a signed, self-contained bundle of the ledger as known at a moment, to mount read-only in tests, CI or an audit
- [ ] **More vector stores**: Elasticsearch and OpenSearch, Pinecone, Weaviate, Milvus

## Phase 6: More sources

> The places decisions actually get made.

Status: planned

- [ ] **API schema watcher**: OpenAPI and GraphQL schemas, with breaking changes and deprecations as slots and impact alerts
- [ ] **Issues and decision records**: Linear and GitHub issues linked to the specs and decision records they changed
- [ ] **Chat decisions**: pinned messages and decision channels from Slack and Discord
- [ ] **Confluence, Google Drive, SharePoint**

## Ideas inbox

Not yet placed in a phase.

- (empty)
