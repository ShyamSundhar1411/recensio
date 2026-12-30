"""Online retrieval telemetry: record every retrieval to a pluggable sink.

    tracer = RetrievalTracer(JsonlTraceSink("retrievals.jsonl"))
    retriever = tracer.wrap(ledger_or_retriever)        # same search() signature
    hits = await retriever.search("refund window", k=5, as_of=d,
                                  trace_context={"run_id": run.id})

Each `TraceEvent` holds the normalised query, as_of, known_at, scope, k, the
plan (channels, fusion weights, depth: whatever the retriever exposes), the
hits with why and per-channel scores, the latency, and two flags:

- `empty`: nothing came back;
- `weak`: something came back, but the default predicate found no exact
  hit and no hit that two channels agree on (override with `weak=`).

Sinks: `MemoryTraceSink` (bounded, for tests and dashboards),
`JsonlTraceSink` (append-only file), `CallbackTraceSink` (a database table,
a queue; sync or async). A sink failure is logged, never raised into the
retrieval.
"""

import inspect
import json
import logging
import random
import unicodedata
import uuid
from collections import deque
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from pydantic import BaseModel, Field

from recensio.clock import Timer, utcnow
from recensio.logging import log_extra
from recensio.retrieval.channels import to_hit
from recensio.retrieval.hit import Hit

logger = logging.getLogger(__name__)


class TracedHit(BaseModel):
    rank: int
    id: str
    document: str = ""
    segment: str = ""
    version: int | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    score: float = 0.0
    why: list[str] = Field(default_factory=list)
    channel_scores: dict[str, float] = Field(default_factory=dict)


class TraceEvent(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    at: datetime = Field(default_factory=utcnow)
    query: str
    normalised: str
    as_of: date | dict[str, date] | None = None
    known_at: datetime | None = None
    scope: str | None = None
    k: int
    plan: dict[str, Any] = Field(default_factory=dict)
    hits: list[TracedHit] = Field(default_factory=list)
    latency_ms: float
    stages_ms: dict[str, float] = Field(default_factory=dict)
    empty: bool
    weak: bool
    error: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class TraceSink(Protocol):
    def write(self, event: TraceEvent) -> Any:
        ...


class MemoryTraceSink:
    def __init__(self, max_events: int = 10_000) -> None:
        self.events: deque[TraceEvent] = deque(maxlen=max_events)

    def write(self, event: TraceEvent) -> None:
        self.events.append(event)


class JsonlTraceSink:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, event: TraceEvent) -> None:
        with open(self.path, "a") as fh:
            fh.write(event.model_dump_json() + "\n")


class CallbackTraceSink:
    def __init__(self, fn: Callable[[TraceEvent], Any]) -> None:
        self.fn = fn

    def write(self, event: TraceEvent) -> Any:
        return self.fn(event)


def normalise_query(text: str) -> str:
    """NFC, case-folded, whitespace collapsed: groups repeats of a query."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def default_weak(hits: Sequence[Hit]) -> bool:
    if not hits:
        return False
    return not any("exact" in h.why or len(h.why) > 1 for h in hits)


def describe_plan(retriever: Any) -> dict[str, Any]:
    pipe = getattr(retriever, "pipeline", None) or retriever
    channels = getattr(pipe, "channels", None)
    if channels is None:
        return {"retriever": type(retriever).__name__}
    fuse = getattr(pipe, "fuse", None)
    return {
        "retriever": type(retriever).__name__,
        "channels": [getattr(c, "name", type(c).__name__) for c in channels],
        "weights": dict(getattr(fuse, "weights", {}) or {}),
        "oversample": getattr(pipe, "oversample", None),
    }


class RetrievalTracer:
    def __init__(
        self,
        sink: TraceSink | None = None,
        *,
        normalise: Callable[[str], str] = normalise_query,
        weak: Callable[[Sequence[Hit]], bool] = default_weak,
        sample_rate: float = 1.0,
        max_hits: int = 20,
        rng: random.Random | None = None,
    ) -> None:
        self.sink = sink or MemoryTraceSink()
        self.normalise = normalise
        self.weak = weak
        self.sample_rate = sample_rate
        self.max_hits = max_hits
        self._rng = rng or random.Random()

    def event(
        self,
        query: str,
        hits: Sequence[Any],
        latency_ms: float,
        *,
        k: int,
        as_of: Any = None,
        known_at: datetime | None = None,
        scope: str | None = None,
        plan: Mapping[str, Any] | None = None,
        stages_ms: Mapping[str, float] | None = None,
        error: str | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> TraceEvent:
        norm = [to_hit(h, i) for i, h in enumerate(hits)]
        return TraceEvent(
            query=query,
            normalised=self.normalise(query),
            as_of=as_of,
            known_at=known_at,
            scope=scope,
            k=k,
            plan=dict(plan or {}),
            hits=[
                TracedHit(
                    rank=i,
                    id=h.id,
                    document=h.document_key or h.document_id,
                    segment=h.segment_id,
                    version=h.version_number,
                    valid_from=h.valid_from,
                    valid_to=h.valid_to,
                    score=round(h.score, 6),
                    why=list(h.why),
                    channel_scores={
                        c: round(s, 6) for c, s in h.channel_scores.items()
                    },
                )
                for i, h in enumerate(norm[: self.max_hits], 1)
            ],
            latency_ms=round(latency_ms, 3),
            stages_ms=dict(stages_ms or {}),
            empty=not norm and error is None,
            weak=self.weak(norm),
            error=error,
            context=dict(context or {}),
        )

    async def record(self, event: TraceEvent) -> None:
        if self.sample_rate < 1.0 and self._rng.random() >= self.sample_rate:
            return
        try:
            out = self.sink.write(event)
            if inspect.isawaitable(out):
                await out
        except Exception:  # noqa: BLE001 - telemetry never breaks retrieval
            logger.exception(
                "retrieval trace sink failed",
                extra=log_extra(sink=type(self.sink).__name__),
            )

    def wrap(
        self, retriever: Any, plan: Mapping[str, Any] | None = None
    ) -> "TracedRetriever":
        return TracedRetriever(retriever, self, plan)


class TracedRetriever:
    """Any `search(query, k, **kw)` retriever, with every call traced."""

    def __init__(
        self,
        inner: Any,
        tracer: RetrievalTracer,
        plan: Mapping[str, Any] | None = None,
    ) -> None:
        self.inner = inner
        self.tracer = tracer
        self.plan = dict(plan) if plan is not None else describe_plan(inner)
        self.pipeline = getattr(inner, "pipeline", None)

    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        trace_context: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        timer = Timer.started()
        error = None
        raw: Any = []
        try:
            out = self.inner.search(query, k, **kwargs)
            if inspect.isawaitable(out):
                out = await out
            raw = out
            return raw
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            ms = timer.stop()
            hits = getattr(raw, "hits", raw) or []
            stages = getattr(raw, "stages", None)
            event = self.tracer.event(
                query,
                hits,
                ms,
                k=k,
                as_of=kwargs.get("as_of"),
                known_at=kwargs.get("known_at"),
                scope=kwargs.get("scope"),
                plan=self.plan,
                stages_ms=stages,
                error=error,
                context=trace_context,
            )
            await self.tracer.record(event)


def read_traces(path: str | Path) -> list[TraceEvent]:
    with open(path) as fh:
        return [
            TraceEvent.model_validate(json.loads(line)) for line in fh if line.strip()
        ]
