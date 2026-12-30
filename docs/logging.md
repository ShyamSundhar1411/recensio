# Logging

> Standard-library logging under the `recensio` logger: silent by default, structured fields (ids, counts, durations, never document text), trace ids for correlation, and pluggable sinks such as Sentry.
>
> [← Home](index.md)

Recensio logs through Python's `logging`, each module with
`logging.getLogger(__name__)`, so every logger sits under `recensio`
(`recensio.ledger`, `recensio.changes`, `recensio.mcp.server`, ...). The
package adds a `NullHandler` and nothing else: it never calls
`basicConfig`, never touches the root logger, and prints nothing until your
application configures logging.

```python
import logging

logging.basicConfig(level=logging.INFO)                 # your application's setup
logging.getLogger("recensio").setLevel(logging.DEBUG)  # Recensio's internals too
```

## What is logged

| Level | Events |
|---|---|
| `DEBUG` | A version written (document id, version id and number, status, op counts); a write conflict retried; change sets applied to sinks; compaction, restore and replay results; vector store adapter calls with durations; MCP tool calls and refused HTTP requests. |
| `WARNING` | A storage alert (growth, size); a store that refused the pushed-down filter (the search falls back to post-filtering); an adapter health check that failed. |
| `ERROR` | A change sink that failed after the version was committed (with the sink, change and version ids: replay that sink); a retrieval trace sink that failed; an MCP tool that raised unexpectedly. |

`INFO` is left to the command-line tools and your application.

## Structured fields

Every record carries its fields twice: flattened onto the record, so
`%(document_id)s` works in a format string, and together as a mapping
under `record.recensio`, for JSON formatters. Fields are ids, counts,
durations and names, never document text, queries or keys. When an
OpenTelemetry span is active the fields also hold `trace_id` and `span_id`
(hex), so a log line leads to its trace (see [Tracing](tracing.md)).

`recensio.logging.log_extra(**fields)` builds the same `extra=` for your
own records.

## Sinks

A sink receives Recensio's records as `LogEvent`s (level, logger, message,
fields, `trace_id`, `span_id`, exception). Attach one with a single call;
nothing is attached by default.

```python
from recensio.logging import SentrySink, StdlibSink, attach, detach

handler = attach(StdlibSink())                  # one line per record on stderr
handler = attach(SentrySink(), level="INFO")    # pip install "recensio[sentry]"
detach(handler)
```

- `StdlibSink(stream=None)`: `LEVEL logger: message key=value ...` on a
  stream (stderr by default).
- `SentrySink(event_level=logging.ERROR)`: records below `event_level`
  become Sentry breadcrumbs; records at or above it become Sentry events
  (the exception when there is one), with the fields as a `recensio`
  context and the trace id as a tag. Initialise `sentry_sdk` yourself;
  `sentry_sdk` is imported only when a `SentrySink` is made.

`attach(sink, level="DEBUG", logger="recensio")` wraps the sink in a
`SinkHandler` (a `logging.Handler`), adds it to the logger, lowers the
logger's level to `level` if needed, and returns the handler. A sink that
raises never breaks the code that logged.

Write your own by subclassing `LogSink`:

```python
from recensio.logging import LogSink, attach


class ListSink(LogSink):
    def __init__(self):
        self.events = []

    def emit(self, event):  # a LogEvent
        self.events.append((event.level_name, event.message, dict(event.fields)))

    def close(self):  # optional: called by detach
        pass


attach(ListSink())
```

`Defaults(log_sinks=[...])` and `build_server(..., log_sinks=[...])` attach
sinks for you (see [Extending Recensio](extending.md)).

## Command-line tools

`python -m recensio.mcp`, `python -m recensio.studio` and
`python -m recensio.eval` take `--log-level` (or `RECENSIO_LOG_LEVEL`;
default `WARNING`) and write Recensio's records to stderr with
`StdlibSink`, leaving stdout to the MCP protocol and reports.
