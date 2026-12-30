"""Time, from one place: `Clock` for wall time and `Timer` for durations.

    from recensio.clock import SystemClock, ManualClock, Timer

    clock = SystemClock()                 # timezone-aware UTC
    clock.now(), clock.today()

    clock = ManualClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
    clock.advance(days=1)                 # tests move time by hand

    with Timer() as t:
        ...
    t.ms                                  # monotonic milliseconds

Every date and time Recensio reads comes through here: the ledger's
transaction times and default effective dates, Studio's "today", the query
parser's default today, report timestamps, and every duration in spans, logs,
traces and evaluation reports. Changing how Recensio reads time means
changing this module only.

A `Clock` is also callable (`clock()` is `clock.now()`), so it can be passed
wherever a `Callable[[], datetime]` clock was accepted before, and
`as_clock` turns such a callable into a `Clock`.
"""

import time
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

__all__ = [
    "CallableClock",
    "Clock",
    "FixedClock",
    "ManualClock",
    "SYSTEM_CLOCK",
    "SystemClock",
    "Timer",
    "as_clock",
    "utcnow",
]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


class Clock(ABC):
    """Wall-clock time. Subclass and implement `now()`."""

    @abstractmethod
    def now(self) -> datetime:
        """The current time, timezone-aware."""

    def today(self) -> date:
        """The current date, in the clock's timezone (UTC for `SystemClock`)."""
        return self.now().date()

    def __call__(self) -> datetime:
        return self.now()


class SystemClock(Clock):
    """The system's time in UTC: the default everywhere in Recensio."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def __repr__(self) -> str:
        return "SystemClock()"


class FixedClock(Clock):
    """Always the same instant (a naive datetime is taken as UTC)."""

    def __init__(self, at: datetime) -> None:
        self._at = _aware(at)

    def now(self) -> datetime:
        return self._at

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self._at.isoformat()})"


class ManualClock(FixedClock):
    """A clock tests move by hand: `set(at)` or `advance(**timedelta_kwargs)`."""

    def set(self, at: datetime) -> None:
        self._at = _aware(at)

    def advance(self, delta: timedelta | None = None, **kwargs: Any) -> datetime:
        self._at += (delta or timedelta()) + timedelta(**kwargs)
        return self._at


class CallableClock(Clock):
    """A `Callable[[], datetime]` as a `Clock` (naive results are taken as UTC)."""

    def __init__(self, fn: Callable[[], datetime]) -> None:
        self.fn = fn

    def now(self) -> datetime:
        return _aware(self.fn())

    def __repr__(self) -> str:
        return f"CallableClock({self.fn!r})"


SYSTEM_CLOCK: Clock = SystemClock()


def as_clock(clock: "Clock | Callable[[], datetime] | None") -> Clock:
    """A `Clock` from a `Clock`, a callable returning a datetime, or None (system)."""
    if clock is None:
        return SYSTEM_CLOCK
    if isinstance(clock, Clock):
        return clock
    if callable(clock):
        return CallableClock(clock)
    raise TypeError(
        f"clock must be a Clock or a callable returning a datetime: {clock!r}"
    )


def utcnow() -> datetime:
    """The system clock's time (UTC, timezone-aware)."""
    return SYSTEM_CLOCK.now()


class Timer:
    """A monotonic stopwatch for durations, in milliseconds.

        with Timer() as t:
            ...
        t.ms          # elapsed, frozen when the block exits

        t = Timer.started()
        ...
        t.lap()       # ms since the start or the previous lap
        t.ms          # elapsed so far while running

    `source` is the monotonic counter in seconds (default
    `time.perf_counter`); tests may pass their own.
    """

    __slots__ = ("_source", "_start", "_end", "_lap")

    def __init__(self, source: Callable[[], float] = time.perf_counter) -> None:
        self._source = source
        self._start: float | None = None
        self._end: float | None = None
        self._lap: float | None = None

    @classmethod
    def started(cls, source: Callable[[], float] = time.perf_counter) -> "Timer":
        return cls(source).start()

    def start(self) -> "Timer":
        self._start, self._end = self._source(), None
        self._lap = self._start
        return self

    def lap(self) -> float:
        """Milliseconds since the previous `lap()` (or the start); keeps running."""
        if self._lap is None:
            raise RuntimeError("Timer was not started")
        now = self._source()
        ms, self._lap = (now - self._lap) * 1000, now
        return ms

    def stop(self) -> float:
        """Stop and return the elapsed milliseconds."""
        if self._start is None:
            raise RuntimeError("Timer was not started")
        self._end = self._source()
        return self.ms

    @property
    def seconds(self) -> float:
        if self._start is None:
            return 0.0
        end = self._end if self._end is not None else self._source()
        return end - self._start

    @property
    def ms(self) -> float:
        return self.seconds * 1000

    def __enter__(self) -> "Timer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def __repr__(self) -> str:
        return f"Timer(ms={self.ms:.3f})"
