# Concepts

> Documents, segments, versions, the DAG and how resolution works.
>
> [← Home](index.md)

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
| `rc_window_of`, `rc_start`, `rc_end` | str / int / int | only on a retrieval window of a long record: the whole record's id and the window's character offsets in the segment's text |
| host fields | scalar | for example `basis` (see per-basis dates below), `kind`, `entity` |

The record id is `{doc}:{scope}:{segment}:{valid_from}`. In pgvector, Qdrant,
Pinecone, Elasticsearch or Weaviate, store the same fields as columns or as
payload. For JSONB, use `to_sql(filter, column=lambda f: f"metadata->>'{f}'")`.

**Per-basis dates.** Different parts of a record can be governed by
different dates: a contract's signing date for some clauses, its renewal date for
others. Give each record a `basis`, then pass
`as_of={"signed": d1, "renewal": d2, "*": fallback}`.
