"""OpenTelemetry spans for search, resolve, writes, query parsing and eval.

    from recensio import tracing

    tracing.instrument()                        # the global tracer provider
    tracing.instrument(provider, capture_content="none")

Off until `instrument()` is called; until then every hook is a single
check and nothing is imported. Needs the `otel` extra (the OpenTelemetry
API only): the application chooses the SDK and the exporter, so spans go
wherever its other spans go (Langfuse, LangSmith, any OTLP backend) and nest
under its current span.

Each span carries the attributes that Langfuse and LangSmith read from OTLP
(`langfuse.observation.*`, `langsmith.span.kind`, OpenInference
`input.value` / `output.value`), so both show retriever runs with their
documents. See docs/tracing.md.

`capture_content` decides how much text leaves the process:

- "retrieval" (default): the query and the retrieved passages (cut to
  `max_chars`) on search spans; writes and resolve carry ids, numbers, dates
  and counts only.
- "all": also the text given to writes and the segments a resolve returns.
- "none": no query or document text anywhere; ids, dates, scores and counts.

`RECENSIO_TRACE_CONTENT` sets the default when `instrument()` is not given one.
"""

import functools
import json
import os
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Callable, Iterator, Mapping, Sequence

CONTENT_MODES = ("none", "retrieval", "all")
INSTALL = (
    'pip install "recensio[otel] @ git+https://github.com/ShyamSundhar1411/recensio"'
)

# Our kinds, and what each backend calls them.
_LANGSMITH_KIND = {"retriever": "retriever", "span": "chain", "chain": "chain"}
_OPENINFERENCE_KIND = {"retriever": "RETRIEVER", "span": "CHAIN", "chain": "CHAIN"}


class _State:
    tracer: Any = None
    content: str = "retrieval"
    max_chars: int = 1000


_state = _State()


def instrument(
    tracer_provider: Any = None,
    *,
    capture_content: str | bool | None = None,
    max_chars: int = 1000,
) -> None:
    """Start emitting spans through `tracer_provider` (default: the global one).

    `capture_content`: "retrieval" (default), "all" or "none"; True means
    "all", False "none". `max_chars` cuts each captured text.
    """
    try:
        from opentelemetry import trace
    except ImportError as exc:  # pragma: no cover - exercised without the extra
        raise ImportError(f"recensio.tracing needs the otel extra: {INSTALL}") from exc
    from recensio import __version__

    if capture_content is None:
        capture_content = os.environ.get("RECENSIO_TRACE_CONTENT", "retrieval")
    if capture_content is True:
        capture_content = "all"
    elif capture_content is False:
        capture_content = "none"
    if capture_content not in CONTENT_MODES:
        raise ValueError(f"capture_content is one of {CONTENT_MODES}")
    _state.content = capture_content
    _state.max_chars = max_chars
    _state.tracer = trace.get_tracer(
        "recensio", __version__, tracer_provider=tracer_provider
    )


def uninstrument() -> None:
    """Stop emitting spans."""
    _state.tracer = None


def enabled() -> bool:
    return _state.tracer is not None


def captures(what: str) -> bool:
    """Whether text of this kind ("retrieval" or "all") is recorded."""
    if what == "retrieval":
        return _state.content in ("retrieval", "all")
    return _state.content == "all"


def clip(text: str | None) -> str:
    text = text or ""
    n = _state.max_chars
    return text if len(text) <= n else text[:n] + "..."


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


def set_attrs(span: Any, attrs: Mapping[str, Any]) -> None:
    """Set `recensio.*` attributes (and Langfuse metadata), skipping None."""
    if span is None:
        return
    for key, value in attrs.items():
        if value is None:
            continue
        v = _attr(value)
        span.set_attribute(f"recensio.{key}", v)
        span.set_attribute(f"langfuse.observation.metadata.{key}", v)
        span.set_attribute(f"langsmith.metadata.{key}", v)


def set_io(span: Any, which: str, value: Any) -> None:
    """The span's input or output, as JSON, for both backends."""
    if span is None:
        return
    text = value if isinstance(value, str) else dumps(value)
    span.set_attribute(f"langfuse.observation.{which}", text)
    span.set_attribute(f"{which}.value", text)
    span.set_attribute(
        f"{which}.mime_type",
        "text/plain" if isinstance(value, str) else "application/json",
    )


@contextmanager
def span(
    name: str,
    kind: str = "span",
    attrs: Mapping[str, Any] | None = None,
    input: Any = None,
) -> Iterator[Any]:
    """A child of the current span; yields None when tracing is off."""
    tracer = _state.tracer
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name) as s:
        s.set_attribute("langfuse.observation.type", kind)
        s.set_attribute("langsmith.span.kind", _LANGSMITH_KIND.get(kind, "chain"))
        s.set_attribute(
            "openinference.span.kind", _OPENINFERENCE_KIND.get(kind, "CHAIN")
        )
        if attrs:
            set_attrs(s, attrs)
        if input is not None:
            set_io(s, "input", input)
        yield s


def documents(hits: Sequence[Any]) -> dict[str, list[dict[str, Any]]]:
    """Hits as retriever documents: {"documents": [{page_content, metadata}]}.

    The shape LangSmith renders for a retriever run; Langfuse shows it as JSON.
    `page_content` is empty unless retrieval content is captured.
    """
    text = captures("retrieval")
    return {
        "documents": [
            {
                "page_content": clip(h.text) if text else "",
                "metadata": {
                    "id": h.id,
                    "document_key": h.document_key,
                    "document_id": h.document_id,
                    "version_number": h.version_number,
                    "version_id": h.version_id,
                    "segment_id": h.segment_id,
                    "valid_from": h.valid_from,
                    "valid_to": h.valid_to,
                    "scope": h.scope,
                    "score": h.score,
                    "why": list(h.why),
                },
            }
            for h in hits
        ]
    }


def set_documents(span: Any, hits: Sequence[Any]) -> None:
    """A retriever span's output: the documents, in the shapes both backends read.

    `langfuse.observation.output` / `output.value` get {"documents": [...]};
    LangSmith also reads `retrieval.documents.{n}.document.content` and
    `.metadata` (OpenInference) into `outputs.documents[n]`.
    """
    if span is None:
        return
    docs = documents(hits)
    set_io(span, "output", docs)
    for n, d in enumerate(docs["documents"]):
        prefix = f"retrieval.documents.{n}.document"
        span.set_attribute(f"{prefix}.id", d["metadata"]["id"])
        span.set_attribute(f"{prefix}.score", float(d["metadata"]["score"]))
        span.set_attribute(f"{prefix}.content", d["page_content"])
        span.set_attribute(f"{prefix}.metadata", dumps(d["metadata"]))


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
            if _state.tracer is None:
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
            if content_arg and captures("all"):
                text = _ref(args, kwargs, content_arg, content_pos)
                payload = {content_arg: text if isinstance(text, str) else dumps(text)}
            with span(f"recensio.{op}", "span", attrs, payload) as s:
                out = await fn(self, *args, **kwargs)
                version = out[1] if isinstance(out, tuple) else out
                set_attrs(s, version_attrs(version))
                if isinstance(out, tuple) and hasattr(out[0], "id"):
                    set_attrs(s, {"document_id": out[0].id})
                return out

        return inner

    return wrap


__all__ = [
    "CONTENT_MODES",
    "captures",
    "documents",
    "enabled",
    "instrument",
    "set_attrs",
    "set_documents",
    "set_io",
    "span",
    "traced_write",
    "uninstrument",
]
