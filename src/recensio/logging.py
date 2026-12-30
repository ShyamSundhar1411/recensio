"""Logging: the `recensio` logger, structured fields, and pluggable sinks.

Library code logs through the standard library, each module with
`logging.getLogger(__name__)` under the `recensio` namespace. The package
logger has only a `NullHandler`: nothing is printed and nothing is sent
until the application configures logging or attaches a sink.

    import logging
    logging.getLogger("recensio").setLevel(logging.DEBUG)   # your handlers

    from recensio.logging import attach, StdlibSink, SentrySink
    handler = attach(StdlibSink())                # lines on stderr
    handler = attach(SentrySink(), level="INFO")  # needs the `sentry` extra
    detach(handler)

Every record Recensio writes carries its fields twice: flattened onto the
record (so `%(document_id)s` works in a format string) and as one mapping
under `record.recensio`. Fields are ids, counts, durations and names, never
document text, queries or secrets. When an OpenTelemetry span is active the
fields also hold `trace_id` and `span_id` (hex), so a log line can be found
from its trace and the other way round.

A sink is any subclass of `LogSink`: implement `emit(event)`. `attach`
wraps it in a `SinkHandler` (a `logging.Handler`) on the `recensio` logger.
"""

import logging
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping, TextIO

__all__ = [
    "LOGGER_NAME",
    "LogEvent",
    "LogSink",
    "SentrySink",
    "SinkHandler",
    "StdlibSink",
    "attach",
    "detach",
    "log_extra",
    "trace_ids",
]

LOGGER_NAME = "recensio"
INSTALL_SENTRY = 'pip install "recensio[sentry]"'

# LogRecord attributes an `extra` key may not overwrite.
_RESERVED = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()
    | {"message", "asctime", "recensio"}
)


def trace_ids() -> dict[str, str]:
    """`trace_id` and `span_id` of the current OpenTelemetry span, if any.

    Free when OpenTelemetry is not loaded: it is never imported from here.
    """
    trace = sys.modules.get("opentelemetry.trace")
    if trace is None:
        return {}
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return {}
    return {"trace_id": f"{ctx.trace_id:032x}", "span_id": f"{ctx.span_id:016x}"}


def log_extra(**fields: Any) -> dict[str, Any]:
    """The `extra=` for a Recensio log record: the fields (None dropped), the
    current trace and span ids, flattened and also under `recensio`.

    A field whose name a LogRecord already uses (`name`, `msg`, ...) is
    flattened as `recensio_<name>`.
    """
    data = {k: v for k, v in fields.items() if v is not None}
    data.update(trace_ids())
    flat = {(f"recensio_{k}" if k in _RESERVED else k): v for k, v in data.items()}
    flat["recensio"] = data
    return flat


@dataclass(frozen=True)
class LogEvent:
    """One log record, as a sink sees it."""

    level: int
    level_name: str
    logger: str
    message: str
    created: float
    fields: Mapping[str, Any] = field(default_factory=dict)
    trace_id: str | None = None
    span_id: str | None = None
    exc_info: Any = None

    @property
    def is_error(self) -> bool:
        return self.level >= logging.ERROR

    @classmethod
    def from_record(cls, record: logging.LogRecord) -> "LogEvent":
        fields = dict(getattr(record, "recensio", None) or {})
        return cls(
            level=record.levelno,
            level_name=record.levelname,
            logger=record.name,
            message=record.getMessage(),
            created=record.created,
            fields=fields,
            trace_id=fields.get("trace_id"),
            span_id=fields.get("span_id"),
            exc_info=record.exc_info,
        )


class LogSink(ABC):
    """Where Recensio's log events go. Subclass and implement `emit`."""

    @abstractmethod
    def emit(self, event: LogEvent) -> None:
        """Handle one event. Exceptions are reported by `logging`, not raised."""

    def close(self) -> None:  # noqa: B027 - optional hook, a no-op by default
        """Release anything the sink holds; called by `detach`."""


class SinkHandler(logging.Handler):
    """A `logging.Handler` that forwards each record to a `LogSink`."""

    def __init__(self, sink: LogSink, level: int | str = logging.NOTSET) -> None:
        super().__init__(level)
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink.emit(LogEvent.from_record(record))
        except Exception:  # noqa: BLE001 - logging never breaks the caller
            self.handleError(record)

    def close(self) -> None:
        try:
            self.sink.close()
        finally:
            super().close()


class StdlibSink(LogSink):
    """One line per event on a stream (default stderr):
    `LEVEL logger: message key=value ...`. Used by the command-line tools,
    which keep stdout for their output (the MCP protocol, reports)."""

    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream

    def format(self, event: LogEvent) -> str:
        pairs = " ".join(f"{k}={v}" for k, v in event.fields.items())
        line = f"{event.level_name} {event.logger}: {event.message}"
        line = f"{line} {pairs}" if pairs else line
        if event.exc_info and event.exc_info[0] is not None:
            line += "\n" + logging.Formatter().formatException(event.exc_info)
        return line

    def emit(self, event: LogEvent) -> None:
        stream = self.stream or sys.stderr
        stream.write(self.format(event) + "\n")
        stream.flush()


_SENTRY_LEVELS = {
    logging.DEBUG: "debug",
    logging.INFO: "info",
    logging.WARNING: "warning",
    logging.ERROR: "error",
    logging.CRITICAL: "fatal",
}


class SentrySink(LogSink):
    """Events to Sentry (extra `sentry`): debug, info and warning records
    become breadcrumbs; error and above become events (with the exception,
    when there is one). The fields go along as data and a `recensio`
    context; Recensio never logs document text, so none is sent.

    `event_level`: the lowest level sent as an event (default ERROR).
    `sdk`: the `sentry_sdk` module (for tests); imported when omitted.
    """

    def __init__(self, event_level: int = logging.ERROR, sdk: Any = None) -> None:
        if sdk is None:
            try:
                import sentry_sdk as sdk
            except ImportError as exc:
                raise ImportError(
                    f"SentrySink needs the sentry extra: {INSTALL_SENTRY}"
                ) from exc
        self.sdk = sdk
        self.event_level = event_level

    @staticmethod
    def level(levelno: int) -> str:
        for threshold in sorted(_SENTRY_LEVELS, reverse=True):
            if levelno >= threshold:
                return _SENTRY_LEVELS[threshold]
        return "debug"

    def emit(self, event: LogEvent) -> None:
        level = self.level(event.level)
        data = dict(event.fields)
        if event.level < self.event_level:
            self.sdk.add_breadcrumb(
                category=event.logger, message=event.message, level=level, data=data
            )
            return
        with self.sdk.new_scope() as scope:
            scope.set_context("recensio", data)
            scope.set_tag("logger", event.logger)
            if event.trace_id:
                scope.set_tag("otel.trace_id", event.trace_id)
            if event.exc_info and event.exc_info[1] is not None:
                self.sdk.capture_exception(event.exc_info[1])
            else:
                self.sdk.capture_message(event.message, level=level)


def attach(
    sink: LogSink, level: int | str = logging.DEBUG, logger: str = LOGGER_NAME
) -> SinkHandler:
    """Forward Recensio's log records at `level` and above to `sink`.

    Lowers the `recensio` logger's level to `level` if it is set higher (or
    unset), so the records are produced. Returns the handler for `detach`.
    """
    handler = SinkHandler(sink, level)
    target = logging.getLogger(logger)
    target.addHandler(handler)
    wanted = logging.getLevelName(level) if isinstance(level, str) else level
    if target.level == logging.NOTSET or target.level > wanted:
        target.setLevel(wanted)
    return handler


def detach(handler: SinkHandler, logger: str = LOGGER_NAME) -> None:
    """Remove a handler `attach` returned, and close its sink."""
    logging.getLogger(logger).removeHandler(handler)
    handler.close()
