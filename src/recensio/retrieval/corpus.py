"""A corpus of records, with the lexical, entity and graph indexes over it.

Any host can build one from its own records (worked examples, FAQs, chunks
with validity); the ledger builds one per scope from its versions.

Records longer than `windows.max_chars` are searched as bounded, overlapping
windows (see `recensio.segment.Windows`): `records` holds the windows, each
with the validity, version and segment of its whole record, `window_of` and
its offsets; `record(id)` finds a window or a whole record by id.
"""

from bisect import bisect_right
from datetime import date
from typing import Any, Iterable, Mapping

from recensio import tracing
from recensio.extract import QUERY, EntityExtractor, Extraction, RegexExtractor
from recensio.filters import AsOf, Filter, matches, point_in_time
from recensio.graph import Edge, KnowledgeGraph, rec_node
from recensio.records import Record, date_int
from recensio.retrieval.bm25 import BM25, Tokenizer
from recensio.retrieval.embed import Embedder
from recensio.retrieval.index import BruteForceIndex
from recensio.segment import Windows

DEFAULT_WINDOWS = Windows()
MASKS_KEPT = 64  # point-in-time masks cached per corpus (one per date and scope)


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
        windows: Windows | None = DEFAULT_WINDOWS,
    ) -> None:
        self.windows = windows
        # slot name -> ids of documents that have it (the ledger fills it)
        self.slot_index: dict[str, set[str]] = {}
        # whole records that were cut into windows, and their windows' ids
        self.whole: dict[str, Record] = {}
        self.windows_of: dict[str, list[str]] = {}
        self.records: dict[str, Record] = {}
        for r in records:
            spans = (
                windows.spans(r.text) if windows is not None and not r.window_of else []
            )
            if len(spans) <= 1:
                self.records[r.id] = r
                continue
            self.whole[r.id] = r
            parts = [r.window(s, e) for s, e in spans]
            self.windows_of[r.id] = [w.id for w in parts]
            self.records.update((w.id, w) for w in parts)
        self.extractor = extractor or RegexExtractor()
        self.tokenizer = tokenizer or Tokenizer()
        # scope -> documents it overlays (their global records are hidden from it)
        self.overlaid = {s: set(d) for s, d in (overlaid or {}).items()}
        self.extra_edges = [self._onto_windows(e) for e in extra_edges]
        self.basis_field = basis_field
        self._extractions = extraction_cache if extraction_cache is not None else {}
        self._bm25: BM25 | None = None
        self._graph: KnowledgeGraph | None = None
        self._dense: dict[str, BruteForceIndex] = {}
        self._masks: dict[Any, list[bool]] = {}
        self._mask_hits = 0
        self._bounds: list[int] | None = None
        self._mask_misses = 0

    def __len__(self) -> int:
        return len(self.records)

    def record(self, record_id: str) -> Record | None:
        """A searchable record (or window) by id, or a whole record that was
        cut into windows."""
        return self.records.get(record_id) or self.whole.get(record_id)

    def _onto_windows(self, edge: Edge) -> Edge:
        """An edge between whole records, re-attached to their first windows."""

        def node(n: str) -> str:
            ids = self.windows_of.get(n[4:]) if n.startswith("rec:") else None
            return rec_node(ids[0]) if ids else n

        src, dst = node(edge.src), node(edge.dst)
        if (src, dst) == (edge.src, edge.dst):
            return edge
        return Edge(
            src,
            edge.relation,
            dst,
            edge.record_id,
            edge.scope,
            edge.valid_from,
            edge.valid_to,
        )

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

    def mask(self, ctx: Any) -> list[bool] | None:
        """The validity mask for a channel context (its date, scope, overlays).

        Validity only changes at the dates records start or end, so every
        date between two such boundaries gets the same mask: it is cached
        by boundary, not by date, and a search on any day between two
        revisions reuses it (and BM25's snapshot statistics with it)."""
        f = ctx.filter()
        if f is None:
            return None
        key = (
            "pit",
            ctx.scope,
            tuple(sorted(ctx.overlaid)),
            ctx.basis_field,
            self._bucket(ctx.as_of),
        )
        return self._cached_mask(key, f)

    def _bucket(self, as_of: AsOf) -> Any:
        if as_of is None:
            return None
        if self._bounds is None:
            ends = set()
            for r in self.records.values():
                md = r.flat()
                ends.add(md["rc_valid_from"])
                ends.add(md["rc_valid_to"])
            self._bounds = sorted(ends)
        if isinstance(as_of, date):
            return bisect_right(self._bounds, date_int(as_of))
        return tuple(
            sorted(
                (basis, bisect_right(self._bounds, date_int(d)))
                for basis, d in as_of.items()
            )
        )

    def mask_stats(self) -> tuple[int, int]:
        """(hits, misses) of the mask cache."""
        return self._mask_hits, self._mask_misses

    def valid_mask(self, f: Filter | None) -> list[bool] | None:
        """For each record in BM25 order, whether `f` keeps it (cached per
        filter; None when there is no filter)."""
        if f is None:
            return None
        return self._cached_mask(repr(f), f)

    def _cached_mask(self, key: Any, f: Filter) -> list[bool]:
        mask = self._masks.get(key)
        if mask is not None:
            self._mask_hits += 1
            return mask
        self._mask_misses += 1
        mask = [matches(f, self.records[i].flat()) for i in self.bm25.ids]
        if len(self._masks) >= MASKS_KEPT:
            self._masks.pop(next(iter(self._masks)))
        self._masks[key] = mask
        return mask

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
                vectors = await tracing.embed(embedder, [r.text for r in records])
                await index.upsert(
                    [r.id for r in records],
                    vectors,
                    [r.text for r in records],
                    [r.flat() for r in records],
                )
            self._dense[embedder.name] = index
        return index
