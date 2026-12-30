"""recensio.clock: Clock and Timer, and that time is read only there."""

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from recensio import Ledger, MemoryStore
from recensio.clock import (
    SYSTEM_CLOCK,
    CallableClock,
    Clock,
    FixedClock,
    ManualClock,
    SystemClock,
    Timer,
    as_clock,
    utcnow,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "recensio"
T0 = datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc)


def test_system_clock_is_utc_and_aware():
    now = SystemClock().now()
    assert now.tzinfo is not None and now.utcoffset() == timedelta(0)
    assert utcnow().tzinfo is not None
    assert SYSTEM_CLOCK.today() == SYSTEM_CLOCK.now().date()


def test_fixed_and_manual_clocks():
    fixed = FixedClock(datetime(2024, 3, 1, 12, 0))  # naive is taken as UTC
    assert fixed.now() == T0 and fixed() == T0 and fixed.today() == date(2024, 3, 1)
    manual = ManualClock(T0)
    manual.advance(days=1, hours=13)
    assert manual.today() == date(2024, 3, 3)
    manual.set(T0)
    assert manual.now() == T0


def test_as_clock_wraps_callables():
    assert as_clock(None) is SYSTEM_CLOCK
    c = FixedClock(T0)
    assert as_clock(c) is c
    wrapped = as_clock(lambda: T0)
    assert isinstance(wrapped, CallableClock) and wrapped.today() == T0.date()
    with pytest.raises(TypeError):
        as_clock(42)  # type: ignore[arg-type]


def test_clock_is_an_abc():
    with pytest.raises(TypeError):
        Clock()  # type: ignore[abstract]


def test_timer_uses_the_monotonic_source():
    ticks = iter([1.0, 1.5, 2.0, 4.0])
    t = Timer(lambda: next(ticks)).start()  # 1.0
    assert t.lap() == 500.0  # 1.5
    assert t.lap() == 500.0  # 2.0
    assert t.stop() == 3000.0  # 4.0
    assert t.ms == 3000.0  # frozen once stopped


def test_timer_context_manager():
    with Timer() as t:
        pass
    assert t.ms >= 0
    with pytest.raises(RuntimeError):
        Timer().stop()


async def test_ledger_reads_time_from_its_clock():
    clock = ManualClock(T0)
    ledger = Ledger(MemoryStore(), clock=clock)
    doc, v = await ledger.create_document(
        "k", "K", "one line", effective_from=date(2024, 2, 1)
    )
    assert v.published_at == T0
    clock.advance(days=40)
    v2 = await ledger.ingest(doc.id, "two lines\nnow")
    assert v2.effective_from == date(2024, 2, 1)  # the parent's effective date
    assert v2.published_at == T0 + timedelta(days=40)


def test_ledger_accepts_a_plain_callable_clock():
    ledger = Ledger(MemoryStore(), clock=lambda: T0)
    assert isinstance(ledger.clock, Clock) and ledger.clock() == T0
    ledger.clock = lambda: T0 + timedelta(days=1)  # assignment wraps too
    assert ledger.clock.today() == date(2024, 3, 2)


# Only recensio/clock.py may read the system's time.
FORBIDDEN = re.compile(
    r"date\.today\(|datetime\.now\(|datetime\.utcnow\(|time\.time\(|"
    r"time\.perf_counter\(|time\.monotonic\(|^import time$|^from time import",
    re.M,
)


def test_no_library_module_reads_time_directly():
    offenders = []
    for path in SRC.rglob("*.py"):
        if path.name == "clock.py" and path.parent == SRC:
            continue
        for m in FORBIDDEN.finditer(path.read_text()):
            line = path.read_text()[: m.start()].count("\n") + 1
            offenders.append(f"{path.relative_to(SRC)}:{line}: {m.group(0)}")
    assert not offenders, "read time through recensio.clock:\n" + "\n".join(offenders)
