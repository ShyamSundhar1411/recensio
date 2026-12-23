"""Reports: JSON on disk, a terminal table, and a diff with a regression gate.

report.save("candidate.json")
print(render(report))
d = diff(load_report("baseline.json"), report)
print(render_diff(d))
assert_no_regression(report, load_report("baseline.json"))   # in CI
"""

import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from pydantic import BaseModel, Field

from recensio.eval.metrics import Metrics, QueryResult

# metric -> True when higher is better
DIRECTION: dict[str, bool] = {
    "recall@1": True,
    "recall@3": True,
    "recall@5": True,
    "recall": True,
    "precision": True,
    "mrr": True,
    "ndcg": True,
    "hit_rate": True,
    "temporal_violation_rate": False,
    "temporal_violation_queries": False,
    "empty_rate": False,
    "duplicate_rate": False,
    "latency_p50_ms": False,
    "latency_p95_ms": False,
}
QUALITY = (
    "recall@1",
    "recall@3",
    "recall@5",
    "recall",
    "precision",
    "mrr",
    "ndcg",
    "hit_rate",
)
LATENCY = ("latency_p50_ms", "latency_p95_ms")


class Tolerance(BaseModel):
    """How much worse a metric may get before it counts as a regression.

    Quality and rates: an absolute drop. Latency: the candidate may be up to
    `relative` times slower *and* `absolute_ms` slower (both must be
    exceeded), since timings are noisy.
    """

    absolute: float = 0.0
    relative: float = 0.0
    absolute_ms: float = 0.0


DEFAULT_TOLERANCES: dict[str, Tolerance] = {
    **{m: Tolerance(absolute=0.005) for m in QUALITY},
    "temporal_violation_rate": Tolerance(absolute=0.0),
    "temporal_violation_queries": Tolerance(absolute=0.0),
    "empty_rate": Tolerance(absolute=0.0),
    "duplicate_rate": Tolerance(absolute=0.0),
    **{m: Tolerance(relative=0.5, absolute_ms=5.0) for m in LATENCY},
}


class Report(BaseModel):
    name: str
    created_at: datetime
    k: int
    config: dict[str, Any] = Field(default_factory=dict)
    wall_s: float = 0.0
    overall: Metrics
    by_tag: dict[str, Metrics] = Field(default_factory=dict)
    queries: list[QueryResult] = Field(default_factory=list)

    def save(self, path: str | Path, *, queries: bool = True) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        exclude = None if queries else {"queries"}
        path.write_text(self.model_dump_json(indent=1, exclude=exclude) + "\n")
        return path

    def group(self, tag: str | None) -> Metrics | None:
        return self.overall if tag in (None, "", "all") else self.by_tag.get(tag)


def load_report(path: str | Path) -> Report:
    return Report.model_validate_json(Path(path).read_text())


# -- terminal table --------------------------------------------------------------


def _wanted(tag: str, tags: bool | Iterable[str]) -> bool:
    if isinstance(tags, bool):
        return tags
    return any(tag == t or (t.endswith("*") and tag.startswith(t[:-1])) for t in tags)


def _fmt(value: Any, pct: bool = False) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value * 100:.1f}" if pct else f"{value:.3f}"
    return str(value)


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    out = []
    for n, row in enumerate(rows):
        cells = [
            c.ljust(w) if i == 0 else c.rjust(w)
            for i, (c, w) in enumerate(zip(row, widths))
        ]
        out.append("  ".join(cells).rstrip())
        if n == 0:
            out.append("  ".join("-" * w for w in widths))
    return "\n".join(out)


def _row(label: str, m: Metrics, cutoffs: Sequence[int]) -> list[str]:
    return [
        label,
        str(m.n),
        str(m.n_scored),
        *(_fmt(m.recall_at.get(c)) for c in cutoffs),
        _fmt(m.recall),
        _fmt(m.mrr),
        _fmt(m.ndcg),
        _fmt(m.precision),
        _fmt(m.hit_rate),
        _fmt(m.temporal_violation_rate, pct=True),
        _fmt(m.empty_rate, pct=True),
        _fmt(m.duplicate_rate, pct=True),
        f"{m.latency_p50_ms:.1f}",
        f"{m.latency_p95_ms:.1f}",
    ]


def render(
    report: Report,
    *,
    tags: bool | Iterable[str] = True,
    channels: bool = True,
) -> str:
    """The overall row, then one per tag (`tags`: all, none, or those named
    or matching a "prefix*")."""
    k = report.k
    cutoffs = sorted(report.overall.recall_at)
    header = [
        "group",
        "n",
        "scored",
        *(f"R@{c}" for c in cutoffs),
        f"R@{k}",
        "MRR",
        f"nDCG@{k}",
        f"P@{k}",
        "hit",
        "tviol%",
        "empty%",
        "dup%",
        "p50ms",
        "p95ms",
    ]
    rows = [header, _row("all", report.overall, cutoffs)]
    rows += [_row(t, m, cutoffs) for t, m in report.by_tag.items() if _wanted(t, tags)]
    parts = [f"{report.name}  (k={k}, {report.overall.n} queries, {report.wall_s}s)"]
    parts.append(_table(rows))
    m = report.overall
    if m.violations:
        parts.append(
            "temporal violations: "
            + ", ".join(f"{k}={v}" for k, v in sorted(m.violations.items()))
        )
    if m.stages_p50_ms:
        parts.append(
            "stages p50 ms: "
            + ", ".join(f"{s}={v:.1f}" for s, v in m.stages_p50_ms.items())
        )
    if channels and m.channels:
        crow = [["channel", "hits", "relevant", "unique", "share%"]]
        crow += [
            [c, str(s.hits), str(s.relevant), str(s.unique), _fmt(s.share, pct=True)]
            for c, s in m.channels.items()
        ]
        parts.append(_table(crow))
    if m.errors:
        parts.append(f"errors: {m.errors}")
    return "\n\n".join(parts)


# -- diff ------------------------------------------------------------------------


def metric_value(m: Metrics, name: str) -> float | None:
    """A metric by name; "recall@3" reads the recall cutoffs."""
    if name.startswith("recall@"):
        return m.recall_at.get(int(name.split("@", 1)[1]))
    return getattr(m, name)


class MetricDelta(BaseModel):
    group: str
    metric: str
    baseline: float | None
    candidate: float | None
    delta: float | None
    status: str  # "better" | "worse" | "same" | "regression" | "n/a"


class ReportDiff(BaseModel):
    baseline: str
    candidate: str
    k: tuple[int, int]
    rows: list[MetricDelta]

    @property
    def regressions(self) -> list[MetricDelta]:
        return [r for r in self.rows if r.status == "regression"]


def _status(metric: str, a: float | None, b: float | None, tol: Tolerance) -> str:
    if a is None or b is None:
        return "n/a"
    higher = DIRECTION.get(metric, True)
    gain = (b - a) if higher else (a - b)
    if abs(b - a) < 1e-9:
        return "same"
    if gain > 0:
        return "better"
    loss = -gain
    if metric in LATENCY:
        slower_rel = loss > tol.relative * max(a, 1e-9)
        slower_abs = loss > tol.absolute_ms
        return "regression" if slower_rel and slower_abs else "worse"
    return "regression" if loss > tol.absolute + 1e-12 else "worse"


def _tolerances(
    tolerances: Mapping[str, Tolerance | float | Mapping[str, float]] | None,
) -> dict[str, Tolerance]:
    out = dict(DEFAULT_TOLERANCES)
    for metric, t in (tolerances or {}).items():
        if isinstance(t, Tolerance):
            out[metric] = t
        elif isinstance(t, Mapping):
            out[metric] = Tolerance(**t)
        elif metric in LATENCY:
            out[metric] = Tolerance(relative=float(t), absolute_ms=0.0)
        else:
            out[metric] = Tolerance(absolute=float(t))
    return out


def diff(
    baseline: Report,
    candidate: Report,
    tolerances: Mapping[str, Tolerance | float | Mapping[str, float]] | None = None,
    *,
    tags: bool = True,
    metrics: tuple[str, ...] = tuple(DIRECTION),
) -> ReportDiff:
    tol = _tolerances(tolerances)
    groups = ["all"]
    if tags:
        groups += [t for t in baseline.by_tag if t in candidate.by_tag]
    rows = []
    for g in groups:
        a, b = baseline.group(g), candidate.group(g)
        assert a is not None and b is not None
        for metric in metrics:
            va, vb = metric_value(a, metric), metric_value(b, metric)
            rows.append(
                MetricDelta(
                    group=g,
                    metric=metric,
                    baseline=va,
                    candidate=vb,
                    delta=None if va is None or vb is None else round(vb - va, 6),
                    status=_status(metric, va, vb, tol.get(metric, Tolerance())),
                )
            )
    return ReportDiff(
        baseline=baseline.name,
        candidate=candidate.name,
        k=(baseline.k, candidate.k),
        rows=rows,
    )


_RED, _GREEN, _YELLOW, _RESET = "\033[1;31m", "\033[32m", "\033[33m", "\033[0m"
SHORT = {
    "recall@1": "R@1",
    "recall@3": "R@3",
    "recall@5": "R@5",
    "recall": "R@k",
    "precision": "P",
    "mrr": "MRR",
    "ndcg": "nDCG",
    "hit_rate": "hit",
    "temporal_violation_rate": "tviol",
    "temporal_violation_queries": "tviolq",
    "empty_rate": "empty",
    "duplicate_rate": "dup",
    "latency_p50_ms": "p50ms",
    "latency_p95_ms": "p95ms",
}


def _use_colour(colour: bool | None) -> bool:
    if colour is not None:
        return colour
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _paint(text: str, status: str, on: bool) -> str:
    code = {"regression": _RED, "better": _GREEN, "worse": _YELLOW}.get(status)
    return f"{code}{text}{_RESET}" if on and code else text


def render_diff(
    d: ReportDiff, *, colour: bool | None = None, only_changed: bool = False
) -> str:
    """The overall group metric by metric, then one row of deltas per tag.

    A regression is marked `!` (and red on a terminal); better is green.
    """
    paint = _use_colour(colour)
    overall = [r for r in d.rows if r.group == "all"]
    rows = [["metric", "baseline", "candidate", "delta", "status"]]
    marks = []
    for r in overall:
        if only_changed and r.status in ("same", "n/a"):
            continue
        status = "REGRESSION" if r.status == "regression" else r.status
        delta = "-" if r.delta is None else f"{r.delta:+.4f}"
        rows.append([r.metric, _fmt(r.baseline), _fmt(r.candidate), delta, status])
        marks.append(r.status)
    table = _table(rows).splitlines()
    table = table[:2] + [_paint(line, m, paint) for line, m in zip(table[2:], marks)]
    parts = [f"{d.baseline} -> {d.candidate}"]
    if d.k[0] != d.k[1]:
        parts[0] += f"  (WARNING: k differs, {d.k[0]} vs {d.k[1]})"
    parts.append("\n".join(table))
    groups = [g for g in dict.fromkeys(r.group for r in d.rows) if g != "all"]
    if groups:
        metrics = list(dict.fromkeys(r.metric for r in d.rows))
        cells = {(r.group, r.metric): r for r in d.rows}
        grid = [["tag (delta)"] + [SHORT.get(m, m) for m in metrics]]
        for g in groups:
            line = [g]
            for m in metrics:
                r = cells.get((g, m))
                if r is None or r.delta is None:
                    line.append("-")
                elif r.status == "same":
                    line.append(".")
                else:
                    mark = "!" if r.status == "regression" else ""
                    line.append(f"{r.delta:+.3f}{mark}")
            grid.append(line)
        parts.append(_table(grid))
    n = len(d.regressions)
    if n:
        parts.append(
            f"{n} regression(s): "
            + "; ".join(f"{r.group}/{r.metric}" for r in d.regressions)
        )
    else:
        parts.append("no regressions")
    return "\n\n".join(parts)


class RegressionError(AssertionError):
    def __init__(self, d: ReportDiff) -> None:
        self.diff = d
        lines = [
            f"{r.group}/{r.metric}: {_fmt(r.baseline)} -> {_fmt(r.candidate)}"
            for r in d.regressions
        ]
        super().__init__(
            f"{len(lines)} retrieval regression(s) against {d.baseline}:\n  "
            + "\n  ".join(lines)
        )


def assert_no_regression(
    report: Report,
    baseline: Report,
    tolerances: Mapping[str, Tolerance | float | Mapping[str, float]] | None = None,
    *,
    tags: bool = True,
    latency: bool = True,
) -> ReportDiff:
    """Raise `RegressionError` if any metric got worse beyond its tolerance.

    `latency=False` leaves timings out (for CI machines with noisy clocks).
    """
    metrics = tuple(m for m in DIRECTION if latency or m not in LATENCY)
    d = diff(baseline, report, tolerances, tags=tags, metrics=metrics)
    if d.regressions:
        raise RegressionError(d)
    return d
