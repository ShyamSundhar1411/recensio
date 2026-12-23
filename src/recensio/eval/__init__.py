"""Retrieval evaluation: golden sets, a runner, metrics, reports, telemetry.

    from recensio.eval import evaluate, load_golden, temporal_probes, render

    golden = await temporal_probes(ledger) + load_golden("golden.jsonl")
    report = await evaluate(golden, LedgerRetriever(ledger, hybrid_graph()), k=10)
    print(render(report))
    report.save("candidate.json")
    assert_no_regression(report, load_report("baseline.json"))

Command line: `python -m recensio.eval run|diff|show` (see `--help`).
"""

from recensio.eval.golden import (
    GoldenQuery,
    Target,
    count_tags,
    golden_from_dicts,
    load_golden,
    save_golden,
)
from recensio.eval.metrics import (
    ChannelStats,
    HitView,
    Metrics,
    QueryResult,
    aggregate,
    percentile,
    score_query,
    violation,
)
from recensio.eval.probes import temporal_probes
from recensio.eval.report import (
    DEFAULT_TOLERANCES,
    MetricDelta,
    RegressionError,
    Report,
    ReportDiff,
    Tolerance,
    assert_no_regression,
    diff,
    load_report,
    render,
    render_diff,
)
from recensio.eval.runner import (
    LedgerRetriever,
    PipelineRetriever,
    Retrieved,
    as_search,
    describe,
    evaluate,
    evaluate_sync,
)
from recensio.eval.tracer import (
    CallbackTraceSink,
    JsonlTraceSink,
    MemoryTraceSink,
    RetrievalTracer,
    TracedHit,
    TracedRetriever,
    TraceEvent,
    TraceSink,
    normalise_query,
    read_traces,
)

__all__ = [name for name in dir() if not name.startswith("_")]
