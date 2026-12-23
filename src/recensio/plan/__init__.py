"""Query planning: optimizers that choose how a search runs, and EXPLAIN.

    plan = await ledger.explain("refund window", 5, as_of=d, optimizer="balanced")
    print(plan)                      # EXPLAIN text; plan.to_dict() for JSON
    hits = await ledger.search("refund window", 5, as_of=d, optimizer="rule")

`optimizer=None` (the default everywhere) runs the pipeline exactly as
given; nothing here is involved. See docs/optimizers.md.
"""

from typing import Any

from recensio.plan.cost import CostOptimizer, PlanStats  # noqa: E402
from recensio.plan.model import (
    Analysis,
    CacheUse,
    ChannelActual,
    Decision,
    Plan,
    Scan,
    explain_text,
)
from recensio.plan.optimizers import (  # noqa: E402
    PRESETS,
    Legacy,
    Preset,
    RuleOptimizer,
)
from recensio.plan.planner import (
    Depth,
    Draft,
    Identity,
    Optimizer,
    PlanContext,
    execute,
    make_plan,
)

OPTIMIZERS: dict[str, Any] = {
    "none": Identity,
    "rule": RuleOptimizer,
    "cost": CostOptimizer,
    "legacy": Legacy,
    **{name: (lambda n=name: Preset(n)) for name in PRESETS if name != "legacy"},
}


_SHARED: dict[str, Any] = {}


def resolve(optimizer: Any) -> Any:
    """An optimizer from a name ("rule", "balanced"...) or an instance; None
    stays None. A name gives one shared instance per process, so the cost
    optimizer's statistics accumulate; pass your own instance to keep them
    apart."""
    if optimizer is None or hasattr(optimizer, "plan"):
        return optimizer
    if isinstance(optimizer, str) and optimizer.endswith(".json"):
        from recensio.plan.tune import Tuned

        return Tuned.load(optimizer)
    if isinstance(optimizer, str) and optimizer == "tuned":
        raise ValueError("tuned needs a profile: Tuned.load(path) or 'path.json'")
    if isinstance(optimizer, str):
        shared = _SHARED.get(optimizer)
        if shared is not None:
            return shared
        make = OPTIMIZERS.get(optimizer)
        if make is None:
            known = ", ".join(sorted(OPTIMIZERS))
            raise ValueError(f"unknown optimizer {optimizer!r} (known: {known})")
        shared = _SHARED[optimizer] = make()
        return shared
    raise TypeError(f"not an optimizer: {optimizer!r}")


__all__ = [
    "OPTIMIZERS",
    "Analysis",
    "CacheUse",
    "ChannelActual",
    "CostOptimizer",
    "Decision",
    "Depth",
    "Draft",
    "Identity",
    "Legacy",
    "Optimizer",
    "PRESETS",
    "Plan",
    "PlanContext",
    "PlanStats",
    "Preset",
    "RuleOptimizer",
    "Scan",
    "execute",
    "explain_text",
    "make_plan",
    "resolve",
]
