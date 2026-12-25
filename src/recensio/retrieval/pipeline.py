"""Compose channels into a retriever: fuse, filter to a point in time, rerank.

    pipe = Pipeline(
        channels=[Exact(), BM25(), Dense(embedder), Graph(hops=2)],
        fuse=RRF(k=60, weights={"exact": 2.0, "graph": 0.7}),
        filter=PointInTime(),
        dedupe=Dedupe(near=0.9),
    )
    hits = await pipe.search("approval limit", k=5, corpus=corpus, as_of=date(...))

After the filter, repeated passages are collapsed into one hit (`Dedupe`;
`dedupe=None` turns it off), keeping the copy in force.

The point-in-time filter applies to each channel's list *before* fusion,
so a fused rank is a rank among candidates in force: a superseded or
not-yet-valid copy never takes a position from the version that answers.
BM25, exact and dense push the filter further down (scored over the
snapshot in force), so a search at a date ranks as an index of that
snapshot alone would.

Each channel is asked for `k * oversample` candidates. If filtering leaves fewer than `k` and a channel may
have more, the pipeline asks again with twice the depth (up to `max_rounds`),
so neither the filter nor collapsing repeats starves the results.
"""

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence, Sized

from recensio import tracing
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
from recensio.retrieval.dedupe import Dedupe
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
    """score(h) = sum over channels c of weight[c] / (k + rank_c(h)).

    Equal scores (mirrored ranks across channels) break on the weighted sum
    of each channel's min-max normalised score, then on id: the hit with the
    stronger evidence wins, not the one whose content hash sorts first.
    """

    k: int = 60
    weights: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    pin_exact: bool = True
    tiebreak: str = "evidence"  # "evidence" | "id" (before 0.2: id only)

    def __call__(self, results: Sequence[tuple[str, list[Hit]]]) -> list[Hit]:
        merged: dict[str, Hit] = {}
        scores: dict[str, float] = {}
        evidence: dict[str, float] = {}
        for channel, hits in results:
            weight = self.weights.get(channel, 1.0)
            raw = [h.channel_scores.get(channel, h.score) for h in hits]
            lo, hi = (min(raw), max(raw)) if raw else (0.0, 0.0)
            for rank, hit in enumerate(hits):
                scores[hit.id] = scores.get(hit.id, 0.0) + weight / (self.k + rank + 1)
                norm = (raw[rank] - lo) / (hi - lo) if hi > lo else 1.0
                evidence[hit.id] = evidence.get(hit.id, 0.0) + weight * norm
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
                -round(evidence[h.id], 9) if self.tiebreak == "evidence" else 0.0,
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
            record = ctx.corpus.record(hit.id)
            if record is None and hit.has_provenance():
                # The corpus is the snapshot known at `known_at` (or now): a
                # record the ledger governs but that snapshot lacks was not
                # known then (recorded later), or is gone (a withdrawn
                # version, which a store keeps closed to nothing, e.g. with
                # `rc_valid_to` 0, which the hit's metadata reads as open).
                return False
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
        dedupe: Dedupe | None = Dedupe(),
        filter_stage: str = "channel",
        query_rewrite: Callable[[str], str] | None = None,
    ) -> None:
        if filter_stage not in ("channel", "fused"):
            raise ValueError('filter_stage is "channel" or "fused"')
        self.channels = list(channels)
        self.fuse = fuse or RRF()
        self.filter = filter or PointInTime()
        self.rerank = rerank
        self.dedupe = dedupe
        self.oversample = oversample
        self.max_rounds = max_rounds
        # "channel": filter each channel's list before fusion (the default);
        # "fused": filter the fused list, as before 0.2 (the `legacy` preset).
        self.filter_stage = filter_stage
        # Applied to the query for channels that score text (lexical, dense);
        # channels that read entities (exact, graph) get the query as given.
        self.query_rewrite = query_rewrite
        # set when the pipeline was compiled from a plan (`recensio.plan`)
        self.plan_info: dict | None = None
        self.plan_est: dict | None = None

    def _query_for(self, c: Channel, query: str, rewritten: str) -> str:
        return query if getattr(c, "uses_entities", False) else rewritten

    def _candidates(
        self, results: Sequence[tuple[str, list[Hit]]], ctx: Context
    ) -> list[Hit]:
        """Fused hits in force, per `filter_stage`."""
        if self.filter_stage == "fused":
            return [h for h in self.fuse(results) if self.filter.keep(h, ctx)]
        return self.fuse(self._valid(results, ctx))

    def _saturated(
        self,
        channels: Sequence[Channel],
        results: Sequence[tuple[str, list[Hit]]],
        limit: int,
    ) -> bool:
        return any(
            len(hits) >= _depth(c, limit) for c, (_, hits) in zip(channels, results)
        )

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
        optimizer: Any = None,
    ) -> list[Hit]:
        """Fused, point-in-time hits. Pass a `SearchTrace` to record what each
        stage did (see `recensio.retrieval.trace`); it changes nothing else.
        `optimizer` plans the search first (see `recensio.plan`); None runs
        this pipeline as is."""
        if optimizer is not None:
            from recensio.plan import PlanContext, execute, make_plan, resolve

            opt = resolve(optimizer)
            ctx = PlanContext(
                base=self, corpus=corpus, as_of=as_of, scope=scope, known_at=known_at
            )
            plan = await make_plan(opt, query, k, ctx)
            if trace is not None:
                return await plan.pipeline.search(
                    query,
                    k,
                    corpus=corpus,
                    as_of=as_of,
                    scope=scope,
                    known_at=known_at,
                    basis_field=basis_field,
                    trace=trace,
                )
            return await execute(plan, ctx, observe=getattr(opt, "observe", None))
        if tracing.enabled():
            return await self._spanned(
                query, k, corpus, as_of, scope, known_at, basis_field, trace
            )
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
        q = self.query_rewrite(query) if self.query_rewrite else query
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
                    await asyncio.gather(
                        *(c.retrieve(self._query_for(c, query, q), ctx) for c in first)
                    ),
                )
            )
            if later:
                ctx.seeds = self._candidates(results, ctx)
                results += list(
                    zip(
                        [c.name for c in later],
                        await asyncio.gather(
                            *(
                                c.retrieve(self._query_for(c, query, q), ctx)
                                for c in later
                            )
                        ),
                    )
                )
            kept = self._candidates(results, ctx)
            if self.dedupe is not None:
                kept, _ = self.dedupe(kept, as_of is not None)
            saturated = self._saturated(first + later, results, limit)
            if len(kept) >= k or not saturated:
                break
            limit *= 2
        if self.rerank is not None:
            reranked = self.rerank(query, kept)
            kept = await reranked if asyncio.iscoroutine(reranked) else reranked
        return kept[:k]

    def _valid(
        self, results: Sequence[tuple[str, list[Hit]]], ctx: Context
    ) -> list[tuple[str, list[Hit]]]:
        """Each channel's list with the hits the filter refuses taken out."""
        memo: dict[str, bool] = {}

        def keep(h: Hit) -> bool:
            ok = memo.get(h.id)
            if ok is None:
                ok = memo[h.id] = self.filter.keep(h, ctx)
            return ok

        return [(name, [h for h in hits if keep(h)]) for name, hits in results]

    async def explain(
        self,
        query: str,
        k: int = 8,
        *,
        corpus: Corpus | None = None,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        optimizer: Any = None,
        analyze: bool = False,
    ):
        """The `Plan` this pipeline would run under `optimizer` (see `recensio.plan`)."""
        from recensio.plan import Identity, PlanContext, execute, make_plan, resolve

        ctx = PlanContext(
            base=self, corpus=corpus, as_of=as_of, scope=scope, known_at=known_at
        )
        plan = await make_plan(resolve(optimizer) or Identity(), query, k, ctx)
        return await execute(plan, ctx, analyze=True) if analyze else plan

    async def _spanned(
        self,
        query: str,
        k: int,
        corpus: Corpus | None,
        as_of: AsOf,
        scope: str | None,
        known_at: datetime | None,
        basis_field: str | None,
        trace: SearchTrace | None,
    ) -> list[Hit]:
        """`search` inside a `recensio.search` retriever span (tracing on).

        The child spans come from the same steps that fill the SearchTrace,
        so the two never disagree."""
        trace = trace if trace is not None else SearchTrace()
        attrs = {
            "k": k,
            "as_of": as_of if not isinstance(as_of, Mapping) else dict(as_of),
            "scope": scope,
            "known_at": known_at,
            "channels": [c.name for c in self.channels],
            **(self.plan_info or {}),
        }
        query_in = {"query": query} if tracing.captures("retrieval") else None
        with tracing.span("recensio.search", "retriever", attrs, query_in) as s:
            hits = await self._traced(
                query, k, corpus, as_of, scope, known_at, basis_field, trace
            )
            last = trace.last
            tracing.set_attrs(
                s,
                {
                    "rounds": len(trace.rounds),
                    "hits": len(hits),
                    "dropped": len(last.dropped) if last else 0,
                    "collapsed": len(last.collapsed) if last else 0,
                    "reranked": trace.reranked,
                    "latency_ms": round(trace.stages_ms.get("total", 0.0), 3),
                },
            )
            tracing.set_documents(s, hits)
        return hits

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
        q = self.query_rewrite(query) if self.query_rewrite else query
        trace.query = q
        kept: list[Hit] = []

        async def timed(c: Channel, ctx: Context) -> ChannelRun:
            attrs = {
                "channel": c.name,
                "round": len(trace.rounds),
                "limit": _depth(c, ctx.limit),
                **((self.plan_est or {}).get(c.name) or {}),
            }
            with tracing.span(f"recensio.channel.{c.name}", "span", attrs) as s:
                t0 = time.perf_counter()
                hits = await c.retrieve(self._query_for(c, query, q), ctx)
                run = ChannelRun(c.name, hits, (time.perf_counter() - t0) * 1000)
                _channel_out(s, run)
            return run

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
                ctx.seeds = self._candidates(results, ctx)
                rnd.seeds = [h.id for h in ctx.seeds]
                more = list(await asyncio.gather(*(timed(c, ctx) for c in later)))
                runs += more
                results += [(r.name, r.hits) for r in more]
            rnd.channels = runs
            if self.filter_stage == "fused":
                kept = self._fused_then_filtered(results, ctx, rnd, trace)
            else:
                kept = self._filtered_then_fused(
                    query, results, ctx, rnd, trace, corpus, limit
                )
            if self.dedupe is not None:
                attrs = {"round": len(trace.rounds), **_dedupe_attrs(self.dedupe)}
                with tracing.span("recensio.dedupe", "span", attrs) as s:
                    t0 = time.perf_counter()
                    kept, rnd.collapsed = self.dedupe(kept, as_of is not None)
                    trace.stages_ms["dedupe"] = (time.perf_counter() - t0) * 1000
                    _dedupe_out(s, rnd, kept)
            rnd.kept = [h.id for h in kept]
            saturated = self._saturated(first + later, results, limit)
            rnd.saturated = saturated
            if len(kept) >= k or not saturated:
                break
            limit *= 2
        for run in trace.rounds[-1].channels:
            trace.stages_ms[f"channel:{run.name}"] = run.ms
        if self.rerank is not None:
            with tracing.span("recensio.rerank", "span", {"candidates": len(kept)}):
                t0 = time.perf_counter()
                reranked = self.rerank(query, kept)
                kept = await reranked if asyncio.iscoroutine(reranked) else reranked
                trace.reranked = True
                trace.stages_ms["rerank"] = (time.perf_counter() - t0) * 1000
        trace.stages_ms["total"] = (time.perf_counter() - started) * 1000
        return kept[:k]

    def _fused_then_filtered(self, results, ctx, rnd, trace) -> list[Hit]:
        """Before 0.2: fuse every channel's list, then filter the fused list."""
        with tracing.span("recensio.fuse", "span", _fuse_attrs(self.fuse)) as s:
            t0 = time.perf_counter()
            fused = self.fuse(results)
            trace.stages_ms["fuse"] = (time.perf_counter() - t0) * 1000
            tracing.set_attrs(s, {"round": len(trace.rounds), "fused": len(fused)})
        rnd.fused = fused
        kept: list[Hit] = []
        with tracing.span("recensio.filter", "span", {"round": len(trace.rounds)}) as s:
            t0 = time.perf_counter()
            for h in fused:
                if self.filter.keep(h, ctx):
                    kept.append(h)
                else:
                    rnd.dropped.append(Dropped(h, drop_reason(h, ctx)))
            trace.stages_ms["filter"] = (time.perf_counter() - t0) * 1000
            _filter_out(s, rnd, kept)
        return kept

    def _filtered_then_fused(
        self, query, results, ctx, rnd, trace, corpus, limit
    ) -> list[Hit]:
        with tracing.span("recensio.filter", "span", {"round": len(trace.rounds)}) as s:
            t0 = time.perf_counter()
            valid = self._valid(results, ctx)
            kept_ids = {h.id for _, hits in valid for h in hits}
            seen: set[str] = set()
            for _, hits in results:
                for h in hits:
                    if h.id not in kept_ids and h.id not in seen:
                        seen.add(h.id)
                        rnd.dropped.append(Dropped(h, drop_reason(h, ctx)))
            if (
                trace.probe_withheld
                and corpus is not None
                and ctx.filter() is not None
                and any(getattr(c, "prefilter", False) for c in self.channels)
            ):
                for i, score in corpus.bm25.search(query, limit):
                    if i in kept_ids or i in seen:
                        continue
                    h = Hit.from_record(corpus.records[i], score, "lexical")
                    if not self.filter.keep(h, ctx):
                        seen.add(i)
                        rnd.dropped.append(Dropped(h, drop_reason(h, ctx), "pushdown"))
            trace.stages_ms["filter"] = (time.perf_counter() - t0) * 1000
            _filter_out(s, rnd, kept_ids)
        with tracing.span("recensio.fuse", "span", _fuse_attrs(self.fuse)) as s:
            t0 = time.perf_counter()
            fused = self.fuse(valid)
            trace.stages_ms["fuse"] = (time.perf_counter() - t0) * 1000
            tracing.set_attrs(s, {"round": len(trace.rounds), "fused": len(fused)})
        rnd.fused = fused
        return list(fused)


def _depth(channel: Channel, limit: int) -> int:
    """How deep `channel` is asked at this round's `limit` (a planned channel
    may scale it; see `recensio.plan`)."""
    depth_for = getattr(channel, "depth_for", None)
    return depth_for(limit) if depth_for is not None else limit


def _channel_out(span, run: ChannelRun) -> None:
    if span is None:
        return
    tracing.set_attrs(span, {"hits": len(run.hits), "latency_ms": round(run.ms, 3)})
    tracing.set_io(
        span, "output", [{"id": h.id, "score": h.score} for h in run.hits[:50]]
    )


def _fuse_attrs(fuse) -> dict:
    if not isinstance(fuse, RRF):
        return {"fusion": type(fuse).__name__}
    return {"fusion": "rrf", "rrf_k": fuse.k, "weights": dict(fuse.weights)}


def _dedupe_attrs(dedupe: Dedupe) -> dict:
    return {"near": dedupe.near if dedupe.near is not None else "off"}


def _dedupe_out(span, rnd: Round, kept: list[Hit]) -> None:
    if span is None:
        return
    tracing.set_attrs(
        span,
        {
            "kept": len(kept),
            "collapsed": len(rnd.collapsed),
            "collapsed.exact": sum(c.reason == "exact" for c in rnd.collapsed),
            "collapsed.near": sum(c.reason == "near" for c in rnd.collapsed),
        },
    )
    tracing.set_io(
        span,
        "output",
        {
            "collapsed": [
                {"id": c.hit.id, "into": c.into, "reason": c.reason}
                for c in rnd.collapsed
            ]
        },
    )


def _filter_out(span, rnd: Round, kept: Sized) -> None:
    if span is None:
        return
    reasons: dict[str, int] = {}
    for d in rnd.dropped:
        reasons[d.reason] = reasons.get(d.reason, 0) + 1
    tracing.set_attrs(
        span,
        {
            "kept": len(kept),
            "dropped": len(rnd.dropped),
            **{f"dropped.{r}": n for r, n in sorted(reasons.items())},
        },
    )
    tracing.set_io(
        span,
        "output",
        {
            "dropped": [
                {"id": d.hit.id, "reason": d.reason, "stage": d.stage}
                for d in rnd.dropped
            ]
        },
    )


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


def external(
    retriever: Searchable,
    *,
    with_ledger: bool = False,
    pushdown: bool | str = "auto",
    translate: Any = None,
    **kwargs,
) -> Pipeline:
    """An existing retriever, point-in-time; with `with_ledger`, fused by RRF
    with the ledger's exact and BM25 channels.

    `pushdown="auto"` passes the point-in-time filter to the retriever as
    `where=` when its search accepts `where` and a translator is known
    (`translate`, or the retriever's `recensio_translate`); otherwise it
    post-filters. `True` always pushes (raising if the search takes no
    `where`); `False` always post-filters. See `External`."""
    channel = External(retriever, pushdown=pushdown, translate=translate)
    if pushdown is True and not channel.can_push:
        raise ValueError(
            "pushdown=True needs a retriever whose search() accepts `where`"
        )
    channels: list[Channel] = [channel]
    if with_ledger:
        channels += [Exact(), BM25()]
    return Pipeline(channels, **kwargs)


def filter_hits(hits: Iterable[Hit], f) -> list[Hit]:
    return [h for h in hits if matches(f, h.record().flat())]


__all__ = [
    "DEFAULT_WEIGHTS",
    "Dedupe",
    "Pipeline",
    "PointInTime",
    "RRF",
    "SearchTrace",
    "external",
    "hybrid_graph",
    "linear",
    "point_in_time",
]
