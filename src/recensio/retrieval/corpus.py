"""A corpus of records, with the lexical, entity and graph indexes over it.

Any host can build one from its own records (worked examples, FAQs, chunks
with validity); the ledger builds one per scope from its versions.
"""

from typing import Iterable, Mapping

from recensio.extract import QUERY, EntityExtractor, Extraction, RegexExtractor
from recensio.filters import AsOf, Filter, matches, point_in_time
from recensio.graph import Edge, KnowledgeGraph
from recensio.records import Record
from recensio.retrieval.bm25 import BM25, Tokenizer
from recensio.retrieval.embed import Embedder
from recensio.retrieval.index import BruteForceIndex


class Corpus:
    def __init__(
        self,
        records: Iterable[Record],
        *,
        extractor: EntityExtractor | None = None,
        tokenizer: Tokenizer | None = None,
        overlaid: Mapping[str, Iterable[str]] | None = None,
        extra_edges: Iterable[Edge] = (),
        basis_field: str = "basis",
        extraction_cache: dict[str, Extraction] | None = None,
    ) -> None:
        self.records: dict[str, Record] = {r.id: r for r in records}
        self.extractor = extractor or RegexExtractor()
        self.tokenizer = tokenizer or Tokenizer()
        # scope -> documents it overlays (their global records are hidden from it)
        self.overlaid = {s: set(d) for s, d in (overlaid or {}).items()}
        self.extra_edges = list(extra_edges)
        self.basis_field = basis_field
        self._extractions = extraction_cache if extraction_cache is not None else {}
        self._bm25: BM25 | None = None
        self._graph: KnowledgeGraph | None = None
        self._dense: dict[str, BruteForceIndex] = {}

    def __len__(self) -> int:
        return len(self.records)

    @property
    def bm25(self) -> BM25:
        if self._bm25 is None:
            self._bm25 = BM25.build(
                ((r.id, r.text) for r in self.records.values()), self.tokenizer
            )
        return self._bm25

    @property
    def graph(self) -> KnowledgeGraph:
        if self._graph is None:
            g = KnowledgeGraph.from_records(
                self.records.values(), self.extractor, self._extractions
            )
            g = KnowledgeGraph(g.edges + self.extra_edges)
            self._graph = g
        return self._graph

    def query_entities(self, text: str, ancestors: bool = False) -> list[str]:
        """Entities the query names; with `ancestors`, then their hierarchy
        parents (from the query's own links and the corpus graph), nearest first."""
        extraction = self.extractor.extract(text, QUERY)
        out = [m.entity for m in extraction.mentions]
        if not ancestors:
            return out
        parent = {
            link.dst: link.src
            for link in extraction.links
            if link.relation == "parent_of"
        }
        for entity in list(out):
            node = entity
            while node in parent:
                node = parent[node]
                if node not in out:
                    out.append(node)
            for above in self.graph.ancestors(entity):
                if above not in out:
                    out.append(above)
        return out

    def filter(self, as_of: AsOf, scope: str | None) -> Filter:
        return point_in_time(
            as_of,
            scope,
            self.overlaid.get(scope, ()) if scope else (),
            self.basis_field,
        )

    def valid(self, record: Record, f: Filter | None) -> bool:
        return matches(f, record.flat())

    async def dense_index(self, embedder: Embedder) -> BruteForceIndex:
        index = self._dense.get(embedder.name)
        if index is None:
            index = BruteForceIndex()
            records = list(self.records.values())
            if records:
                vectors = await embedder.embed([r.text for r in records])
                await index.upsert(
                    [r.id for r in records],
                    vectors,
                    [r.text for r in records],
                    [r.flat() for r in records],
                )
            self._dense[embedder.name] = index
        return index
