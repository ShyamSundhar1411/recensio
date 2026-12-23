"""What a planned search will do, why, and (after EXPLAIN ANALYZE) what it did.

A `Plan` is built per query by an optimizer and compiled into an ordinary
`Pipeline` (`plan.pipeline`), which runs exactly as a pipeline you build by
hand would. Everything that can change results is in the plan's
settings, hashed into `fingerprint`; estimates, caches and the analysis are
not, so two runs compare plan for plan.
"""

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from typing import Any, Mapping

from recensio.filters import AsOf


@dataclass(frozen=True)
class Decision:
    """One choice an optimizer made, and why."""

    rule: str
    action: str
    reason: str
    source: str = "rule"  # "rule" | "cost" | "budget" | "tuned" | "preset"


@dataclass(frozen=True)
class Scan:
    """One channel as planned."""

    channel: str
    kind: str
    weight: float
    depth: str = "k * oversample"  # how deep it is asked, as text
    depth_factor: float = 1.0
    depth_fixed: int | None = None
    filter: str = "post"  # "pushdown" | "post": where the point-in-time filter runs
    index: str = ""  # what the pushdown uses: "mask", "where", "valid edges", ...
    query: str = "as given"  # "as given" | "rewritten"
    skipped: str | None = None  # why it does not run
    est_rows: int | None = None
    est_ms: float | None = None


@dataclass(frozen=True)
class CacheUse:
    kind: str  # "corpus" | "mask"
    key: str
    hit: bool


@dataclass(frozen=True)
class ChannelActual:
    channel: str
    depth: int
    hits: int
    ms: float


@dataclass(frozen=True)
class Analysis:
    """What the search did (EXPLAIN ANALYZE), from its `SearchTrace`."""

    rounds: int
    channels: tuple[ChannelActual, ...]
    dropped: Mapping[str, int]  # by stage: "filter", "pushdown"
    collapsed: int
    total_ms: float
    hits: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Plan:
    optimizer: str
    k: int
    query: str
    scans: tuple[Scan, ...]
    rrf_k: int
    weights: Mapping[str, float]
    pin_exact: bool = True
    tiebreak: str = "evidence"
    filter_stage: str = "channel"
    dedupe: float | str | None = (
        0.9  # near threshold; "exact" (exact repeats only); None off
    )
    oversample: int = 4
    max_rounds: int = 4
    rerank: bool = False
    rewritten: str | None = None  # the query the text-scoring channels see
    preset: str | None = None
    profile: str | None = None  # hash of the tuned profile
    as_of: AsOf = None
    scope: str | None = None
    known_at: datetime | None = None
    epoch: int | None = None
    records: int | None = None
    in_force: int | None = None
    budget_ms: float | None = None
    decisions: tuple[Decision, ...] = ()
    caches: tuple[CacheUse, ...] = ()
    analysis: Analysis | None = None
    pipeline: Any = field(default=None, compare=False, repr=False)

    # -- identity ---------------------------------------------------------------

    def settings(self) -> dict[str, Any]:
        """Everything that can change which hits come back, and in what order."""
        return {
            "scans": [
                {
                    "channel": s.channel,
                    "kind": s.kind,
                    "weight": s.weight,
                    "depth_factor": s.depth_factor,
                    "depth_fixed": s.depth_fixed,
                    "filter": s.filter,
                    "query": s.query,
                    "skipped": s.skipped is not None,
                }
                for s in self.scans
            ],
            "rrf_k": self.rrf_k,
            "weights": dict(sorted(self.weights.items())),
            "pin_exact": self.pin_exact,
            "tiebreak": self.tiebreak,
            "filter_stage": self.filter_stage,
            "dedupe": self.dedupe,
            "oversample": self.oversample,
            "max_rounds": self.max_rounds,
            "rerank": self.rerank,
            "rewritten": self.rewritten,
            "profile": self.profile,
        }

    @property
    def fingerprint(self) -> str:
        raw = json.dumps(self.settings(), sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()[:12]

    @property
    def est_ms(self) -> float | None:
        known = [s.est_ms for s in self.scans if s.est_ms is not None and not s.skipped]
        return round(sum(known), 3) if known else None

    def with_analysis(self, analysis: Analysis) -> "Plan":
        return replace(self, analysis=analysis)

    @property
    def hits(self) -> list[Any]:
        """The hits of an analysed plan (EXPLAIN ANALYZE)."""
        return list(self.analysis.hits) if self.analysis else []

    # -- output -----------------------------------------------------------------

    def to_dict(self, hits: bool = False) -> dict[str, Any]:
        d = asdict(self)
        d.pop("pipeline", None)
        d["fingerprint"] = self.fingerprint
        d["est_ms"] = self.est_ms
        if self.analysis is not None:
            d["analysis"]["hits"] = (
                [h.model_dump(mode="json") for h in self.analysis.hits] if hits else []
            )
        return json.loads(json.dumps(d, default=_json))

    def __str__(self) -> str:
        return explain_text(self)


def _json(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return str(value)


def _when(plan: Plan) -> str:
    parts = [f"k={plan.k}"]
    if plan.as_of is not None:
        as_of = (
            {b: d.isoformat() for b, d in plan.as_of.items()}
            if isinstance(plan.as_of, Mapping)
            else plan.as_of.isoformat()
        )
        parts.append(f"as_of={as_of}")
    if plan.scope is not None:
        parts.append(f"scope={plan.scope}")
    if plan.known_at is not None:
        parts.append(f"known_at={plan.known_at.isoformat()}")
    name = plan.optimizer + (f" preset={plan.preset}" if plan.preset else "")
    parts.append(f"optimizer={name}")
    parts.append(f"fingerprint={plan.fingerprint}")
    if plan.epoch is not None:
        parts.append(f"epoch={plan.epoch}")
    return " ".join(parts)


def explain_text(plan: Plan) -> str:
    """EXPLAIN as text, outermost step first."""
    actual = {c.channel: c for c in plan.analysis.channels} if plan.analysis else {}
    lines = [f"Search {_when(plan)}"]
    if plan.records is not None:
        force = f", in force {plan.in_force}" if plan.in_force is not None else ""
        lines.append(f"  records {plan.records}{force}")
    if plan.rewritten is not None:
        lines.append(f"  query for text channels: {plan.rewritten!r}")
    indent = "-> "
    if plan.rerank:
        lines.append(f"{indent}Rerank")
        indent = "  " + indent
    if plan.dedupe is not None:
        tail = f"   actual collapsed {plan.analysis.collapsed}" if plan.analysis else ""
        lines.append(f"{indent}Dedupe near={plan.dedupe}{tail}")
        indent = "  " + indent
    weights = ", ".join(f"{c} {w:g}" for c, w in plan.weights.items())
    fuse = f"Fuse RRF k={plan.rrf_k} {{{weights}}} tiebreak={plan.tiebreak}"
    filt = (
        "Filter point-in-time, per channel before fusion"
        if plan.filter_stage == "channel"
        else "Filter point-in-time, on the fused list (legacy)"
    )
    if plan.analysis:
        dropped = ", ".join(
            f"{s} {n}" for s, n in sorted(plan.analysis.dropped.items())
        )
        filt += f"   actual dropped {dropped or 0}"
    order = [fuse, filt] if plan.filter_stage == "channel" else [filt, fuse]
    for step in order:
        lines.append(f"{indent}{step}")
        indent = "  " + indent
    for s in plan.scans:
        label = "Expand" if s.kind == "Graph" else "Scan"
        head = f"{indent}{label:<6} {s.channel:<8}"
        if s.skipped:
            lines.append(f"{head} skipped: {s.skipped}")
            continue
        bits = [f"depth {s.depth}", f"filter {s.filter}"]
        if s.index:
            bits.append(s.index)
        if s.query != "as given":
            bits.append(f"query {s.query}")
        if s.est_ms is not None:
            bits.append(f"est {s.est_ms:.2f} ms")
        if s.est_rows is not None:
            bits.append(f"est rows {s.est_rows}")
        a = actual.get(s.channel)
        if a is not None:
            bits.append(f"actual depth {a.depth}, {a.hits} hits, {a.ms:.2f} ms")
        lines.append(f"{head} " + ", ".join(bits))
    deepen = f"Deepen oversample {plan.oversample}, max_rounds {plan.max_rounds}"
    if plan.analysis:
        deepen += f", actual rounds {plan.analysis.rounds}"
    lines.append(deepen)
    if plan.budget_ms is not None:
        est = f"{plan.est_ms:.2f}" if plan.est_ms is not None else "?"
        lines.append(f"Budget {plan.budget_ms:g} ms (soft), est {est} ms")
    if plan.caches:
        lines.append(
            "Caches: "
            + ", ".join(f"{c.kind} {'hit' if c.hit else 'miss'}" for c in plan.caches)
        )
    if plan.profile:
        lines.append(f"Profile {plan.profile}")
    if plan.analysis:
        lines.append(f"Total {plan.analysis.total_ms:.2f} ms")
    if plan.decisions:
        lines.append("Decisions:")
        lines.extend(
            f"  [{d.source}] {d.rule}: {d.action} ({d.reason})" for d in plan.decisions
        )
    return "\n".join(lines)


__all__ = [
    "Analysis",
    "CacheUse",
    "ChannelActual",
    "Decision",
    "Plan",
    "Scan",
    "explain_text",
]
