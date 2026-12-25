# Retrieval

> The composable hybrid pipeline: exact, BM25, dense and graph channels, fusion and point-in-time filtering.
>
> [← Home](index.md)

## Read side: a composable pipeline

```python
from recensio import Pipeline, Exact, BM25, Dense, Graph, RRF, PointInTime, HashingEmbedder

pipe = Pipeline(
    channels=[Exact(), BM25(), Dense(HashingEmbedder()), Graph(hops=2, decay=0.5)],
    fuse=RRF(k=60, weights={"exact": 2.0, "lexical": 1.0, "dense": 1.0, "graph": 0.7}),
    filter=PointInTime(),
)
hits = await ledger.search("C1", as_of=as_of, pipeline=pipe)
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
- `External(retriever, pushdown=False|True|"auto", translate=None)`: any
  existing RAG. With `"auto"`, the point-in-time filter goes to the store as
  `where=` when its `search` accepts `where` and a translator is known
  (`translate`, or the retriever's `recensio_translate`); otherwise hits are
  filtered afterwards. A `known_at` search is always filtered afterwards.
  `ledger.wrap(retriever)` is this channel alone with `"auto"`;
  `wrap(..., with_ledger=True)` adds `Exact` and `BM25` and fuses them. See
  [When to turn fusion on](integration.md#when-to-turn-fusion-on).

There are two presets: `linear()` (exact, BM25 and dense) and `hybrid_graph()`
(the same plus graph). `hybrid_graph()` is the default for `ledger.search`.
Each channel is asked for `k * oversample` candidates. If the filter and
collapsing repeats leave too few, the channels are asked again, deeper.
Every hit says `why` it was found and which version it came from.

### Ranking at a date

A search `as_of` a date ranks as an index holding only the snapshot in force
on that date would. Superseded and not-yet-valid records never take a rank
from the version that answers, and no ranking at a past date depends on text
written later:

- BM25, `Exact` and `Dense` push the point-in-time filter down
  (`prefilter=True`). BM25 scores only the records in force, with that
  snapshot's document count, term frequencies and mean length.
- Each channel's list is filtered again before fusion, so the rank RRF sees
  is a rank among records in force. This covers `External` and your own
  channels too.
- Equal RRF scores (mirrored ranks across channels) break on the weighted sum
  of each channel's min-max normalised score, then on id.

### Repeated passages

After the filter, `Dedupe(near=0.9)` folds hits whose text is the same after
normalising case and whitespace, or whose token sets have a Jaccard
similarity of at least `near`, into one hit at the group's best rank. That
covers a line repeated within a document or across documents, a segment
removed and restored, and, with no `as_of`, a paragraph that changed by a
word between versions. With a date, the best-ranked copy (all are in force)
stands for the group. With no date, the open copy wins, then the latest. The
hit keeps every channel that found any copy and lists the absorbed ids in
`hit.duplicates`, so each copy can still be cited. `Pipeline(dedupe=None)`
(or `linear(dedupe=None)`, `HybridRetriever(dedupe=None)`) turns it off, and
`Dedupe(near=None)` folds exact repeats only. This is the same rule the
evaluation harness uses for `duplicate_rate`.

### Long records: windows

A segment is the unit of change, so a document whose text does not split
(one line of many thousand characters, as a converted file can arrive) is
one segment. For retrieval, the corpus cuts any record longer than
`Windows.max_chars` (1000) into windows overlapping by a tenth. Cuts fall at
the end of a sentence where possible, else at whitespace. Each window has
the validity, version and segment of its whole record, plus `window_of` and
its `start` / `end` offsets in the segment's text, and its id is
`{record id}@{start}`. The ledger's segments, versions and sinks are
unchanged; `corpus.record(id)` still finds the whole record, so filters,
`post_filter` and an external hit by whole id keep working. Pass
`Ledger(..., windows=Windows(max_chars=..., overlap=...))`, or `windows=None`
to search whole records. `HybridRetriever` and `Corpus` take the same
argument.

### Citing a hit

`hit.citation()` returns a `Citation`: `document_key`, `document_id`,
`version_number`, `version_id`, `effective_from` (the date the text took
effect, the record's `valid_from`), `valid_to`, `segment_id`, and `start` /
`end`, the character span in the stored segment, so
`segment.text[start:end] == hit.text`. It is None for a hit the ledger does
not know. `str(citation)` reads `policy:refunds v2, in force from
2025-06-01, segment 9f2c... chars 0-120`. Every channel returns the same
fields. An external hit whose id the corpus knows takes the ledger's
provenance rather than whatever its store kept. The LangChain document, the
MCP hit, tracing's documents and the evaluation report's hits carry them
too.

### Planned searches

`optimizer=` on `ledger.search`, `Pipeline.search` and `HybridRetriever`
plans the search: `"rule"`, `"cost"`, the presets `"fast"`, `"balanced"`
and `"audit-exact"`, `"legacy"` (the ranking before per-channel filtering),
or a tuned profile. `ledger.explain(...)` prints the plan, and with
`analyze=True` runs it and shows actuals. With no optimizer (the default),
the pipeline runs as given. Pipelines also take
`query_rewrite=QuestionWords()` (drop question words and list markers from
the text channels' query) and `filter_stage="fused"` (the old post-fusion
filter). See [Optimizers, presets and EXPLAIN](optimizers.md).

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
