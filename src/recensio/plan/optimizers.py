"""The built-in optimizers and presets.

- `RuleOptimizer` ("rule"): deterministic rewrites, no statistics.
- `Legacy` ("legacy"): the ranking before 0.2, for comparison: the filter on
  the fused list, BM25 over every version, ties by id.
- `Preset(name, **overrides)`: "fast", "balanced", "audit-exact", "legacy".

No optimizer changes what the point-in-time filter keeps: plans differ in
depth, channels, weights, the query text channels score and caching, never
in which records are in force. Each choice is recorded as a `Decision`.
"""

from dataclasses import dataclass, field
from typing import Any

from recensio.plan.model import Plan
from recensio.plan.planner import Draft, PlanContext, _with, is_hashing, unwrap
from recensio.query.stopwords import QuestionWords
from recensio.retrieval.dedupe import Dedupe


@dataclass
class RuleOptimizer:
    """Rewrites that need no statistics:

    - the point-in-time filter runs inside every channel that can take it
      (BM25 and exact through the validity mask, dense through `where`) and
      on each channel's list before fusion;
    - the exact channel is skipped when the query names no entity;
    - question words and list markers are dropped from the query the text
      channels score (`QuestionWords`);
    - the dense channel's weight is multiplied by `hashing_weight` when it is
      the built-in hashing embedder (a stand-in, not a semantic model);
    - repeated passages are collapsed (`Dedupe`).
    """

    name: str = "rule"
    stopwords: bool = True
    skip_unused_exact: bool = True
    hashing_weight: float | None = 0.5
    dedupe: Dedupe = field(default_factory=Dedupe)

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        draft = Draft.of(self.name, query, k, ctx)
        self.apply(draft)
        draft.in_force = ctx.in_force()
        return draft.finish()

    def apply(self, d: Draft) -> None:
        if d.filter_stage != "channel":
            d.filter_stage = "channel"
            d.decide(
                "filter", "per channel before fusion", "rank among records in force"
            )
        for e in d.entries:
            inner = unwrap(e.channel)
            if getattr(inner, "prefilter", True) is False:
                e.channel = _with(inner, prefilter=True)
                d.decide(
                    "pushdown",
                    f"{inner.name}: filter inside the channel",
                    "score only records in force",
                )
        if self.skip_unused_exact:
            exact = next(
                (e for e in d.entries if type(unwrap(e.channel)).__name__ == "Exact"),
                None,
            )
            corpus = d.ctx.corpus
            if (
                exact is not None
                and corpus is not None
                and not corpus.query_entities(d.query, ancestors=True)
            ):
                exact.skipped = "query names no entity"
                d.decide("skip", "exact", "the query names no entity")
        if self.stopwords and d.rewrite is None:
            rewrite = QuestionWords()
            text = rewrite(d.query)
            if text != d.query:
                d.rewrite = rewrite
                d.decide(
                    "stopwords",
                    f"text channels score {text!r}",
                    "question words and list markers carry no topic",
                )
        if self.hashing_weight is not None:
            for e in d.entries:
                if is_hashing(e.channel) and self.hashing_weight != 1.0:
                    old = e.weight
                    e.weight = round(e.weight * self.hashing_weight, 6)
                    d.decide(
                        "hashing",
                        f"{e.channel.name} weight {old:g} -> {e.weight:g}",
                        "the built-in hashing embedder is not a semantic model",
                    )
        if d.dedupe is None and self.dedupe is not None:
            d.dedupe = self.dedupe
            d.decide(
                "dedupe",
                f"collapse repeats near={self.dedupe.near}",
                "one slot per passage",
            )


@dataclass
class Legacy:
    """The ranking before 0.2, for before/after comparison: the
    point-in-time filter on the fused list, BM25 (and exact) scored over every
    version, RRF ties by id. Collapsing repeats and windows are unchanged."""

    name: str = "legacy"

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        d = Draft.of(self.name, query, k, ctx)
        d.preset = "legacy"
        self.apply(d)
        d.in_force = ctx.in_force()
        return d.finish()

    def apply(self, d: Draft) -> None:
        d.filter_stage = "fused"
        d.tiebreak = "id"
        d.decide("filter", "on the fused list", "legacy ranking", "preset")
        d.decide("tiebreak", "record id", "legacy ranking", "preset")
        for e in d.entries:
            inner = unwrap(e.channel)
            if type(inner).__name__ in ("BM25", "Exact") and getattr(
                inner, "prefilter", False
            ):
                e.channel = _with(inner, prefilter=False)
                d.decide(
                    "pushdown",
                    f"{inner.name}: off",
                    "legacy: statistics over every version",
                    "preset",
                )


PRESETS = ("fast", "balanced", "audit-exact", "legacy")
_SETTINGS = {"oversample", "max_rounds", "weights", "rrf_k", "dedupe", "stopwords"}


@dataclass
class Preset:
    """A named plan, with any setting overridden:
    `Preset("balanced", oversample=6)`.

    - fast: rule rewrites; exact and lexical only (dense only over an external
      index that takes filters); oversample 2, at most 2 rounds; exact repeats
      collapsed.
    - balanced: the cost optimizer (rule rewrites, depth from selectivity, a
      soft `budget_ms`), oversample 4, near repeats collapsed; with
      `profile=` (a `Profile` or a path), its tuned settings on top.
    - audit-exact: every channel; lexical depth = every record (no
      truncation); deepen until no channel saturates; the pipeline's own
      weights; repeats collapsed with every copy listed in `Hit.duplicates`.
    - legacy: see `Legacy`.
    """

    preset: str
    overrides: dict[str, Any] = field(default_factory=dict)

    def __init__(self, preset: str, **overrides: Any) -> None:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset {preset!r} (known: {', '.join(PRESETS)})")
        unknown = set(overrides) - _SETTINGS - set(self._extra())
        if unknown:
            raise ValueError(f"unknown preset settings: {', '.join(sorted(unknown))}")
        self.preset = preset
        self.overrides = overrides
        self._cost: Any = None
        self._tuned: Any = None

    def observe(self, plan: Plan, trace: Any) -> None:
        if self._cost is not None:
            self._cost.observe(plan, trace)

    @property
    def profile(self) -> Any:
        return self._tuned.profile if self._tuned is not None else None

    def _cost_optimizer(self, stop: bool) -> Any:
        if self._cost is None:
            from recensio.plan.cost import CostOptimizer, PlanStats

            self._cost = CostOptimizer(
                stopwords=stop,
                latency_budget_ms=self.overrides.get("budget_ms"),
                stats=self.overrides.get("stats") or PlanStats(),
            )
        return self._cost

    @staticmethod
    def _extra() -> tuple[str, ...]:
        return ("budget_ms", "profile", "stats")

    @property
    def name(self) -> str:
        return self.preset

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        d = Draft.of(self.preset, query, k, ctx)
        d.preset = self.preset
        stop = self.overrides.get("stopwords", True)
        if self.preset == "legacy":
            Legacy().apply(d)
        elif self.preset == "fast":
            RuleOptimizer(stopwords=stop).apply(d)
            self._fast(d)
        elif self.preset == "audit-exact":
            RuleOptimizer(
                stopwords=stop, skip_unused_exact=False, hashing_weight=None
            ).apply(d)
            self._audit(d)
        else:
            self._balanced(d, stop)
        self._override(d)
        d.in_force = d.ctx.in_force() if d.in_force is None else d.in_force
        return d.finish()

    def _balanced(self, d: Draft, stop: bool) -> None:
        d.oversample, d.dedupe = 4, Dedupe(0.9)
        self._cost_optimizer(stop).apply(d)
        profile = self.overrides.get("profile")
        if profile is not None:
            if self._tuned is None:
                from recensio.plan.tune import Tuned

                self._tuned = Tuned(profile)
            self._tuned.apply_profile(d)

    def _fast(self, d: Draft) -> None:
        for e in d.entries:
            inner = unwrap(e.channel)
            kind = type(inner).__name__
            if kind == "Graph" and e.skipped is None:
                e.skipped = "fast: no graph expansion"
                d.decide("skip", "graph", "fast preset", "preset")
            if (
                kind == "Dense"
                and e.skipped is None
                and getattr(inner, "index", None) is None
            ):
                e.skipped = "fast: dense only over an external filtering index"
                d.decide("skip", "dense", "fast preset: in-memory dense", "preset")
        d.oversample, d.max_rounds, d.dedupe = 2, 2, Dedupe(near=None)
        d.decide("depth", "oversample 2, max_rounds 2", "fast preset", "preset")

    def _audit(self, d: Draft) -> None:
        corpus = d.ctx.corpus
        n = len(corpus) if corpus is not None else None
        for e in d.entries:
            if type(unwrap(e.channel)).__name__ == "BM25" and n:
                e.fixed = n
                d.decide(
                    "depth",
                    f"lexical depth {n} (every record)",
                    "audit: no truncation",
                    "preset",
                )
        d.max_rounds = 32
        d.dedupe = Dedupe(0.9)
        d.decide(
            "deepen",
            "until no channel saturates (max_rounds 32)",
            "audit: exhaustive",
            "preset",
        )

    def _override(self, d: Draft) -> None:
        o = self.overrides
        if "oversample" in o:
            d.oversample = int(o["oversample"])
        if "max_rounds" in o:
            d.max_rounds = int(o["max_rounds"])
        if "rrf_k" in o:
            d.rrf_k = int(o["rrf_k"])
        if "weights" in o:
            for name, w in o["weights"].items():
                e = d.entry(name)
                if e is not None:
                    e.weight = float(w)
        if "dedupe" in o:
            v = o["dedupe"]
            d.dedupe = None if v is None else Dedupe(None if v == "exact" else float(v))
        for key in ("oversample", "max_rounds", "rrf_k", "weights", "dedupe"):
            if key in o:
                d.decide("override", f"{key} = {o[key]}", "set by the caller", "preset")


__all__ = ["PRESETS", "Legacy", "Preset", "RuleOptimizer"]
