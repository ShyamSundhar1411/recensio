"""Shared pieces of the store and framework adapters.

- `as_embedder`: an `Embedder`, or any function `texts -> vectors` (sync or
  async), as an `Embedder`.
- `MirrorSink`, `StoreRetriever`, `is_neutral`: defined in
  `recensio.adapters.base` (with the `VectorStoreAdapter` base class) and
  re-exported here.
- `provenance`: the metadata the LangChain and LlamaIndex adapters attach.
"""

import asyncio
import inspect
from datetime import date, datetime
from typing import Any, Callable, Coroutine, Mapping, Sequence, TypeVar

from recensio.adapters.base import MirrorSink, StoreRetriever, is_neutral
from recensio.filters import AsOf
from recensio.retrieval.hit import Hit

T = TypeVar("T")

__all__ = [
    "FunctionEmbedder",
    "MirrorSink",
    "StoreRetriever",
    "as_embedder",
    "call",
    "coerce_as_of",
    "coerce_known_at",
    "is_neutral",
    "provenance",
    "run_sync",
]


class FunctionEmbedder:
    """Wraps `fn(texts) -> vectors` (sync or async) as an `Embedder`."""

    def __init__(self, fn: Callable[[list[str]], Any], name: str = "function") -> None:
        self.fn = fn
        self.name = name

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = self.fn(list(texts))
        if inspect.isawaitable(out):
            out = await out
        return [[float(x) for x in v] for v in out]


def as_embedder(embedder: Any) -> Any:
    if embedder is None or hasattr(embedder, "embed"):
        return embedder
    if callable(embedder):
        return FunctionEmbedder(embedder)
    raise TypeError("embedder must have `async embed(texts)` or be a function")


async def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Await an async client method; run a sync one in a worker thread."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    out = await asyncio.to_thread(fn, *args, **kwargs)
    return await out if inspect.isawaitable(out) else out


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine from sync code, also when an event loop is running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = asyncio.run(coro)
        except Exception as e:  # re-raised in the caller's thread
            box["error"] = e

    import threading

    t = threading.Thread(target=target)
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


# -- framework metadata ----------------------------------------------------------


def _iso(d: date | datetime | None) -> str | None:
    return d.isoformat() if d else None


def as_of_value(as_of: AsOf) -> Any:
    if as_of is None or isinstance(as_of, date):
        return _iso(as_of)
    return {b: _iso(d) for b, d in as_of.items()}


def provenance(
    hit: Hit, as_of: AsOf = None, known_at: datetime | None = None
) -> dict[str, Any]:
    """A hit's provenance as flat-ish metadata: version, validity, citation,
    and the point in time the search answered for."""
    cite = hit.citation()
    return {
        **hit.metadata,
        "score": hit.score,
        "why": list(hit.why),
        "paths": [list(p) for p in hit.paths],
        "document_key": hit.document_key,
        "document_id": hit.document_id,
        "version_number": hit.version_number,
        "version_id": hit.version_id,
        "segment_id": hit.segment_id,
        "valid_from": _iso(hit.valid_from),
        "valid_to": _iso(hit.valid_to),
        "start": hit.start,
        "end": hit.end,
        "window_of": hit.window_of,
        "scope": hit.scope,
        "citation": str(cite) if cite else None,
        "as_of": as_of_value(as_of),
        "known_at": _iso(known_at),
    }


def coerce_as_of(value: Any) -> AsOf:
    if value is None or isinstance(value, date):
        return value.date() if isinstance(value, datetime) else value
    if isinstance(value, str):
        return date.fromisoformat(value)
    if isinstance(value, Mapping):
        return {b: coerce_as_of(d) for b, d in value.items()}  # type: ignore[misc]
    raise TypeError(f"as_of must be a date, an ISO date or a mapping, not {value!r}")


def coerce_known_at(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise TypeError(f"known_at must be a datetime or ISO string, not {value!r}")
