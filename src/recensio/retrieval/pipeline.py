"""Compose channels into a retriever: fuse, filter to a point in time, rerank.

    pipe = Pipeline(
        channels=[Exact(), BM25(), Dense(embedder), Graph(hops=2)],
        fuse=RRF(k=60, weights={"exact": 2.0, "graph": 0.7}),
        filter=PointInTime(),
    )
    hits = await pipe.search("approval limit", k=5, corpus=corpus, as_of=date(...))

Each channel is asked for `k * oversample` candidates *before* the
point-in-time filter. If filtering leaves fewer than `k` and a channel may
have more, the pipeline asks again with twice the depth (up to `max_rounds`),
so a filter never starves the results.
"""

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable, Iterable, Mapping, Sequence

from recensio.filters import AsOf, matches, point_in_time
from recensio.records import Record
from recensio.retrieval.channels import (
    BM25,
    Channel,
    Context,
    Dense,
    Exact,
    External,
    Graph,
    Searchable,
)
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.embed import CachedEmbedder, Embedder, HashingEmbedder
from recensio.retrieval.hit import Hit
from recensio.retrieval.index import VectorIndex
from recensio.retrieval.trace import (
    ChannelRun,
    Dropped,
    Round,
    SearchTrace,
    drop_reason,
)

# Reciprocal Rank Fusion weights. Exact lookups are also pinned first.
DEFAULT_WEIGHTS = {
    "exact": 2.0,
    "lexical": 1.0,
    "dense": 1.0,
    "graph": 0.7,
    "external": 1.0,
}


@dataclass
class RRF:
    """score(h) = sum over channels c of weight[c] / (k + rank_c(h))."""

    k: int = 60
    weights: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    pin_exact: bool = True

    def __call__(self, results: Sequence[tuple[str, list[Hit]]]) -> list[Hit]:
        merged: dict[str, Hit] = {}
        scores: dict[str, float] = {}
        for channel, hits in results:
            weight = self.weights.get(channel, 1.0)
            for rank, hit in enumerate(hits):
                scores[hit.id] = scores.get(hit.id, 0.0) + weight / (self.k + rank + 1)
                current = merged.get(hit.id)
                if current is None:
                    merged[hit.id] = hit.model_copy(deep=True)
                    continue
                for w in hit.why:
                    if w not in current.why:
                        current.why.append(w)
                current.paths.extend(p for p in hit.paths if p not in current.paths)
                current.channel_scores.update(hit.channel_scores)
        out = []
        for hid, hit in merged.items():
            hit.score = round(scores[hid], 6)
            out.append(hit)
        out.sort(
            key=lambda h: (
                0 if self.pin_exact and "exact" in h.why else 1,
                -h.score,
                h.id,
            )
        )
        return out


@dataclass
class PointInTime:
    """Keep hits in force at `as_of` for the scope.

    Hits are checked by their record metadata; a hit with no provenance
    (a chunk the ledger does not govern) is kept or dropped per `unknown`.
    """

    unknown: str = "keep"  # "keep" | "drop"

    def keep(self, hit: Hit, ctx: Context) -> bool:
        record: Record | None = None
        if ctx.corpus is not None:
            record = ctx.corpus.records.get(hit.id)
        if record is None and hit.has_provenance():
            record = hit.record()
        if record is None:
            return self.unknown == "keep"
        return ctx.record_valid(record)


Rerank = Callable[[str, list[Hit]], Awaitable[list[Hit]] | list[Hit]]


class Pipeline:
    def __init__(
        self,
        channels: Iterable[Channel],
        fuse: RRF | None = None,
        filter: PointInTime | None = None,
        rerank: Rerank | None = None,
        oversample: int = 4,
        max_rounds: int = 4,
    ) -> None:
        self.channels = list(channels)
        self.fuse = fuse or RRF()
        self.filter = filter or PointInTime()
        self.rerank = rerank
        self.oversample = oversample
        self.max_rounds = max_rounds

    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        corpus: Corpus | None = None,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        basis_field: str | None = None,
        trace: SearchTrace | None = None,
    ) -> list[Hit]:
        """Fused, point-in-time hits. Pass a `SearchTrace` to record what each
        stage did (see `recensio.retrieval.trace`); it changes nothing else."""
        if trace is not None:
            return await self._traced(
                query, k, corpus, as_of, scope, known_at, basis_field, trace
            )
        overlaid = (
            frozenset(corpus.overlaid.get(scope, ()))
            if corpus and scope
            else frozenset()
        )
        basis = basis_field or (corpus.basis_field if corpus else "basis")
        limit = max(k * self.oversample, k)
        kept: list[Hit] = []
        for _ in range(self.max_rounds):
            ctx = Context(
                corpus=corpus,
                as_of=as_of,
                scope=scope,
                known_at=known_at,
                limit=limit,
                basis_field=basis,
                overlaid=overlaid,
            )
            first = [c for c in self.channels if not getattr(c, "seeded", False)]
            later = [c for c in self.channels if getattr(c, "seeded", False)]
            results = list(
                zip(
                    [c.name for c in first],
                    await asyncio.gather(*(c.retrieve(query, ctx) for c in first)),
                )
            )
            if later:
                ctx.seeds = [h for h in self.fuse(results) if self.filter.keep(h, ctx)]
                results += list(
                    zip(
                        [c.name for c in later],
                        await asyncio.gather(*(c.retrieve(query, ctx) for c in later)),
                    )
                )
            kept = [h for h in self.fuse(results) if self.filter.keep(h, ctx)]
            saturated = any(len(hits) >= limit for _, hits in results)
            if len(kept) >= k or not saturated:
                break
            limit *= 2
        if self.rerank is not None:
            reranked = self.rerank(query, kept)
            kept = await reranked if asyncio.iscoroutine(reranked) else reranked
        return kept[:k]

    async def _traced(
        self,
        query: str,
        k: int,
        corpus: Corpus | None,
        as_of: AsOf,
        scope: str | None,
        known_at: datetime | None,
        basis_field: str | None,
        trace: SearchTrace,
    ) -> list[Hit]:
        """`search` with debug collection: the same steps, observed."""
        started = time.perf_counter()
        overlaid = (
            frozenset(corpus.overlaid.get(scope, ()))
            if corpus and scope
            else frozenset()
        )
        basis = basis_field or (corpus.basis_field if corpus else "basis")
        limit = max(k * self.oversample, k)
        kept: list[Hit] = []

        async def timed(c: Channel, ctx: Context) -> ChannelRun:
            t0 = time.perf_counter()
            hits = await c.retrieve(query, ctx)
            return ChannelRun(c.name, hits, (time.perf_counter() - t0) * 1000)

        for _ in range(self.max_rounds):
            ctx = Context(
                corpus=corpus,
                as_of=as_of,
                scope=scope,
                known_at=known_at,
                limit=limit,
                basis_field=basis,
                overlaid=overlaid,
            )
            rnd = Round(limit=limit)
            trace.rounds.append(rnd)
            first = [c for c in self.channels if not getattr(c, "seeded", False)]
            later = [c for c in self.channels if getattr(c, "seeded", False)]
            runs = list(await asyncio.gather(*(timed(c, ctx) for c in first)))
            results = [(r.name, r.hits) for r in runs]
            if later:
                ctx.seeds = [h for h in self.fuse(results) if self.filter.keep(h, ctx)]
                rnd.seeds = [h.id for h in ctx.seeds]
                more = list(await asyncio.gather(*(timed(c, ctx) for c in later)))
                runs += more
                results += [(r.name, r.hits) for r in more]
            rnd.channels = runs
            t0 = time.perf_counter()
            fused = self.fuse(results)
            trace.stages_ms["fuse"] = (time.perf_counter() - t0) * 1000
            rnd.fused = fused
            kept = []
            for h in fused:
                if self.filter.keep(h, ctx):
                    kept.append(h)
                else:
                    rnd.dropped.append(Dropped(h, drop_reason(h, ctx)))
            rnd.kept = [h.id for h in kept]
            saturated = any(len(hits) >= limit for _, hits in results)
            rnd.saturated = saturated
            if len(kept) >= k or not saturated:
                break
            limit *= 2
        for run in trace.rounds[-1].channels:
            trace.stages_ms[f"channel:{run.name}"] = run.ms
        if self.rerank is not None:
            t0 = time.perf_counter()
            reranked = self.rerank(query, kept)
            kept = await reranked if asyncio.iscoroutine(reranked) else reranked
            trace.reranked = True
            trace.stages_ms["rerank"] = (time.perf_counter() - t0) * 1000
        trace.stages_ms["total"] = (time.perf_counter() - started) * 1000
        return kept[:k]


def _dense(embedder: Embedder | None, index: VectorIndex | None) -> Dense:
    embedder = embedder or HashingEmbedder()
    if not isinstance(embedder, CachedEmbedder):
        embedder = CachedEmbedder(embedder)
    return Dense(embedder, index)


def linear(
    embedder: Embedder | None = None, index: VectorIndex | None = None, **kwargs
) -> Pipeline:
    """Exact + BM25 + dense, fused by RRF."""
    return Pipeline([Exact(), BM25(), _dense(embedder, index)], **kwargs)


def hybrid_graph(
    embedder: Embedder | None = None,
    index: VectorIndex | None = None,
    hops: int = 2,
    decay: float = 0.5,
    **kwargs,
) -> Pipeline:
    """The linear channels plus graph expansion seeded from their hits."""
    return Pipeline(
        [Exact(), BM25(), _dense(embedder, index), Graph(hops=hops, decay=decay)],
        **kwargs,
    )


def external(retriever: Searchable, *, with_ledger: bool = True, **kwargs) -> Pipeline:
    """An existing retriever, optionally fused with the exact and BM25 channels."""
    channels: list[Channel] = [External(retriever)]
    if with_ledger:
        channels += [Exact(), BM25()]
    return Pipeline(channels, **kwargs)


def filter_hits(hits: Iterable[Hit], f) -> list[Hit]:
    return [h for h in hits if matches(f, h.record().flat())]


__all__ = [
    "DEFAULT_WEIGHTS",
    "Pipeline",
    "PointInTime",
    "RRF",
    "SearchTrace",
    "external",
    "hybrid_graph",
    "linear",
    "point_in_time",
]
