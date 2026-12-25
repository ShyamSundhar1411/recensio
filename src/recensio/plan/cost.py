"""The cost optimizer: the rule rewrites, plus depth and budgets from statistics.

Statistics are cheap and kept per optimizer (`PlanStats`):

- in-force selectivity *s*: records in force / records, from the validity
  mask (cached per revision boundary);
- per channel, an exponentially weighted mean of milliseconds per unit of
  depth, learned from the searches the optimizer plans (`observe`).

Decisions:

- **depth** of channels the filter runs after (graph, an external store that
  cannot take the filter): asked `1 / s` times deeper (at most 8), so a
  selective date does not cost extra rounds, each of which re-runs every
  channel. Channels that filter while they search need no extra depth.
- **soft latency budget** (`latency_budget_ms`): when the estimate is over
  it, depth is reduced first (oversample down to 1). A channel is never
  dropped; if the budget still cannot be met, the plan says so.
- **external pushdown**: an `External` channel whose store takes a filter
  (`search(query, k, where=...)`) gets the filter pushed down when *s* is
  below `pushdown_below`; otherwise it is post-filtered and asked deeper.
"""

import math
from dataclasses import dataclass, field

from recensio.plan.model import Plan
from recensio.plan.optimizers import RuleOptimizer
from recensio.plan.planner import Draft, PlanContext, _with, describe_filter, unwrap
from recensio.retrieval.trace import SearchTrace

MAX_FACTOR = 8.0


@dataclass
class PlanStats:
    """Milliseconds per unit of depth, per channel (EWMA)."""

    alpha: float = 0.3
    ms_per_row: dict[str, float] = field(default_factory=dict)
    runs: dict[str, int] = field(default_factory=dict)

    def observe(self, plan: Plan, trace: SearchTrace) -> None:
        last = trace.last
        if last is None:
            return
        factors = {s.channel: s for s in plan.scans}
        for run in last.channels:
            scan = factors.get(run.name)
            depth = _depth(scan, last.limit)
            rate = run.ms / max(depth, 1)
            old = self.ms_per_row.get(run.name)
            self.ms_per_row[run.name] = (
                rate if old is None else old + self.alpha * (rate - old)
            )
            self.runs[run.name] = self.runs.get(run.name, 0) + 1

    def estimate(self, channel: str, depth: int) -> float | None:
        rate = self.ms_per_row.get(channel)
        return None if rate is None else rate * depth


def _takes_filter(external) -> bool:
    """The store can be given the filter: with `pushdown="auto"`, only in a
    language it is known to understand (see `External`)."""
    if getattr(external, "pushdown", False) == "auto":
        return bool(getattr(external, "pushable", False))
    return bool(getattr(external, "can_push", False))


def _depth(scan, limit: int) -> int:
    if scan is None:
        return limit
    if scan.depth_fixed is not None:
        return scan.depth_fixed
    return max(1, math.ceil(limit * scan.depth_factor))


@dataclass
class CostOptimizer(RuleOptimizer):
    name: str = "cost"
    latency_budget_ms: float | None = None
    pushdown_below: float = 0.5
    stats: PlanStats = field(default_factory=PlanStats)

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        draft = Draft.of(self.name, query, k, ctx)
        self.apply(draft)
        return draft.finish()

    def observe(self, plan: Plan, trace: SearchTrace) -> None:
        self.stats.observe(plan, trace)

    def apply(self, d: Draft) -> None:
        super().apply(d)
        corpus = d.ctx.corpus
        n = len(corpus) if corpus is not None else None
        d.in_force = d.ctx.in_force()
        s = (d.in_force / n) if (n and d.in_force is not None) else 1.0
        for e in d.live():
            inner = unwrap(e.channel)
            if type(inner).__name__ == "External" and _takes_filter(inner):
                push = s < self.pushdown_below
                if push != bool(getattr(inner, "pushdown", False)):
                    e.channel = _with(inner, pushdown=push)
                d.decide(
                    "pushdown",
                    f"{inner.name}: {'filter in the store' if push else 'post-filter'}",
                    f"selectivity {s:.2f} {'<' if push else '>='} {self.pushdown_below}",
                    "cost",
                )
            filt, _ = describe_filter(e.channel)
            if filt == "post" and s < 1.0 and e.fixed is None:
                e.factor = round(min(MAX_FACTOR, 1.0 / max(s, 1e-9)), 2)
                d.decide(
                    "depth",
                    f"{e.channel.name} x{e.factor:g}",
                    f"filtered after the channel; {d.in_force} of {n} records in force",
                    "cost",
                )
        self._estimate(d, n, s)
        if self.latency_budget_ms is not None:
            d.budget_ms = self.latency_budget_ms
            self._budget(d, n, s)

    def _estimate(self, d: Draft, n: int | None, s: float) -> None:
        limit = max(d.k * d.oversample, d.k)
        for e in d.live():
            depth = e.fixed if e.fixed is not None else math.ceil(limit * e.factor)
            filt, _ = describe_filter(e.channel)
            if n is not None:
                in_force = d.in_force if d.in_force is not None else n
                e.est_rows = (
                    min(depth, in_force)
                    if filt == "pushdown"
                    else round(min(depth, n) * s)
                )
            e.est_ms = self.stats.estimate(e.channel.name, depth)

    def _total(self, d: Draft) -> float | None:
        known = [e.est_ms for e in d.live() if e.est_ms is not None]
        return sum(known) if known else None

    def _budget(self, d: Draft, n: int | None, s: float) -> None:
        total = self._total(d)
        if total is None:
            d.decide(
                "budget",
                "no estimate yet",
                "no statistics for these channels",
                "budget",
            )
            return
        while total is not None and total > self.latency_budget_ms and d.oversample > 1:
            d.oversample -= 1
            self._estimate(d, n, s)
            new = self._total(d)
            d.decide(
                "budget",
                f"oversample {d.oversample + 1} -> {d.oversample}",
                f"est {total:.2f} ms over budget {self.latency_budget_ms:g} ms",
                "budget",
            )
            total = new
        if total is not None and total > self.latency_budget_ms:
            d.decide(
                "budget",
                "not met at oversample 1; no channel dropped",
                f"est {total:.2f} ms",
                "budget",
            )


__all__ = ["MAX_FACTOR", "CostOptimizer", "PlanStats"]
