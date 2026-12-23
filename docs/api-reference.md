# API reference

> The public classes and functions.
>
> [← Back to the README](../README.md)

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
