# Retrieval

> The composable hybrid pipeline: exact, BM25, dense and graph channels, fusion and point-in-time filtering.
>
> [← Back to the README](../README.md)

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
