"""OpenTelemetry spans for Recensio's public surface.

    from recensio import tracing

    tracing.instrument()                                  # the global provider
    tracing.instrument(provider, capture_content="retrieval", backends=["otel"])

Off until `instrument()` is called; until then every hook is a single check
and OpenTelemetry is never imported. Needs the `otel` extra (the
OpenTelemetry API only): the application chooses the SDK and the exporter,
so spans go wherever its other spans go and nest under its current span.
Recensio never sets a global tracer provider; it asks the one it is given
(or the global one) for the tracer `recensio` at the package's version.

Spans: search and its channels, filter, fusion, dedupe and rerank; query
parsing and planning; resolve; every write (create, ingest, edit, merge,
publish, withdraw, pin) with segmenting and entity extraction; diff, impact,
stats, compaction, restore, replay and explain; embedder calls; change sinks;
every storage call (`recensio.store.<operation>`); vector store adapters;
MCP tool calls (`execute_tool <tool>`) and FastAPI endpoints; evaluation.

`capture_content` decides how much text leaves the process (`ContentCapture`):

- "none" (default): no query or document text anywhere; ids, dates, scores
  and counts.
- "retrieval": also the query and the retrieved passages (cut to
  `max_chars`) on search spans.
- "all": also the text given to writes and the segments a resolve returns.

`RECENSIO_TRACE_CONTENT` sets the default when `instrument()` is not given one.

`backends` decides whose attribute conventions are written; each is a
`recensio.telemetry.TelemetryBackend` (`otel`, `generic`, `langfuse`,
`langsmith`, `openinference`, or your own). All built-ins by default;
`RECENSIO_TRACE_BACKENDS` (comma separated) sets the default.

A `Telemetry` holds one configuration. `instrument()` configures the
process-wide one; `Telemetry.create(...)` makes another, which a `Ledger`
takes as `telemetry=` (or `with tracing.use(t):` activates for a block).
See docs/tracing.md.
"""

import contextvars
import functools
import json
import os
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Callable, Iterator, Mapping, Sequence

from recensio.clock import Timer
from recensio.telemetry import (
    DEFAULT_BACKENDS,
    ContentCapture,
    SpanKind,
    TelemetryBackend,
    resolve_backends,
)

CONTENT_MODES = tuple(m.value for m in ContentCapture)
BACKENDS = DEFAULT_BACKENDS
INSTALL = 'pip install "recensio[otel]"'
DEFAULT_CONTENT = ContentCapture.NONE


def _plain(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return str(value)


def dumps(value: Any) -> str:
    return json.dumps(value, default=_plain, ensure_ascii=False)


def _attr(value: Any) -> Any:
    """An OTel attribute value: str, bool, int, float or a list of one of them."""
    if isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)) and all(
        isinstance(v, (str, bool, int, float)) for v in value
    ):
        return list(value)
    return dumps(value)


def _flat(attrs: Mapping[str, Any]) -> Iterator[tuple[str, Any]]:
    """Mappings one level deep become `key.sub` (as_of by basis); None skipped."""
    for key, value in attrs.items():
        if value is None:
            continue
        if isinstance(value, Mapping):
            for sub, v in value.items():
                if v is not None:
                    yield f"{key}.{sub}", v
        else:
            yield key, value


def _recording(span: Any) -> bool:
    return span is not None and span.is_recording()


def _kind(kind: str | SpanKind) -> SpanKind:
    try:
        return SpanKind(kind)
    except ValueError:
        return SpanKind.SPAN


def _content(value: str | bool | ContentCapture | None) -> ContentCapture:
    if value is None:
        value = os.environ.get("RECENSIO_TRACE_CONTENT", DEFAULT_CONTENT.value)
    if value is True:
        return ContentCapture.ALL
    if value is False:
        return ContentCapture.NONE
    try:
        return ContentCapture(value)
    except ValueError:
        raise ValueError(f"capture_content is one of {CONTENT_MODES}") from None


def _backends(spec: Any) -> tuple[TelemetryBackend, ...]:
    if spec is None:
        env = os.environ.get("RECENSIO_TRACE_BACKENDS", "")
        spec = [b.strip() for b in env.split(",") if b.strip()] or DEFAULT_BACKENDS
    if isinstance(spec, (str, TelemetryBackend)):
        spec = [spec]
    try:
        return resolve_backends(spec)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"backends: {exc}") from exc


class Telemetry:
    """One tracing configuration: a tracer, a content mode and backends.

    `Telemetry()` is off. `Telemetry.create(provider, ...)` gets the
    `recensio` tracer from `provider` (default: the global one).
    """

    def __init__(
        self,
        tracer: Any = None,
        *,
        capture_content: str | bool | ContentCapture | None = DEFAULT_CONTENT,
        max_chars: int = 1000,
        backends: Any = DEFAULT_BACKENDS,
    ) -> None:
        self.tracer = tracer
        self.content = _content(capture_content)
        self.max_chars = max_chars
        self.backends = _backends(backends)

    @classmethod
    def create(
        cls,
        tracer_provider: Any = None,
        *,
        capture_content: str | bool | ContentCapture | None = None,
        max_chars: int = 1000,
        backends: Any = None,
    ) -> "Telemetry":
        t = cls(capture_content=capture_content, max_chars=max_chars, backends=backends)
        t.tracer = _tracer(tracer_provider)
        return t

    @property
    def enabled(self) -> bool:
        return self.tracer is not None

    @property
    def backend_names(self) -> frozenset[str]:
        return frozenset(b.name for b in self.backends)

    def captures(self, what: str) -> bool:
        """Whether text of this kind ("retrieval" or "all") is recorded."""
        if what == ContentCapture.RETRIEVAL:
            return self.content in (ContentCapture.RETRIEVAL, ContentCapture.ALL)
        return self.content == ContentCapture.ALL

    def clip(self, text: str | None) -> str:
        text = text or ""
        n = self.max_chars
        return text if len(text) <= n else text[:n] + "..."

    @contextmanager
    def span(
        self,
        name: str,
        kind: str | SpanKind = SpanKind.SPAN,
        attrs: Mapping[str, Any] | None = None,
        input: Any = None,
    ) -> Iterator[Any]:
        """A child of the current span; yields None when tracing is off."""
        if self.tracer is None:
            yield None
            return
        with self.tracer.start_as_current_span(name) as s:
            if s.is_recording():
                k = _kind(kind)
                for b in self.backends:
                    b.on_start(s, k, name)
                if attrs:
                    self.set_attrs(s, attrs)
                if input is not None:
                    self.set_io(s, "input", input)
            try:
                yield s
            except BaseException as exc:
                if s.is_recording():
                    for b in self.backends:
                        b.set_error(s, exc)
                raise

    def set_attrs(self, span: Any, attrs: Mapping[str, Any]) -> None:
        """Metadata, for every backend, skipping None."""
        if not _recording(span):
            return
        for key, value in _flat(attrs):
            v = _attr(value)
            for b in self.backends:
                b.set_metadata(span, key, v)

    def set_io(self, span: Any, which: str, value: Any) -> None:
        """The span's input or output (JSON unless a string)."""
        if not _recording(span):
            return
        text = value if isinstance(value, str) else dumps(value)
        mime = "text/plain" if isinstance(value, str) else "application/json"
        for b in self.backends:
            b.set_io(span, which, value, text, mime)

    def documents(self, hits: Sequence[Any]) -> dict[str, list[dict[str, Any]]]:
        """Hits as retriever documents: {"documents": [{page_content, metadata}]}.

        `page_content` is empty unless retrieval content is captured.
        """
        text = self.captures(ContentCapture.RETRIEVAL)
        return {
            "documents": [
                {
                    "page_content": self.clip(h.text) if text else "",
                    "metadata": {
                        "id": h.id,
                        "document_key": h.document_key,
                        "document_id": h.document_id,
                        "version_number": h.version_number,
                        "version_id": h.version_id,
                        "segment_id": h.segment_id,
                        "valid_from": h.valid_from,
                        "valid_to": h.valid_to,
                        "start": getattr(h, "start", None),
                        "end": getattr(h, "end", None),
                        "window_of": getattr(h, "window_of", ""),
                        "scope": h.scope,
                        "score": h.score,
                        "why": list(h.why),
                    },
                }
                for h in hits
            ]
        }

    def set_documents(self, span: Any, hits: Sequence[Any]) -> None:
        """A retriever span's output: its documents, for every backend."""
        if not _recording(span):
            return
        docs = self.documents(hits)
        self.set_io(span, "output", docs)
        plain = json.loads(dumps(docs["documents"]))
        for b in self.backends:
            b.set_documents(span, plain)

    def __repr__(self) -> str:
        names = ",".join(sorted(self.backend_names))
        return (
            f"Telemetry(enabled={self.enabled}, content={self.content.value}, "
            f"backends={names})"
        )


def _tracer(tracer_provider: Any) -> Any:
    try:
        from opentelemetry import trace
    except ImportError as exc:  # pragma: no cover - exercised without the extra
        raise ImportError(f"recensio.tracing needs the otel extra: {INSTALL}") from exc
    from recensio import __version__

    return trace.get_tracer("recensio", __version__, tracer_provider=tracer_provider)


# The process-wide configuration, set by instrument(); a Telemetry made active
# with use() (a Ledger's own, for instance) takes its place within a call.
_state = Telemetry()
_current: contextvars.ContextVar[Telemetry | None] = contextvars.ContextVar(
    "recensio_telemetry", default=None
)


def active() -> Telemetry:
    """The Telemetry in effect here: one made active with `use`, else the
    process-wide one."""
    return _current.get() or _state


@contextmanager
def use(telemetry: Telemetry | None) -> Iterator[Telemetry]:
    """Make `telemetry` the active one inside the block (None: no change)."""
    if telemetry is None:
        yield active()
        return
    token = _current.set(telemetry)
    try:
        yield telemetry
    finally:
        _current.reset(token)


def instrument(
    tracer_provider: Any = None,
    *,
    capture_content: str | bool | ContentCapture | None = None,
    max_chars: int = 1000,
    backends: Sequence[str | TelemetryBackend | type] | None = None,
) -> Telemetry:
    """Start emitting spans through `tracer_provider` (default: the global one).

    `capture_content`: "none" (default), "retrieval" or "all"; True means
    "all", False "none". `max_chars` cuts each captured text. `backends`:
    names, `TelemetryBackend` instances or classes (default: every built-in).
    Returns the process-wide `Telemetry`.
    """
    configured = Telemetry.create(
        tracer_provider,
        capture_content=capture_content,
        max_chars=max_chars,
        backends=backends,
    )
    _state.content = configured.content
    _state.max_chars = configured.max_chars
    _state.backends = configured.backends
    _state.tracer = configured.tracer
    return _state


def uninstrument() -> None:
    """Stop emitting spans."""
    _state.tracer = None


# -- the hooks the rest of Recensio calls (they use the active Telemetry) --------


def enabled() -> bool:
    return active().tracer is not None


def captures(what: str) -> bool:
    """Whether text of this kind ("retrieval" or "all") is recorded."""
    return active().captures(what)


def clip(text: str | None) -> str:
    return active().clip(text)


def span(
    name: str,
    kind: str | SpanKind = SpanKind.SPAN,
    attrs: Mapping[str, Any] | None = None,
    input: Any = None,
) -> Any:
    """A child of the current span; yields None when tracing is off."""
    return active().span(name, kind, attrs, input)


def set_attrs(span: Any, attrs: Mapping[str, Any]) -> None:
    active().set_attrs(span, attrs)


def set_io(span: Any, which: str, value: Any) -> None:
    active().set_io(span, which, value)


def documents(hits: Sequence[Any]) -> dict[str, list[dict[str, Any]]]:
    return active().documents(hits)


def set_documents(span: Any, hits: Sequence[Any]) -> None:
    active().set_documents(span, hits)


async def embed(embedder: Any, texts: Sequence[str]) -> list[list[float]]:
    """`embedder.embed(texts)` inside a `recensio.embed` span (when tracing)."""
    tel = active()
    if tel.tracer is None:
        return await embedder.embed(texts)
    attrs = {
        "embedder": getattr(embedder, "name", type(embedder).__name__),
        "texts": len(texts),
    }
    with tel.span("recensio.embed", SpanKind.EMBEDDING, attrs) as s:
        timer = Timer.started()
        vectors = await embedder.embed(texts)
        tel.set_attrs(
            s,
            {
                "dimensions": len(vectors[0]) if vectors else None,
                "latency_ms": round(timer.ms, 3),
            },
        )
        return vectors


def _ref(args: Sequence[Any], kwargs: Mapping[str, Any], name: str, pos: int) -> Any:
    return kwargs[name] if name in kwargs else (args[pos] if len(args) > pos else None)


def version_attrs(v: Any) -> dict[str, Any]:
    if v is None:
        return {"changed": False}
    return {
        "version.id": v.id,
        "version.number": v.number,
        "version.status": v.status,
        "version.effective_from": v.effective_from,
        "version.parents": list(v.parents),
        "ops.added": v.added,
        "ops.removed": v.removed,
        "ops.moved": v.moved,
    }


def _own(obj: Any) -> Telemetry | None:
    own = getattr(obj, "telemetry", None)
    return own if isinstance(own, Telemetry) else None


def scoped(fn: Callable) -> Callable:
    """Run an async method with its object's own `telemetry` active (if any),
    so the spans made inside it (search, resolve) use that configuration."""

    @functools.wraps(fn)
    async def inner(self: Any, *args: Any, **kwargs: Any) -> Any:
        own = _own(self)
        if own is None:
            return await fn(self, *args, **kwargs)
        with use(own):
            return await fn(self, *args, **kwargs)

    return inner


def traced(
    name: str,
    kind: str | SpanKind = SpanKind.SPAN,
    attrs: Callable[..., Mapping[str, Any]] | None = None,
    result: Callable[[Any], Mapping[str, Any]] | None = None,
) -> Callable:
    """Wrap an async method in a span named `name`.

    `attrs(self, *args, **kwargs)` gives the span's attributes before the
    call and `result(out)` those after it (ids and counts, never text). An
    object with its own `telemetry` (a Ledger given `telemetry=`) uses it.
    """

    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def inner(self: Any, *args: Any, **kwargs: Any) -> Any:
            own = _own(self)
            tel = own or active()
            if tel.tracer is None:
                return await fn(self, *args, **kwargs)
            with use(own):
                before = attrs(self, *args, **kwargs) if attrs else None
                with tel.span(name, kind, before) as s:
                    out = await fn(self, *args, **kwargs)
                    if result is not None and _recording(s):
                        tel.set_attrs(s, result(out))
                    return out

        return inner

    return wrap


def traced_write(
    op: str, content_arg: str | None = None, content_pos: int = 1
) -> Callable:
    """Wrap an async ledger write in a `recensio.<op>` span.

    Records the document reference, scope and effective date asked for, and
    the version written (number, status, op counts). The text written is
    recorded only with capture_content="all".
    """

    def wrap(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def inner(self: Any, *args: Any, **kwargs: Any) -> Any:
            own = _own(self)
            tel = own or active()
            if tel.tracer is None:
                return await fn(self, *args, **kwargs)
            first = args[0] if args else None
            attrs = {
                "operation": op,
                "document": first if op != "publish" else None,
                "parents": kwargs.get("parents")
                or (args[1] if op == "merge" else None),
                "version.id": first if op == "publish" else None,
                "scope": kwargs.get("scope"),
                "effective_from": kwargs.get("effective_from"),
                "author": kwargs.get("author"),
            }
            payload = None
            if content_arg and tel.captures(ContentCapture.ALL):
                text = _ref(args, kwargs, content_arg, content_pos)
                payload = {content_arg: text if isinstance(text, str) else dumps(text)}
            with use(own), tel.span(
                f"recensio.{op}", SpanKind.SPAN, attrs, payload
            ) as s:
                out = await fn(self, *args, **kwargs)
                version = out[1] if isinstance(out, tuple) else out
                tel.set_attrs(s, version_attrs(version))
                if isinstance(out, tuple) and hasattr(out[0], "id"):
                    tel.set_attrs(s, {"document_id": out[0].id})
                return out

        return inner

    return wrap


__all__ = [
    "BACKENDS",
    "CONTENT_MODES",
    "ContentCapture",
    "SpanKind",
    "Telemetry",
    "TelemetryBackend",
    "active",
    "captures",
    "documents",
    "embed",
    "enabled",
    "instrument",
    "set_attrs",
    "set_documents",
    "set_io",
    "span",
    "scoped",
    "traced",
    "traced_write",
    "uninstrument",
    "use",
]
