"""Run a golden set against any retriever and build a report.

What can be evaluated:

- anything with `async search(query, k, *, as_of=..., scope=..., known_at=...)`
  (`HybridRetriever`, `Ledger.wrap(...)`, a `PipelineRetriever`, a
  `LedgerRetriever`); keyword arguments it does not accept are not passed,
  so a plain `search(query, k)` RAG works too;
- an async or sync callable `fn(golden_query, k)`;
- a `Pipeline` together with `corpus=` or `ledger=`.

A retriever may return a list of hits (or anything `to_hit` understands:
dicts, LangChain documents, tuples) or a `Retrieved(hits, stages)` to report
per-stage timings. Queries run one at a time, so latencies are not skewed by
contention.
"""

import asyncio
import contextlib
import inspect
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence

from recensio import tracing
from recensio.clock import SYSTEM_CLOCK, Clock, Timer
from recensio.eval.golden import GoldenQuery
from recensio.eval.metrics import aggregate, by_tag, score_query
from recensio.eval.report import Report
from recensio.retrieval.channels import to_hit
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import Pipeline


@dataclass
class Retrieved:
    hits: list[Any]
    stages: dict[str, float] = field(default_factory=dict)
    plan: str | None = None  # the plan's fingerprint, when the search was planned


SearchFn = Callable[[GoldenQuery, int], Awaitable[Any]]


class PipelineRetriever:
    """A `Pipeline` over a fixed corpus."""

    def __init__(self, pipeline: Pipeline, corpus: Corpus) -> None:
        self.pipeline = pipeline
        self.corpus = corpus

    async def search(self, query: str, k: int = 8, **kw: Any) -> list[Hit]:
        return await self.pipeline.search(query, k, corpus=self.corpus, **kw)


class LedgerRetriever:
    """A `Pipeline` over a ledger, timing the corpus build and the search apart.

    Equivalent to `ledger.search(..., pipeline=pipeline, track=False)`. With
    `cache_corpus`, the corpus is reused while the ledger is unchanged (keyed
    by scope, known_at and the ledger's change counter).
    """

    def __init__(
        self,
        ledger: Any,
        pipeline: Pipeline,
        cache_corpus: bool = False,
        optimizer: Any = None,
    ):
        self.ledger = ledger
        self.pipeline = pipeline
        self.cache_corpus = cache_corpus
        self.optimizer = optimizer
        self._corpora: dict[tuple, Corpus] = {}

    async def _corpus(self, scope: str | None, known_at: datetime | None) -> Corpus:
        epoch = getattr(self.ledger, "_generation", None)
        key = (scope, known_at, epoch)
        if self.cache_corpus and epoch is not None and key in self._corpora:
            return self._corpora[key]
        corpus = await self.ledger.corpus(scope, known_at)
        if self.cache_corpus and epoch is not None:
            self._corpora = {key: corpus}
        return corpus

    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        as_of: Any = None,
        scope: str | None = None,
        known_at: datetime | None = None,
    ) -> Retrieved:
        timer = Timer.started()
        if self.optimizer is not None:
            return await self._planned(query, k, as_of, scope, known_at, timer)
        corpus = await self._corpus(scope, known_at)
        corpus_ms = timer.lap()
        hits = await self.pipeline.search(
            query, k, corpus=corpus, as_of=as_of, scope=scope, known_at=known_at
        )
        return Retrieved(hits, {"corpus": corpus_ms, "pipeline": timer.lap()})

    async def _planned(self, query, k, as_of, scope, known_at, timer) -> Retrieved:
        from recensio.plan import execute, make_plan, resolve

        opt = resolve(self.optimizer)
        ctx = await self.ledger.plan_context(self.pipeline, as_of, scope, known_at)
        corpus_ms = timer.lap()
        plan = await make_plan(opt, query, k, ctx)
        plan_ms = timer.lap()
        hits = await execute(plan, ctx, observe=getattr(opt, "observe", None))
        return Retrieved(
            hits,
            {
                "corpus": corpus_ms,
                "plan": plan_ms,
                "pipeline": timer.lap(),
            },
            plan.fingerprint,
        )


def _accepts(fn: Callable, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    return name in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def with_optimizer(target: Any, optimizer: Any, ledger: Any = None) -> Any:
    """`target` searched under `optimizer` (a ledger, a ledger retriever, or a
    pipeline with `ledger=`); anything else gets `optimizer=` passed if its
    search takes it."""
    if optimizer is None:
        return target
    if isinstance(target, LedgerRetriever):
        return LedgerRetriever(
            target.ledger, target.pipeline, target.cache_corpus, optimizer
        )
    if isinstance(target, Pipeline) and ledger is not None:
        return LedgerRetriever(ledger, target, True, optimizer)
    if hasattr(target, "plan_context") and hasattr(target, "_default_pipeline"):
        return LedgerRetriever(target, target._default_pipeline(), True, optimizer)
    search = getattr(target, "search", None)
    if search is not None and _accepts(search, "optimizer"):

        class _Planned:
            def __init__(self, inner: Any) -> None:
                self.inner = inner
                self.pipeline = getattr(inner, "pipeline", None)

            async def search(self, query: str, k: int = 8, **kw: Any) -> Any:
                return await _maybe_await(
                    self.inner.search(query, k, optimizer=optimizer, **kw)
                )

        return _Planned(target)
    raise TypeError(f"cannot plan {type(target).__name__}: give a ledger or pipeline")


def as_search(
    target: Any, *, corpus: Corpus | None = None, ledger: Any = None
) -> SearchFn:
    """Normalise what can be evaluated into `async fn(golden_query, k)`."""
    if isinstance(target, Pipeline):
        if ledger is not None:
            target = LedgerRetriever(ledger, target)
        elif corpus is not None:
            target = PipelineRetriever(target, corpus)
        else:
            raise ValueError("a Pipeline needs corpus= or ledger=")
    search = getattr(target, "search", None)
    if search is not None and callable(search):
        passes = {n: _accepts(search, n) for n in ("as_of", "scope", "known_at")}

        async def run(q: GoldenQuery, k: int) -> Any:
            kw = {
                n: getattr(q, n)
                for n, ok in passes.items()
                if ok and getattr(q, n) is not None
            }
            return await _maybe_await(search(q.query, k, **kw))

        return run
    if callable(target):

        async def call(q: GoldenQuery, k: int) -> Any:
            return await _maybe_await(target(q, k))

        return call
    raise TypeError(
        f"cannot evaluate {type(target).__name__}: no search() and not callable"
    )


def _hits(raw: Any) -> tuple[list[Hit], dict[str, float], str | None]:
    stages: dict[str, float] = {}
    plan = None
    if isinstance(raw, Retrieved):
        raw, stages, plan = raw.hits, raw.stages, raw.plan
    return [to_hit(item, rank) for rank, item in enumerate(raw or [])], stages, plan


def describe(target: Any, optimizer: Any = None) -> dict[str, Any]:
    """What was evaluated: a pipeline's channels, fusion and depth, if visible,
    and the optimizer it was planned with."""
    out = _describe(target)
    if optimizer is not None:
        out["optimizer"] = getattr(optimizer, "name", str(optimizer))
        profile = getattr(optimizer, "profile", None)
        if profile is not None and hasattr(profile, "hash"):
            out["profile"] = profile.hash
    return out


def _describe(target: Any) -> dict[str, Any]:
    pipe = target if isinstance(target, Pipeline) else getattr(target, "pipeline", None)
    if not isinstance(pipe, Pipeline):
        return {"retriever": type(target).__name__}
    return {
        "retriever": type(target).__name__,
        "channels": [c.name for c in pipe.channels],
        "rrf_k": pipe.fuse.k,
        "weights": dict(pipe.fuse.weights),
        "oversample": pipe.oversample,
        "max_rounds": pipe.max_rounds,
        "rerank": pipe.rerank is not None,
        "dedupe": pipe.dedupe.near if pipe.dedupe is not None else None,
    }


async def evaluate(
    golden: Iterable[GoldenQuery],
    target: Any,
    *,
    k: int = 10,
    name: str = "",
    corpus: Corpus | None = None,
    ledger: Any = None,
    keep_hits: int = 10,
    basis_field: str = "basis",
    metadata: Mapping[str, Any] | None = None,
    warmup: int = 1,
    near_duplicate: float = 0.9,
    optimizer: Any = None,
    clock: Clock | None = None,
    timer: Callable[[], Timer] = Timer,
) -> Report:
    """Run every query; score it; aggregate overall and per tag.

    `clock` stamps the report (default: the ledger's clock, else the system
    clock) and `timer` makes the stopwatches for latencies (tests pass fakes).

    With `optimizer` (a name or an optimizer), the ledger, ledger retriever
    or pipeline-with-ledger is searched under it; the report's config names
    it and each query records its plan fingerprint.

    `warmup` queries are run once first and not timed, so lazily built
    indexes do not land on the first measured query.
    """
    with tracing.span("recensio.eval.run", "span", {"name": name or None, "k": k}) as s:
        report = await _evaluate(
            golden,
            target,
            k=k,
            name=name,
            corpus=corpus,
            ledger=ledger,
            keep_hits=keep_hits,
            basis_field=basis_field,
            metadata=metadata,
            warmup=warmup,
            near_duplicate=near_duplicate,
            optimizer=optimizer,
            clock=clock,
            timer=timer,
        )
        if s is not None:
            m = report.overall
            tracing.set_attrs(
                s,
                {
                    "name": report.name,
                    "queries": m.n,
                    "recall": m.recall,
                    "mrr": m.mrr,
                    "ndcg": m.ndcg,
                    "hit_rate": m.hit_rate,
                },
            )
            tracing.set_io(s, "output", m)
    return report


def _clock_for(clock: Clock | None, ledger: Any, target: Any) -> Clock:
    """The given clock, else the ledger's (passed, or the target's), else the
    system clock."""
    if clock is not None:
        return clock
    for owner in (ledger, target, getattr(target, "ledger", None)):
        found = getattr(owner, "clock", None)
        if isinstance(found, Clock):
            return found
    return SYSTEM_CLOCK


async def _evaluate(
    golden: Iterable[GoldenQuery],
    target: Any,
    *,
    k: int,
    name: str,
    corpus: Corpus | None,
    ledger: Any,
    keep_hits: int,
    basis_field: str,
    metadata: Mapping[str, Any] | None,
    warmup: int,
    near_duplicate: float,
    optimizer: Any = None,
    clock: Clock | None = None,
    timer: Callable[[], Timer] = Timer,
) -> Report:
    queries: Sequence[GoldenQuery] = list(golden)
    if optimizer is not None:
        from recensio.plan import resolve

        optimizer = resolve(optimizer)
        check = getattr(optimizer, "check", None)
        if check is not None:
            check(queries)  # a tuned profile refuses its own dev split
        target = with_optimizer(target, optimizer, ledger)
    search = as_search(target, corpus=corpus, ledger=ledger)
    for q in queries[:warmup]:
        # A failure here is reported by the measured run.
        with contextlib.suppress(Exception):
            await search(q, q.k or k)
    results = []
    stopwatch = timer
    wall = stopwatch().start()
    for q in queries:
        kq = q.k or k
        with tracing.span("recensio.eval.query", "span", {"query_id": q.id}) as s:
            watch = stopwatch().start()
            error = None
            plan = None
            try:
                hits, stages, plan = _hits(await search(q, kq))
            except Exception as exc:  # noqa: BLE001 - one bad query is reported
                hits, stages, error = [], {}, f"{type(exc).__name__}: {exc}"
            ms = watch.stop()
            result = score_query(
                q,
                hits,
                kq,
                ms,
                stages_ms=stages,
                keep_hits=keep_hits,
                basis_field=basis_field,
                near_duplicate=near_duplicate,
            )
            result.error = error
            result.plan = plan
            tracing.set_attrs(
                s,
                {
                    "recall": result.recall,
                    "rr": result.rr,
                    "ndcg": result.ndcg,
                    "hits": result.n_hits,
                    "error": error,
                },
            )
        results.append(result)
    return Report(
        name=name or type(target).__name__,
        created_at=_clock_for(clock, ledger, target).now(),
        k=k,
        config={**describe(target, optimizer), **dict(metadata or {})},
        wall_s=round(wall.seconds, 3),
        overall=aggregate(results),
        by_tag=by_tag(results),
        queries=results,
    )


def evaluate_sync(*args: Any, **kwargs: Any) -> Report:
    return asyncio.run(evaluate(*args, **kwargs))
