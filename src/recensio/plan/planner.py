"""Planning a search: the optimizer protocol, drafts, and compiling to a pipeline.

An optimizer turns `(query, k, PlanContext)` into a `Plan`. Built-in
optimizers start from a `Draft` of the pipeline given (its channels,
weights, depth, dedupe), change it, and `Draft.finish()` compiles the result
into an ordinary `Pipeline`. With `optimizer=None` none of this runs.
"""

import math
import time
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import datetime
from typing import Any, Callable, Protocol

from recensio import tracing
from recensio.filters import AsOf
from recensio.plan.model import Analysis, CacheUse, ChannelActual, Decision, Plan, Scan
from recensio.retrieval.channels import Channel, Context
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.dedupe import Dedupe
from recensio.retrieval.embed import CachedEmbedder, HashingEmbedder
from recensio.retrieval.pipeline import RRF, Pipeline
from recensio.retrieval.trace import SearchTrace


@dataclass
class PlanContext:
    """What an optimizer may look at."""

    base: Pipeline
    corpus: Corpus | None = None
    as_of: AsOf = None
    scope: str | None = None
    known_at: datetime | None = None
    epoch: int | None = None
    caches: list[CacheUse] = field(default_factory=list)

    def context(self, limit: int = 1) -> Context:
        corpus = self.corpus
        return Context(
            corpus=corpus,
            as_of=self.as_of,
            scope=self.scope,
            known_at=self.known_at,
            limit=limit,
            basis_field=corpus.basis_field if corpus else "basis",
            overlaid=(
                frozenset(corpus.overlaid.get(self.scope, ()))
                if corpus and self.scope
                else frozenset()
            ),
        )

    def in_force(self) -> int | None:
        """Records in force for the date and scope (None: no filter)."""
        if self.corpus is None:
            return None
        before = self.corpus.mask_stats()
        mask = self.corpus.mask(self.context())
        after = self.corpus.mask_stats()
        if mask is None:
            return None
        self.caches.append(CacheUse("mask", "boundary", after[0] > before[0]))
        return sum(mask)


class Optimizer(Protocol):
    name: str

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        ...


# -- the depth wrapper -----------------------------------------------------------


@dataclass
class Depth:
    """A channel asked `factor` times the round's depth, or a fixed depth."""

    inner: Any
    factor: float = 1.0
    fixed: int | None = None

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def seeded(self) -> bool:
        return getattr(self.inner, "seeded", False)

    @property
    def prefilter(self) -> bool:
        return getattr(self.inner, "prefilter", False)

    @property
    def uses_entities(self) -> bool:
        return getattr(self.inner, "uses_entities", False)

    def depth_for(self, limit: int) -> int:
        if self.fixed is not None:
            return max(self.fixed, 1)
        return max(1, math.ceil(limit * self.factor))

    async def retrieve(self, query: str, ctx: Context):
        return await self.inner.retrieve(
            query, replace(ctx, limit=self.depth_for(ctx.limit))
        )


def unwrap(channel: Any) -> Any:
    while isinstance(channel, Depth):
        channel = channel.inner
    return channel


def is_hashing(channel: Any) -> bool:
    """A dense channel over the built-in hashing embedder."""
    embedder = getattr(unwrap(channel), "embedder", None)
    while isinstance(embedder, CachedEmbedder):
        embedder = embedder.inner
    return isinstance(embedder, HashingEmbedder)


def _with(channel: Any, **changes: Any) -> Any:
    """A copy of a dataclass channel with some fields changed (if it has them)."""
    if not is_dataclass(channel):
        return channel
    names = {f.name for f in fields(channel)}
    keep = {k: v for k, v in changes.items() if k in names}
    return replace(channel, **keep) if keep else channel


def describe_filter(channel: Any) -> tuple[str, str]:
    """(filter, index) for EXPLAIN: where the point-in-time filter runs."""
    c = unwrap(channel)
    kind = type(c).__name__
    pushed = bool(getattr(c, "prefilter", False))
    if kind == "BM25":
        return ("pushdown", "mask, snapshot statistics") if pushed else ("post", "")
    if kind == "Exact":
        return ("pushdown", "mask") if pushed else ("post", "")
    if kind == "Dense":
        return ("pushdown", "index where") if pushed else ("post", "")
    if kind == "Graph":
        return "post", "edges valid at as_of"
    if kind == "External":
        return ("pushdown", "store where") if pushed else ("post", "")
    return ("pushdown", "") if pushed else ("post", "")


# -- drafts ------------------------------------------------------------------------


@dataclass
class Entry:
    channel: Any
    weight: float
    factor: float = 1.0
    fixed: int | None = None
    skipped: str | None = None
    est_rows: int | None = None
    est_ms: float | None = None


@dataclass
class Draft:
    """A plan being made: start from a pipeline, change it, `finish()`."""

    optimizer: str
    query: str
    k: int
    ctx: PlanContext
    entries: list[Entry]
    rrf_k: int
    pin_exact: bool
    tiebreak: str
    filter_stage: str
    dedupe: Dedupe | None
    oversample: int
    max_rounds: int
    rewrite: Callable[[str], str] | None = None
    preset: str | None = None
    profile: str | None = None
    budget_ms: float | None = None
    decisions: list[Decision] = field(default_factory=list)
    in_force: int | None = None

    @classmethod
    def of(cls, optimizer: str, query: str, k: int, ctx: PlanContext) -> "Draft":
        base = ctx.base
        fuse = base.fuse
        weights = dict(getattr(fuse, "weights", {}))
        return cls(
            optimizer=optimizer,
            query=query,
            k=k,
            ctx=ctx,
            entries=[
                Entry(c, float(weights.get(c.name, 1.0)), *_depth_of(c))
                for c in base.channels
            ],
            rrf_k=getattr(fuse, "k", 60),
            pin_exact=getattr(fuse, "pin_exact", True),
            tiebreak=getattr(fuse, "tiebreak", "evidence"),
            filter_stage=base.filter_stage,
            dedupe=base.dedupe,
            oversample=base.oversample,
            max_rounds=base.max_rounds,
            rewrite=base.query_rewrite,
        )

    def decide(self, rule: str, action: str, reason: str, source: str = "rule"):
        self.decisions.append(Decision(rule, action, reason, source))

    def entry(self, name: str) -> Entry | None:
        return next((e for e in self.entries if e.channel.name == name), None)

    def live(self) -> list[Entry]:
        return [e for e in self.entries if e.skipped is None]

    @property
    def rewritten(self) -> str | None:
        if self.rewrite is None:
            return None
        text = self.rewrite(self.query)
        return text if text != self.query else None

    def finish(self) -> Plan:
        base = self.ctx.base
        channels: list[Channel] = []
        scans: list[Scan] = []
        rewritten = self.rewritten
        for e in self.entries:
            c = e.channel
            filt, index = describe_filter(c)
            text = (
                "rewritten"
                if rewritten is not None and not getattr(c, "uses_entities", False)
                else "as given"
            )
            if e.fixed is not None:
                depth = f"{e.fixed} (fixed)"
            elif e.factor != 1.0:
                depth = f"{e.factor:g} x k * oversample"
            else:
                depth = "k * oversample"
            scans.append(
                Scan(
                    channel=c.name,
                    kind=type(unwrap(c)).__name__,
                    weight=round(e.weight, 6),
                    depth=depth,
                    depth_factor=e.factor,
                    depth_fixed=e.fixed,
                    filter=filt,
                    index=index,
                    query=text,
                    skipped=e.skipped,
                    est_rows=e.est_rows,
                    est_ms=None if e.est_ms is None else round(e.est_ms, 3),
                )
            )
            if e.skipped is not None:
                continue
            inner = unwrap(c)
            if e.factor != 1.0 or e.fixed is not None:
                channels.append(Depth(inner, e.factor, e.fixed))
            else:
                channels.append(inner)
        weights = {e.channel.name: e.weight for e in self.entries}
        fuse = RRF(
            k=self.rrf_k,
            weights=weights,
            pin_exact=self.pin_exact,
            tiebreak=self.tiebreak,
        )
        pipeline = Pipeline(
            channels,
            fuse=fuse,
            filter=base.filter,
            rerank=base.rerank,
            oversample=self.oversample,
            max_rounds=self.max_rounds,
            dedupe=self.dedupe,
            filter_stage=self.filter_stage,
            query_rewrite=self.rewrite,
        )
        corpus = self.ctx.corpus
        plan = Plan(
            optimizer=self.optimizer,
            k=self.k,
            query=self.query,
            scans=tuple(scans),
            rrf_k=self.rrf_k,
            weights=weights,
            pin_exact=self.pin_exact,
            tiebreak=self.tiebreak,
            filter_stage=self.filter_stage,
            dedupe=_dedupe_setting(self.dedupe),
            oversample=self.oversample,
            max_rounds=self.max_rounds,
            rerank=base.rerank is not None,
            rewritten=rewritten,
            preset=self.preset,
            profile=self.profile,
            as_of=self.ctx.as_of,
            scope=self.ctx.scope,
            known_at=self.ctx.known_at,
            epoch=self.ctx.epoch,
            records=len(corpus) if corpus is not None else None,
            in_force=self.in_force,
            budget_ms=self.budget_ms,
            decisions=tuple(self.decisions),
            caches=tuple(self.ctx.caches),
            pipeline=pipeline,
        )
        pipeline.plan_info = {
            "plan.optimizer": plan.optimizer,
            "plan.preset": plan.preset,
            "plan.fingerprint": plan.fingerprint,
            "plan.profile": plan.profile,
            "plan.decisions": len(plan.decisions),
            "plan.est_ms": plan.est_ms,
        }
        pipeline.plan_est = {
            s.channel: {"est_rows": s.est_rows, "est_ms": s.est_ms} for s in plan.scans
        }
        return plan


def _depth_of(channel: Any) -> tuple[float, int | None]:
    if isinstance(channel, Depth):
        return channel.factor, channel.fixed
    return 1.0, None


def _dedupe_setting(dedupe: Dedupe | None) -> float | str | None:
    if dedupe is None:
        return None
    return "exact" if dedupe.near is None else dedupe.near


# -- the identity planner --------------------------------------------------------


@dataclass
class Identity:
    """The pipeline as given: what `optimizer=None` runs, as a plan (EXPLAIN)."""

    name: str = "none"

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        draft = Draft.of(self.name, query, k, ctx)
        draft.in_force = ctx.in_force()
        return draft.finish()


# -- running a plan ----------------------------------------------------------------


async def make_plan(optimizer: Any, query: str, k: int, ctx: PlanContext) -> Plan:
    """Plan inside a `recensio.plan` span."""
    attrs = {"optimizer": getattr(optimizer, "name", type(optimizer).__name__)}
    with tracing.span("recensio.plan", "span", attrs) as s:
        plan = optimizer.plan(query, k, ctx)
        if s is not None:
            tracing.set_attrs(
                s,
                {
                    "preset": plan.preset,
                    "fingerprint": plan.fingerprint,
                    "profile": plan.profile,
                    "decisions": len(plan.decisions),
                    "est_ms": plan.est_ms,
                },
            )
            tracing.set_io(
                s,
                "output",
                {
                    "decisions": [
                        {"rule": d.rule, "action": d.action, "source": d.source}
                        for d in plan.decisions
                    ]
                },
            )
    return plan


async def execute(
    plan: Plan,
    ctx: PlanContext,
    *,
    analyze: bool = False,
    observe: Callable[[Plan, SearchTrace], None] | None = None,
) -> Plan | list:
    """Run a plan. With `analyze`, return the plan with what it did; else hits."""
    pipe: Pipeline = plan.pipeline
    kw = {
        "corpus": ctx.corpus,
        "as_of": ctx.as_of,
        "scope": ctx.scope,
        "known_at": ctx.known_at,
    }
    if not analyze and observe is None:
        return await pipe.search(plan.query, plan.k, **kw)
    trace = SearchTrace(probe_withheld=analyze)
    t0 = time.perf_counter()
    hits = await pipe.search(plan.query, plan.k, trace=trace, **kw)
    total = (time.perf_counter() - t0) * 1000
    if observe is not None:
        observe(plan, trace)
    if not analyze:
        return hits
    return plan.with_analysis(analysis_of(trace, pipe, hits, total))


def analysis_of(
    trace: SearchTrace, pipe: Pipeline, hits: list, total_ms: float
) -> Analysis:
    last = trace.last
    depths = {c.name: c for c in pipe.channels}
    channels = []
    if last is not None:
        for run in last.channels:
            c = depths.get(run.name)
            depth = c.depth_for(last.limit) if hasattr(c, "depth_for") else last.limit
            channels.append(
                ChannelActual(run.name, depth, len(run.hits), round(run.ms, 3))
            )
    dropped: dict[str, int] = {}
    collapsed = 0
    if last is not None:
        for d in last.dropped:
            dropped[d.stage] = dropped.get(d.stage, 0) + 1
        collapsed = len(last.collapsed)
    return Analysis(
        rounds=len(trace.rounds),
        channels=tuple(channels),
        dropped=dropped,
        collapsed=collapsed,
        total_ms=round(total_ms, 3),
        hits=tuple(hits),
    )


__all__ = [
    "Depth",
    "Draft",
    "Entry",
    "Identity",
    "Optimizer",
    "PlanContext",
    "describe_filter",
    "execute",
    "is_hashing",
    "make_plan",
    "unwrap",
]
