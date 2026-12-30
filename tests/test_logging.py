"""Logging hygiene, structured fields, trace correlation and pluggable sinks."""

import io
import logging
import subprocess
import sys
from datetime import date

import pytest

from recensio import Ledger, MemoryStore
from recensio.changes import CallbackSink
from recensio.logging import (
    LogEvent,
    LogSink,
    SentrySink,
    SinkHandler,
    StdlibSink,
    attach,
    detach,
    log_extra,
)


class ListSink(LogSink):
    def __init__(self) -> None:
        self.events: list[LogEvent] = []
        self.closed = False

    def emit(self, event: LogEvent) -> None:
        self.events.append(event)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def sink():
    s = ListSink()
    handler = attach(s, logging.DEBUG)
    yield s
    detach(handler)
    logging.getLogger("recensio").setLevel(logging.NOTSET)


def test_import_adds_only_a_null_handler():
    """Importing recensio leaves the root logger alone and prints nothing."""
    code = (
        "import logging, recensio, recensio.ledger, recensio.logging\n"
        "root = logging.getLogger()\n"
        "pkg = logging.getLogger('recensio')\n"
        "assert root.handlers == [], root.handlers\n"
        "assert [type(h).__name__ for h in pkg.handlers] == ['NullHandler']\n"
        "logging.getLogger('recensio.ledger').warning('quiet')\n"
        "print('ok')\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "ok" and out.stderr == ""


def test_library_modules_use_named_loggers_and_never_configure_logging():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src" / "recensio"
    for path in src.rglob("*.py"):
        text = path.read_text()
        assert "basicConfig" not in text, path
        assert "getLogger()" not in text, path  # never the root logger
        for line in text.splitlines():
            if "getLogger(" in line and "logger = " in line:
                assert "getLogger(__name__)" in line, (path, line)


def test_log_extra_drops_none_and_guards_reserved_names():
    extra = log_extra(document_id="d1", count=3, scope=None, name="x")
    assert extra["document_id"] == "d1" and extra["count"] == 3
    assert "scope" not in extra
    assert extra["recensio_name"] == "x"  # 'name' belongs to LogRecord
    assert extra["recensio"] == {"document_id": "d1", "count": 3, "name": "x"}


async def test_writes_log_ids_and_counts_never_text(sink):
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "k", "K", "secret refund text", effective_from=date(2025, 1, 1)
    )
    written = [e for e in sink.events if e.message == "version written"]
    assert written and written[0].fields["document_id"] == doc.id
    assert written[0].fields["version_number"] == 1
    assert written[0].level == logging.DEBUG
    blob = repr([(e.message, e.fields) for e in sink.events])
    assert "secret refund text" not in blob


async def test_failing_change_sink_is_logged_then_raised(sink):
    async def boom(change):
        raise RuntimeError("index down")

    ledger = Ledger(MemoryStore(), sinks=[CallbackSink(boom)])
    with pytest.raises(RuntimeError):
        await ledger.create_document("k", "K", "text", effective_from=date(2025, 1, 1))
    errors = [e for e in sink.events if e.is_error]
    assert errors and errors[0].fields["sink"] == "CallbackSink"
    assert errors[0].fields["version_id"] and errors[0].exc_info[1] is not None


def test_trace_ids_join_logs_to_spans(sink):
    from opentelemetry.sdk.trace import TracerProvider

    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("outer") as span:
        logging.getLogger("recensio.test").info("inside", extra=log_extra(n=1))
    event = sink.events[-1]
    assert event.trace_id == f"{span.get_span_context().trace_id:032x}"
    assert event.span_id == f"{span.get_span_context().span_id:016x}"


def test_detach_closes_the_sink():
    s = ListSink()
    handler = attach(s)
    assert isinstance(handler, SinkHandler)
    detach(handler)
    logging.getLogger("recensio").setLevel(logging.NOTSET)
    assert s.closed and handler not in logging.getLogger("recensio").handlers


def test_stdlib_sink_writes_one_line():
    stream = io.StringIO()
    StdlibSink(stream).emit(
        LogEvent(logging.WARNING, "WARNING", "recensio.x", "hello", 0.0, {"n": 2})
    )
    assert stream.getvalue() == "WARNING recensio.x: hello n=2\n"


def test_a_broken_sink_never_breaks_the_caller(monkeypatch):
    class Broken(LogSink):
        def emit(self, event):
            raise ValueError("nope")

    monkeypatch.setattr(logging, "raiseExceptions", False)
    handler = attach(Broken())
    try:
        logging.getLogger("recensio.x").error("still fine")
    finally:
        detach(handler)
        logging.getLogger("recensio").setLevel(logging.NOTSET)


class FakeScope:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def set_context(self, key, value):
        self.calls.append(("context", key, value))

    def set_tag(self, key, value):
        self.calls.append(("tag", key, value))


class FakeSentry:
    def __init__(self):
        self.calls = []

    def add_breadcrumb(self, **kw):
        self.calls.append(("breadcrumb", kw))

    def new_scope(self):
        return FakeScope(self.calls)

    def capture_message(self, message, level=None):
        self.calls.append(("message", message, level))

    def capture_exception(self, exc):
        self.calls.append(("exception", type(exc).__name__))


def test_sentry_sink_breadcrumbs_and_events():
    sdk = FakeSentry()
    handler = attach(SentrySink(sdk=sdk), logging.DEBUG)
    log = logging.getLogger("recensio.ledger")
    try:
        log.info("version written", extra=log_extra(version_id="v1"))
        log.error("sink failed", extra=log_extra(version_id="v2"))
        try:
            raise KeyError("x")
        except KeyError:
            log.exception("boom")
    finally:
        detach(handler)
        log.parent.setLevel(logging.NOTSET)
    kinds = [c[0] for c in sdk.calls]
    assert kinds[0] == "breadcrumb"
    assert sdk.calls[0][1]["data"] == {"version_id": "v1"}
    assert sdk.calls[0][1]["level"] == "info"
    assert ("message", "sink failed", "error") in sdk.calls
    assert ("context", "recensio", {"version_id": "v2"}) in sdk.calls
    assert ("exception", "KeyError") in sdk.calls


def test_sentry_sink_without_the_extra_says_how_to_install():
    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] == 'sentry_sdk':\n"
        "            raise ImportError('blocked')\n"
        "sys.meta_path.insert(0, Block())\n"
        "import recensio.logging as rl\n"
        "assert 'sentry_sdk' not in sys.modules\n"
        "try:\n"
        "    rl.SentrySink()\n"
        "except ImportError as exc:\n"
        "    assert 'recensio[sentry]' in str(exc)\n"
        "    print('ok')\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "ok"


def test_cli_setup_logging_writes_to_stderr(capsys):
    from recensio.cli import setup_logging

    handler = setup_logging("INFO")
    try:
        logging.getLogger("recensio.mcp").info("serving", extra=log_extra(tools=6))
        logging.getLogger("recensio.mcp").debug("hidden")
    finally:
        detach(handler)
        logging.getLogger("recensio").setLevel(logging.NOTSET)
    err = capsys.readouterr()
    assert "INFO recensio.mcp: serving tools=6" in err.err
    assert "hidden" not in err.err and err.out == ""
