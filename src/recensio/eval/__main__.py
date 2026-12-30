"""`python -m recensio.eval`: run a golden set, show a report, diff two reports.

    python -m recensio.eval run --golden golden.jsonl --pipeline pkg.mod:factory \
        --out report.json [--k 10] [--name candidate] [--tag lookup]
    python -m recensio.eval show report.json
    python -m recensio.eval diff baseline.json candidate.json [--tol recall=0.01] \
        [--fail-on-regression] [--no-latency]

`--pipeline` names a factory, `module:callable`, sync or async, taking no
arguments. It returns anything `evaluate` accepts: a retriever with
`search(query, k, ...)` or a callable `fn(golden_query, k)`.
"""

import argparse
import asyncio
import importlib
import inspect
import sys
from typing import Any

from recensio.cli import add_log_args, setup_logging
from recensio.eval.golden import load_golden
from recensio.eval.report import (
    DIRECTION,
    LATENCY,
    RegressionError,
    assert_no_regression,
    diff,
    load_report,
    render,
    render_diff,
)
from recensio.eval.runner import evaluate


def load_factory(spec: str):
    module, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit(f"--pipeline must be module:callable, got {spec!r}")
    # The operator names this module on the command line (like uvicorn's module:app).
    # nosemgrep: python.lang.security.audit.non-literal-import.non-literal-import
    obj: Any = importlib.import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


async def _build(spec: str) -> Any:
    made = load_factory(spec)()
    return await made if inspect.isawaitable(made) else made


def _tolerances(items: list[str]) -> dict[str, float]:
    out = {}
    for item in items:
        metric, _, value = item.partition("=")
        out[metric.strip()] = float(value)
    return out


async def _run(args: argparse.Namespace) -> int:
    golden = load_golden(args.golden)
    if args.tag:
        golden = [q for q in golden if set(args.tag) & set(q.tags)]
    target = await _build(args.pipeline)
    report = await evaluate(
        golden,
        target,
        k=args.k,
        name=args.name or args.pipeline,
        metadata={"golden": args.golden, "factory": args.pipeline},
        optimizer=args.optimizer,
    )
    if args.out:
        report.save(args.out, queries=not args.summary_only)
    sys.stdout.write(render(report, tags=not args.no_tags) + "\n")
    return 0


async def _tune(args: argparse.Namespace) -> int:
    from recensio.plan.tune import tune

    golden = load_golden(args.golden)
    target = await _build(args.pipeline)
    ledger = getattr(target, "ledger", target)
    if not hasattr(ledger, "plan_context"):
        sys.stderr.write("tune needs a factory returning a Ledger or LedgerRetriever\n")
        return 2
    profile = await tune(
        golden,
        ledger,
        k=args.k,
        pipeline=getattr(target, "pipeline", None),
        dev=args.dev,
        by=args.by,
        seed=args.seed,
        progress=lambda line: sys.stderr.write(line + "\n"),
    )
    profile.save(args.out)
    lines = [f"profile {profile.hash} -> {args.out}"]
    for part, rows in profile.metrics.items():
        for which, m in rows.items():
            lines.append(
                f"{part:<4} {which:<7} nDCG@{args.k} {m['ndcg']:.3f}  MRR {m['mrr']:.3f}"
            )
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m recensio.eval")
    add_log_args(parser)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run a golden set against a retriever")
    run.add_argument("--golden", required=True)
    run.add_argument("--pipeline", required=True, help="module:factory")
    run.add_argument("--out")
    run.add_argument("--k", type=int, default=10)
    run.add_argument("--name")
    run.add_argument("--tag", action="append", help="only queries with this tag")
    run.add_argument(
        "--optimizer",
        help="plan each search: rule, cost, fast, balanced, audit-exact, "
        "legacy, or a tuned profile (.json)",
    )
    run.add_argument("--no-tags", action="store_true", help="overall row only")
    run.add_argument(
        "--summary-only", action="store_true", help="omit per-query detail"
    )
    t = sub.add_parser("tune", help="tune fusion settings on a dev split")
    t.add_argument("--golden", required=True)
    t.add_argument("--pipeline", required=True, help="module:factory (a ledger)")
    t.add_argument("--out", required=True, help="profile .json to write")
    t.add_argument("--k", type=int, default=5)
    t.add_argument("--dev", type=float, default=0.7, help="dev fraction")
    t.add_argument("--by", choices=("document", "query"), default="document")
    t.add_argument("--seed", type=int, default=0)
    show = sub.add_parser("show", help="print a saved report")
    show.add_argument("report")
    show.add_argument("--no-tags", action="store_true")
    d = sub.add_parser("diff", help="compare a baseline report with a candidate")
    d.add_argument("baseline")
    d.add_argument("candidate")
    d.add_argument("--tol", action="append", default=[], help="metric=value")
    d.add_argument("--fail-on-regression", action="store_true")
    d.add_argument("--no-latency", action="store_true")
    d.add_argument("--only-changed", action="store_true")
    d.add_argument("--no-tags", action="store_true")
    args = parser.parse_args(argv)
    setup_logging(args.log_level)
    if args.cmd == "run":
        return asyncio.run(_run(args))
    if args.cmd == "tune":
        return asyncio.run(_tune(args))
    if args.cmd == "show":
        sys.stdout.write(render(load_report(args.report), tags=not args.no_tags) + "\n")
        return 0
    base, cand = load_report(args.baseline), load_report(args.candidate)
    tol = _tolerances(args.tol)
    keep = tuple(m for m in DIRECTION if not (args.no_latency and m in LATENCY))
    result = diff(base, cand, tol, tags=not args.no_tags, metrics=keep)
    sys.stdout.write(render_diff(result, only_changed=args.only_changed) + "\n")
    if args.fail_on_regression:
        try:
            assert_no_regression(
                cand, base, tol, tags=not args.no_tags, latency=not args.no_latency
            )
        except RegressionError:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
