"""Dependency injection: every collaborator can be passed in; Defaults builds
the rest in one place."""

import logging
from datetime import date, datetime, timezone

import pytest

from recensio import Ledger, MemoryStore, tracing
from recensio.clock import ManualClock, Timer
from recensio.defaults import DEFAULTS, Defaults
from recensio.eval import GoldenQuery, evaluate
from recensio.logging import LogEvent, LogSink, detach
from recensio.segment import Lines, Paragraphs

T0 = datetime(2024, 5, 1, 9, 0, tzinfo=timezone.utc)


class CountingStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.writes = 0

    async def add_version(self, *args, **kwargs):
        self.writes += 1
        return await super().add_version(*args, **kwargs)


def test_stock_defaults():
    ledger = Ledger(MemoryStore())
    assert ledger.defaults is DEFAULTS
    assert isinstance(ledger.segmenter, Lines)
    assert ledger.clock is DEFAULTS.clock and ledger.telemetry is None


async def test_defaults_supply_what_is_not_passed():
    clock = ManualClock(T0)
    defaults = Defaults(store=CountingStore, clock=clock, segmenter=Paragraphs)
    ledger = defaults.ledger()
    assert isinstance(ledger.store, CountingStore)
    assert isinstance(ledger.segmenter, Paragraphs) and ledger.clock is clock
    _, v = await ledger.create_document("k", "K", "a", effective_from=date(2024, 1, 1))
    assert ledger.store.writes == 1 and v.published_at == T0
    # Arguments still win over defaults.
    other = Ledger(MemoryStore(), defaults=defaults, segmenter=Lines())
    assert isinstance(other.segmenter, Lines)
    # Factories run per component: no shared mutable default.
    assert defaults.ledger().store is not ledger.store


async def test_injected_pipeline_factory_is_used():
    from recensio.retrieval.pipeline import linear

    calls = []

    def pipeline():
        calls.append(1)
        return linear()

    ledger = Defaults(pipeline=pipeline).ledger()
    await ledger.create_document(
        "k", "K", "refund window", effective_from=date(2024, 1, 1)
    )
    assert await ledger.search("refund", k=1)
    assert calls == [1]


def test_defaults_carry_telemetry_and_log_sinks():
    class Sink(LogSink):
        def __init__(self):
            self.events: list[LogEvent] = []

        def emit(self, event):
            self.events.append(event)

    sink = Sink()
    telemetry = tracing.Telemetry()
    defaults = DEFAULTS.replace(telemetry=telemetry, log_sinks=[sink])
    assert defaults.ledger().telemetry is telemetry
    handlers = defaults.attach_log_sinks()
    try:
        logging.getLogger("recensio.test").warning("hello")
    finally:
        for h in handlers:
            detach(h)
        logging.getLogger("recensio").setLevel(logging.NOTSET)
    assert [e.message for e in sink.events] == ["hello"]


async def test_evaluate_takes_a_clock_and_timer():
    ledger = Ledger(MemoryStore(), clock=ManualClock(T0))
    await ledger.create_document(
        "refunds",
        "Refunds",
        "refund window is 30 days",
        effective_from=date(2024, 1, 1),
    )
    ticks = iter(range(0, 1000))

    def fake_timer() -> Timer:
        return Timer(lambda: float(next(ticks)))

    golden = [GoldenQuery(id="q", query="refund window", relevant=["refunds"])]
    report = await evaluate(golden, ledger, timer=fake_timer, warmup=0)
    assert report.created_at == T0  # the ledger's clock
    assert report.queries[0].latency_ms == 1000.0  # one fake tick
    later = datetime(2030, 1, 1, tzinfo=timezone.utc)
    report = await evaluate(golden, ledger, clock=ManualClock(later), warmup=0)
    assert report.created_at == later


def test_defaults_are_frozen():
    from dataclasses import FrozenInstanceError

    with pytest.raises(FrozenInstanceError):
        DEFAULTS.clock = ManualClock(T0)  # type: ignore[misc]
