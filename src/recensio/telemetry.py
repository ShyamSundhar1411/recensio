"""Telemetry backends: how Recensio's spans are spelled for each vendor.

Recensio's span code is vendor-neutral. Each span reports a kind
(`SpanKind`), metadata (ids, dates, counts), an input and an output, the
documents a retriever returned, and any error. A `TelemetryBackend`
writes those as the attributes one tool reads:

| Name | Class | Attributes |
|---|---|---|
| `otel` | `OTelBackend` | OpenTelemetry semantic conventions: `gen_ai.*`, `db.*`, `mcp.*`, `error.type` |
| `generic` | `GenericBackend` | `recensio.<key>` |
| `langfuse` | `LangfuseBackend` | `langfuse.observation.*` |
| `langsmith` | `LangSmithBackend` | `langsmith.*`, `input.value` / `output.value`, `retrieval.documents.*` |
| `openinference` | `OpenInferenceBackend` | `openinference.span.kind`, `input.*` / `output.*`, `retrieval.documents.*` |

Add a vendor by subclassing `TelemetryBackend` and either passing an
instance to `tracing.instrument(backends=[...])` or registering it under a
name with `register_backend`, after which the name works too.

    class AcmeBackend(TelemetryBackend):
        name = "acme"
        def on_start(self, span, kind, name): span.set_attribute("acme.kind", kind.value)
        def set_metadata(self, span, key, value): span.set_attribute(f"acme.{key}", value)
        def set_io(self, span, which, value, text, mime): span.set_attribute(f"acme.{which}", text)

    register_backend(AcmeBackend)
    tracing.instrument(backends=["acme", "otel"])
"""

import json
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "DEFAULT_BACKENDS",
    "ContentCapture",
    "GenericBackend",
    "LangSmithBackend",
    "LangfuseBackend",
    "OTelBackend",
    "OpenInferenceBackend",
    "SpanKind",
    "TelemetryBackend",
    "backend_names",
    "get_backend",
    "register_backend",
    "resolve_backends",
]


class SpanKind(str, Enum):
    """What a span is. A str, so "retriever" and SpanKind.RETRIEVER are equal."""

    SPAN = "span"  # a step inside Recensio
    CHAIN = "chain"
    RETRIEVER = "retriever"  # a search returning documents
    EMBEDDING = "embedding"  # an embedder call
    TOOL = "tool"  # an agent tool call (MCP)
    STORE = "store"  # a storage backend call
    SOURCE = "source"  # a source connector call (list, fetch)

    def __str__(self) -> str:
        return self.value


class ContentCapture(str, Enum):
    """How much text leaves the process on spans.

    NONE (default): ids, dates, scores and counts only.
    RETRIEVAL: also the query and the retrieved passages on search spans.
    ALL: also the text given to writes and returned by resolve.
    """

    NONE = "none"
    RETRIEVAL = "retrieval"
    ALL = "all"

    def __str__(self) -> str:
        return self.value


class TelemetryBackend(ABC):
    """Maps Recensio's neutral span events to one tool's attributes.

    Implement `on_start`, `set_metadata` and `set_io`; override
    `set_documents` and `set_error` to record those too. Every method gets
    the OpenTelemetry span; values are already OTel attribute values (str,
    bool, int, float or a list of one of them), `text` is the input or
    output as a string (JSON unless it was a string) and `mime` its type.
    """

    name: str = ""

    @abstractmethod
    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        """A span started: record its kind."""

    @abstractmethod
    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        """One metadata value (`k`, `as_of`, `version.number`, ...)."""

    @abstractmethod
    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        """The span's input or output (`which` is "input" or "output")."""

    def set_documents(  # noqa: B027 - optional, a no-op by default
        self, span: Any, documents: Sequence[Mapping[str, Any]]
    ) -> None:
        """A retriever's documents: `{"page_content", "metadata"}` each
        (`page_content` is empty unless retrieval content is captured)."""

    def set_error(  # noqa: B027 - optional, a no-op by default
        self, span: Any, error: BaseException
    ) -> None:
        """The span ended with an exception. OpenTelemetry already records
        the exception event and the error status."""

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


def _dumps(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False)


class GenericBackend(TelemetryBackend):
    """`recensio.<key>` for any backend that reads raw attributes."""

    name = "generic"

    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        pass

    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        span.set_attribute(f"recensio.{key}", value)

    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        pass


class LangfuseBackend(TelemetryBackend):
    """Langfuse's OTLP attributes (`langfuse.observation.*`)."""

    name = "langfuse"
    KINDS = {
        SpanKind.RETRIEVER: "retriever",
        SpanKind.EMBEDDING: "embedding",
        SpanKind.TOOL: "tool",
        SpanKind.CHAIN: "chain",
    }

    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        span.set_attribute("langfuse.observation.type", self.KINDS.get(kind, "span"))

    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        span.set_attribute(f"langfuse.observation.metadata.{key}", value)

    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        span.set_attribute(f"langfuse.observation.{which}", text)


class _RetrievalDocuments:
    """`retrieval.documents.<n>.document.*`, read by LangSmith and OpenInference."""

    def set_documents(self, span: Any, documents: Sequence[Mapping[str, Any]]) -> None:
        for n, d in enumerate(documents):
            prefix = f"retrieval.documents.{n}.document"
            md = d["metadata"]
            span.set_attribute(f"{prefix}.id", md["id"])
            span.set_attribute(f"{prefix}.score", float(md["score"]))
            span.set_attribute(f"{prefix}.content", d["page_content"])
            span.set_attribute(f"{prefix}.metadata", _dumps(md))


class LangSmithBackend(_RetrievalDocuments, TelemetryBackend):
    """LangSmith's OTLP attributes (`langsmith.*`, `input.value`, documents)."""

    name = "langsmith"
    KINDS = {
        SpanKind.RETRIEVER: "retriever",
        SpanKind.EMBEDDING: "embedding",
        SpanKind.TOOL: "tool",
    }

    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        span.set_attribute("langsmith.span.kind", self.KINDS.get(kind, "chain"))

    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        span.set_attribute(f"langsmith.metadata.{key}", value)

    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        span.set_attribute(f"{which}.value", text)


class OpenInferenceBackend(_RetrievalDocuments, TelemetryBackend):
    """OpenInference (Arize Phoenix and others): span kind, input/output, documents."""

    name = "openinference"
    KINDS = {
        SpanKind.RETRIEVER: "RETRIEVER",
        SpanKind.EMBEDDING: "EMBEDDING",
        SpanKind.TOOL: "TOOL",
    }

    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        span.set_attribute("openinference.span.kind", self.KINDS.get(kind, "CHAIN"))

    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        pass

    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        span.set_attribute(f"{which}.value", text)
        span.set_attribute(f"{which}.mime_type", mime)


class OTelBackend(TelemetryBackend):
    """OpenTelemetry semantic conventions.

    `gen_ai.operation.name` ("retrieval", "embeddings", "execute_tool"),
    `gen_ai.request.top_k`, `gen_ai.data_source.id`, `gen_ai.tool.name`,
    `gen_ai.request.model` and `gen_ai.embeddings.dimension.count`;
    `db.system.name`, `db.operation.name`, `db.collection.name`,
    `db.operation.batch.size` and `db.response.returned_rows` on store calls;
    `mcp.method.name`; `gen_ai.retrieval.documents` (ids and scores only)
    and, when retrieval content is captured, `gen_ai.retrieval.query.text`;
    `error.type` on failure.
    """

    name = "otel"
    OPERATIONS = {
        SpanKind.RETRIEVER: "retrieval",
        SpanKind.EMBEDDING: "embeddings",
        SpanKind.TOOL: "execute_tool",
    }
    # Recensio metadata key -> semantic-convention attribute.
    KEYS = {
        "k": "gen_ai.request.top_k",
        "data_source": "gen_ai.data_source.id",
        "tool": "gen_ai.tool.name",
        "embedder": "gen_ai.request.model",
        "dimensions": "gen_ai.embeddings.dimension.count",
        "db.system": "db.system.name",
        "db.operation": "db.operation.name",
        "db.collection": "db.collection.name",
        "batch": "db.operation.batch.size",
        "rows": "db.response.returned_rows",
        "mcp.method": "mcp.method.name",
    }

    def on_start(self, span: Any, kind: SpanKind, name: str) -> None:
        op = self.OPERATIONS.get(kind)
        if op:
            span.set_attribute("gen_ai.operation.name", op)

    def set_metadata(self, span: Any, key: str, value: Any) -> None:
        attr = self.KEYS.get(key)
        if attr:
            span.set_attribute(attr, value)

    def set_io(self, span: Any, which: str, value: Any, text: str, mime: str) -> None:
        if which == "input" and isinstance(value, Mapping):
            query = value.get("query")
            if isinstance(query, str):
                span.set_attribute("gen_ai.retrieval.query.text", query)

    def set_documents(self, span: Any, documents: Sequence[Mapping[str, Any]]) -> None:
        span.set_attribute(
            "gen_ai.retrieval.documents",
            _dumps(
                [
                    {"id": d["metadata"]["id"], "score": d["metadata"]["score"]}
                    for d in documents
                ]
            ),
        )

    def set_error(self, span: Any, error: BaseException) -> None:
        span.set_attribute("error.type", type(error).__qualname__)


# -- registry ---------------------------------------------------------------------

_REGISTRY: dict[str, type[TelemetryBackend] | TelemetryBackend] = {}

# Written by default: every built-in.
DEFAULT_BACKENDS = ("langfuse", "langsmith", "openinference", "generic", "otel")


def register_backend(
    backend: type[TelemetryBackend] | TelemetryBackend,
    name: str | None = None,
    *,
    replace: bool = False,
) -> Any:
    """Register a backend class (or instance) under `name` (default its
    `name` attribute). Returns `backend`, so it works as a class decorator."""
    key = name or getattr(backend, "name", "")
    if not key:
        raise ValueError("a telemetry backend needs a name")
    is_backend = isinstance(backend, TelemetryBackend) or (
        isinstance(backend, type) and issubclass(backend, TelemetryBackend)
    )
    if not is_backend:
        raise TypeError(f"{backend!r} is not a TelemetryBackend")
    if key in _REGISTRY and not replace and _REGISTRY[key] is not backend:
        raise ValueError(f"a telemetry backend named {key!r} is registered")
    _REGISTRY[key] = backend
    return backend


def backend_names() -> tuple[str, ...]:
    return tuple(_REGISTRY)


def get_backend(name: str) -> TelemetryBackend:
    """A registered backend, by name, as an instance."""
    try:
        found = _REGISTRY[name]
    except KeyError:
        raise ValueError(
            f"unknown telemetry backend {name!r}; registered: {backend_names()}"
        ) from None
    return found() if isinstance(found, type) else found


def resolve_backends(
    spec: Iterable[str | TelemetryBackend | type[TelemetryBackend]],
) -> tuple[TelemetryBackend, ...]:
    """Backend instances from names, instances or classes (order kept,
    repeats dropped)."""
    out: list[TelemetryBackend] = []
    seen: set[Any] = set()
    for item in spec:
        if isinstance(item, str):
            backend = get_backend(item.strip())
        elif isinstance(item, TelemetryBackend):
            backend = item
        elif isinstance(item, type) and issubclass(item, TelemetryBackend):
            backend = item()
        else:
            raise TypeError(f"{item!r} is not a backend name or TelemetryBackend")
        key = backend.name or id(backend)
        if key not in seen:
            seen.add(key)
            out.append(backend)
    if not out:
        raise ValueError(f"choose at least one backend, e.g. {DEFAULT_BACKENDS}")
    return tuple(out)


for _cls in (
    LangfuseBackend,
    LangSmithBackend,
    OpenInferenceBackend,
    GenericBackend,
    OTelBackend,
):
    register_backend(_cls)
