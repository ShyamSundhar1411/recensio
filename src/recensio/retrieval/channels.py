"""Retrieval channels. Each returns a ranked list of hits for a query.

A channel is anything with `name` and `async retrieve(query, ctx)`. Channels
with `seeded = True` run after the others and see their fused hits in
`ctx.seeds` (the graph channel expands from them).
"""

import inspect
import logging
import warnings
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from recensio import tracing
from recensio.filters import AsOf, Filter, matches, translator
from recensio.graph import Edge
from recensio.logging import log_extra
from recensio.records import Record
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.embed import Embedder
from recensio.retrieval.hit import Hit
from recensio.retrieval.index import VectorIndex

logger = logging.getLogger(__name__)


@dataclass
class Context:
    corpus: Corpus | None = None
    as_of: AsOf = None
    scope: str | None = None
    known_at: datetime | None = None
    limit: int = 32
    seeds: list[Hit] = field(default_factory=list)
    basis_field: str = "basis"
    overlaid: frozenset[str] = frozenset()
    _filter: Filter | None = None
    _filter_built: bool = False

    def filter(self) -> Filter | None:
        if not self._filter_built:
            from recensio.filters import point_in_time

            self._filter = point_in_time(
                self.as_of, self.scope, self.overlaid, self.basis_field
            )
            self._filter_built = True
        return self._filter

    def record_valid(self, record: Record) -> bool:
        return matches(self.filter(), record.flat())


@runtime_checkable
class Channel(Protocol):
    name: str

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        ...


def _require(ctx: Context) -> Corpus:
    if ctx.corpus is None:
        raise ValueError("this channel needs a corpus in the context")
    return ctx.corpus


@dataclass
class Exact:
    """Structured lookup: the entities the query names (ids, codes, keys).

    Records that *define* a named entity rank first, then records that
    mention it, then the same for its ancestors in a hierarchy (a code's
    heading, then its chapter). Ties break on BM25. With `prefilter`, only
    records in force at `as_of` for the scope are candidates.
    """

    name: str = "exact"
    seeded: bool = False
    prefilter: bool = True
    uses_entities = True  # reads the query as given, even when it is rewritten

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        corpus = _require(ctx)
        ordered = corpus.query_entities(query, ancestors=True)
        if not ordered:
            return []
        graph = corpus.graph
        valid = corpus.mask(ctx) if self.prefilter else None
        lexical = dict(corpus.bm25.search(query, len(corpus), valid))
        if valid is not None:
            keep = {i for i, ok in zip(corpus.bm25.ids, valid) if ok}
        seen: set[str] = set()
        hits: list[Hit] = []
        for rank_group, entity in enumerate(ordered):
            for relation in ("defines", "mentions", "cites"):
                ids = [
                    i
                    for i in graph.records_for(entity, relation)
                    if i not in seen
                    and i in corpus.records
                    and (valid is None or i in keep)
                ]
                ids.sort(key=lambda i: (-lexical.get(i, 0.0), i))
                for i in ids:
                    seen.add(i)
                    score = 1.0 / (1 + rank_group) + lexical.get(i, 0.0) / 1000
                    hits.append(Hit.from_record(corpus.records[i], score, self.name))
        return hits[: ctx.limit]


@dataclass
class BM25:
    """BM25 over the corpus. With `prefilter`, the point-in-time filter is
    pushed down: only records in force are scored, with the statistics of
    that snapshot (see `recensio.retrieval.bm25`)."""

    name: str = "lexical"
    seeded: bool = False
    prefilter: bool = True

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        corpus = _require(ctx)
        valid = corpus.mask(ctx) if self.prefilter else None
        return [
            Hit.from_record(corpus.records[i], s, self.name)
            for i, s in corpus.bm25.search(query, ctx.limit, valid)
        ]


@dataclass
class Dense:
    """Vector similarity, over the corpus (in memory) or any VectorIndex.

    With an index that understands filters (the built-in one, Chroma) the
    point-in-time filter is pushed down (`prefilter`); hits below
    `min_score` are not counted as dense matches.
    """

    embedder: Embedder
    index: VectorIndex | None = None
    min_score: float = 0.1
    prefilter: bool = True
    name: str = "dense"
    seeded: bool = False

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        index = self.index
        if index is None:
            index = await _require(ctx).dense_index(self.embedder)
        vector = (await tracing.embed(self.embedder, [query]))[0]
        where = ctx.filter() if self.prefilter else None
        results = await index.query(vector, ctx.limit, where)
        hits = []
        for r in results:
            if r.score < self.min_score:
                continue
            record = (ctx.corpus.record(r.id) if ctx.corpus else None) or (
                Record.from_flat(r.id, r.text, r.metadata)
            )
            hits.append(Hit.from_record(record, r.score, self.name))
        return hits


def _label(node: str, corpus: Corpus) -> str:
    if node.startswith("rec:"):
        r = corpus.record(node[4:])
        if r is not None:
            return f"{r.document_key or r.document_id}#{r.segment_id[:8]}"
    return node


@dataclass
class Graph:
    """Expand from the query's entities and the top linear hits over valid edges.

    A decayed breadth-first walk: each hop multiplies the score by `decay`.
    Only edges asserted by a record in force at `as_of` for the scope are
    walked, so a relation removed before the date is never followed. Hits
    carry the path that reached them.
    """

    hops: int = 2
    decay: float = 0.5
    seed_hits: int = 5
    name: str = "graph"
    seeded: bool = True
    uses_entities = True

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        corpus = _require(ctx)
        graph = corpus.graph
        valid_cache: dict[str, bool] = {}

        def valid(edge: Edge) -> bool:
            ok = valid_cache.get(edge.record_id)
            if ok is None:
                record = corpus.record(edge.record_id)
                ok = record is not None and ctx.record_valid(record)
                valid_cache[edge.record_id] = ok
            return ok

        best: dict[str, float] = {}
        paths: dict[str, list[tuple[str, str, str]]] = {}
        direct = corpus.query_entities(query)
        for e in corpus.query_entities(query, ancestors=True):
            best[e], paths[e] = (1.0 if e in direct else self.decay), []
        seed_records = set()
        for rank, hit in enumerate(ctx.seeds[: self.seed_hits]):
            node = f"rec:{hit.id}"
            seed_records.add(hit.id)
            score = 1.0 / (1 + rank)
            if score > best.get(node, 0.0):
                best[node], paths[node] = score, []
        frontier = dict(best)
        for _ in range(self.hops):
            nxt: dict[str, float] = {}
            for node, score in frontier.items():
                for other, relation, _edge in graph.neighbours(node, valid):
                    s = score * self.decay
                    if s > best.get(other, 0.0):
                        best[other] = s
                        nxt[other] = s
                        paths[other] = paths[node] + [
                            (_label(node, corpus), relation, _label(other, corpus))
                        ]
            frontier = nxt
        hits = []
        for node, score in best.items():
            if not node.startswith("rec:") or node[4:] in seed_records:
                continue
            record = corpus.records.get(node[4:])
            if record is None or not paths[node]:
                continue
            hit = Hit.from_record(record, score, self.name)
            hit.paths = paths[node]
            hits.append(hit)
        hits.sort(key=lambda h: (-h.score, h.id))
        return hits[: ctx.limit]


@runtime_checkable
class Searchable(Protocol):
    async def search(self, query: str, k: int) -> Sequence[Any]:
        ...


def to_hit(item: Any, rank: int) -> Hit:
    """Normalise what an external retriever returns: Hit, dict, LangChain Document,
    or (id, text, score, metadata) tuple."""
    if isinstance(item, Hit):
        return item
    if isinstance(item, Mapping):
        md = dict(item.get("metadata") or {})
        rid = item.get("id") or md.get("id")
        text = item.get("text") or item.get("document") or item.get("page_content", "")
        score = item.get("score", 1.0 / (1 + rank))
    elif hasattr(item, "page_content"):
        md = dict(item.metadata or {})
        rid = getattr(item, "id", None) or md.get("id")
        text, score = item.page_content, md.get("score", 1.0 / (1 + rank))
    else:
        rid, text, score, md = item
        md = dict(md or {})
    if rid is None:
        rid = md.get("rc_id") or f"external:{rank}"
    if "rc_doc" in md:
        record = Record.from_flat(str(rid), text, md)
        hit = Hit.from_record(record, float(score), "external")
        return hit
    return Hit(
        id=str(rid),
        text=text,
        score=float(score),
        why=["external"],
        channel_scores={"external": float(score)},
        metadata=md,
    )


@dataclass
class External:
    """Wrap any existing retriever: `async search(query, k)`.

    If its search also takes `where` (`async search(query, k, where=...)`),
    the point-in-time filter can be passed to it (a `recensio.filters` tree,
    or what a translator turns it into, for a store with its own filter
    language) so the store returns only records in force; the pipeline still
    checks every hit. `pushdown`:

    - `False` (the channel's default): never pass a filter, post-filter only;
    - `True`: always pass it (translated if a translator is known, else as
      a tree);
    - `"auto"`: pass it when the search takes `where` *and* a translator is
      known: `translate=` (a callable or a dialect name such as "chroma"), or
      one the retriever declares as `recensio_translate`. Otherwise, or if
      the store refuses the filter, post-filter.

    A search with `known_at` is always post-filtered. The cost optimizer
    turns pushdown on when few records are in force."""

    retriever: Searchable
    name: str = "external"
    seeded: bool = False
    pushdown: bool | str = False  # False | True | "auto"
    translate: Any = None  # Callable[[Filter], Any] or a dialect name

    def __post_init__(self) -> None:
        if self.pushdown not in (False, True, "auto"):
            raise ValueError('pushdown is True, False or "auto"')
        self.translator  # noqa: B018 - an unknown dialect fails here, not mid-search
        self._refused = False  # "auto": the store raised on a pushed filter

    @property
    def can_push(self) -> bool:
        search = getattr(self.retriever, "search", None)
        if search is None:
            return False
        try:
            params = inspect.signature(search).parameters
        except (TypeError, ValueError):
            return False
        return "where" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        )

    @property
    def translator(self) -> Any:
        """The translator in use: `translate`, else the retriever's own
        `recensio_translate`, else None (the tree as is)."""
        if self.translate is not None:
            return translator(self.translate)
        return translator(getattr(self.retriever, "recensio_translate", None))

    @property
    def pushable(self) -> bool:
        """The store can take the filter in a language it understands."""
        return self.can_push and (self.pushdown is True or self.translator is not None)

    @property
    def prefilter(self) -> bool:
        if self.pushdown == "auto":
            return self.pushable and not self._refused
        return bool(self.pushdown) and self.can_push

    def mode(self) -> str:
        """How the filter runs: "pushdown" (store `where`, then checked) or
        "post" (oversample, then filter), with the reason."""
        if self.prefilter:
            fn = self.translator
            via = getattr(fn, "__name__", type(fn).__name__) if fn else "tree"
            return f"pushdown ({via}; known_at searches post-filter)"
        if self.pushdown is False:
            return "post (pushdown=False)"
        if not self.can_push:
            return "post (the retriever's search takes no `where`)"
        if self._refused:
            return "post (the store refused the filter)"
        return "post (no translator: pass translate= or set recensio_translate)"

    async def retrieve(self, query: str, ctx: Context) -> list[Hit]:
        # An external store holds each record's validity as known now. With
        # `known_at`, a record superseded later by a backdated correction was
        # still in force as known then, but the store's filter would drop it,
        # so the search falls back to post-filtering (the pipeline still checks
        # every hit against the snapshot known at `known_at`).
        push = self.prefilter and ctx.known_at is None
        f = ctx.filter() if push else None
        items = None
        if f is not None:
            fn = self.translator
            where = fn(f) if fn else f
            try:
                items = await self.retriever.search(query, ctx.limit, where=where)
            except Exception as exc:
                if self.pushdown != "auto":
                    raise
                # "auto" never does worse than post-filtering: a store that
                # refuses the filter is searched without it from now on.
                self._refused = True
                logger.warning(
                    "store refused the pushed-down filter; post-filtering instead",
                    extra=log_extra(channel=self.name, error_type=type(exc).__name__),
                )
                warnings.warn(
                    f"{self.name}: the store refused the pushed-down filter "
                    f"({type(exc).__name__}: {exc}); post-filtering instead",
                    RuntimeWarning,
                    stacklevel=2,
                )
        if items is None:
            items = await self.retriever.search(query, ctx.limit)
        hits = []
        for rank, item in enumerate(items):
            hit = to_hit(item, rank)
            hit.why = [self.name]
            hit.channel_scores = {self.name: hit.score}
            known = ctx.corpus.record(hit.id) if ctx.corpus else None
            if known is not None:
                # what the ledger knows wins over what the store kept
                hit = hit.with_provenance(known)
            hit.channel_scores = {self.name: hit.score}
            hits.append(hit)
        return hits
