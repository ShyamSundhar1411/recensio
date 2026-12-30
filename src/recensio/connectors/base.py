"""The base class every source connector is built on.

A connector lists the items a source holds and fetches one item's content;
everything else lives here or in the sync engine (`recensio.connectors.sync`).
Subclass `SourceConnector` and implement two methods:

    async def _list(self, cursor: str | None) -> Listing
    async def _fetch(self, item: SourceItem) -> SourceContent

and set `name` (the default key prefix and `Version.source`) and `system`
(its `source.system` on spans). The base class gives every connector the
public `list` and `fetch`, retries with exponential backoff on the errors
`retryable(exc)` accepts, a limit on concurrent fetches (`concurrency`), and
a `recensio.source.<operation>` span and debug log record per call, with ids
and counts, never content.

A connector takes a client or a path from the caller. Recensio never reads
credentials from the environment and never stores them.
"""

# `SourceConnector.list` shadows the builtin in the class body: annotations
# are kept as strings so `list[...]` there still means the builtin.
from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Awaitable, Callable, Sequence, TypeVar

from recensio import tracing
from recensio.adapters.base import Connection
from recensio.clock import Timer
from recensio.logging import log_extra
from recensio.telemetry import SpanKind

__all__ = ["Listing", "SourceConnector", "SourceContent", "SourceItem"]

logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass(frozen=True)
class SourceItem:
    """One item a source lists: a file, a page, an object.

    `external_id` is stable across renames where the source has such an id,
    a path where it does not. `revision` is anything that changes when the
    content changes (an etag, a content hash, a commit sha)."""

    external_id: str
    revision: str
    title: str = ""
    url: str = ""
    modified_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceContent:
    """An item's content: `text`, or `pieces` (text and key pairs, kept as the
    source's own units). `effective_from` is a date the source states (front
    matter, a property); None leaves it to the sync policy. `author` and
    `note`, when the source records who changed it and why (a commit's
    author and subject), become the version's; None leaves the policy's."""

    text: str | None = None
    pieces: Sequence[Any] | None = None
    effective_from: date | None = None
    author: str | None = None
    note: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (self.text is None) == (self.pieces is None):
            raise ValueError("give exactly one of text and pieces")


@dataclass
class Listing:
    """What one call to `list` returns.

    `complete`: the items are everything the source holds, so an item that
    is missing was deleted. An incremental listing is not complete.
    `cursor`: an opaque token to pass to the next `list` (None: start over).
    `more`: another listing follows straight away (a source read in pages,
    or a history read one revision at a time); the sync engine applies this
    one and asks again with `cursor`."""

    items: list[SourceItem]
    cursor: str | None = None
    complete: bool = True
    more: bool = False
    deleted: list[str] = field(default_factory=list)  # external ids


class SourceConnector(Connection):
    """A source of documents: list and fetch, with retries and spans."""

    name: str = "source"
    system: str = "source"
    retries: int = 2  # attempts after the first, on retryable errors
    backoff: float = 0.5  # seconds before the first retry, doubled each time
    concurrency: int = 8  # fetches in flight at once

    @abstractmethod
    async def _list(self, cursor: str | None) -> Listing:
        """The items, from `cursor` (None: from the start)."""

    @abstractmethod
    async def _fetch(self, item: SourceItem) -> SourceContent:
        """One item's content, at the item's revision."""

    def retryable(self, exc: BaseException) -> bool:
        """Whether a failed call is worth retrying (a timeout, a 429, a 5xx).
        Default: connection and timeout errors."""
        return isinstance(exc, (ConnectionError, TimeoutError))

    async def ping(self) -> None:
        await self._list(None)

    async def list(self, cursor: str | None = None) -> Listing:
        return await self._run(
            "list",
            lambda: self._list(cursor),
            attrs={"incremental": cursor is not None},
            counts=lambda out: {
                "items": len(out.items),
                "complete": out.complete,
                "more": out.more,
            },
        )

    async def fetch(self, item: SourceItem) -> SourceContent:
        return await self._run(
            "fetch",
            lambda: self._fetch(item),
            attrs={"source.item": item.external_id, "source.revision": item.revision},
        )

    async def fetch_all(
        self, items: Sequence[SourceItem]
    ) -> list[SourceContent | BaseException]:
        """Fetch several items, at most `concurrency` at once. A failure is
        returned in the item's place, not raised."""
        gate = asyncio.Semaphore(max(1, self.concurrency))

        async def one(item: SourceItem) -> SourceContent | BaseException:
            async with gate:
                try:
                    return await self.fetch(item)
                except Exception as exc:  # noqa: BLE001 - reported per item
                    return exc

        return list(await asyncio.gather(*(one(i) for i in items)))

    async def _run(
        self,
        op: str,
        call: Callable[[], Awaitable[T]],
        attrs: dict[str, Any] | None = None,
        counts: Callable[[T], dict[str, Any]] | None = None,
    ) -> T:
        tel = tracing.active()
        timer = Timer.started()
        base = {"source.system": self.system, "source.name": self.name, **(attrs or {})}
        attempt = 0
        with tel.span(f"recensio.source.{op}", SpanKind.SOURCE, base) as s:
            while True:
                try:
                    out = await call()
                    break
                except Exception as exc:
                    if attempt >= self.retries or not self.retryable(exc):
                        raise
                    wait = self.backoff * 2**attempt
                    attempt += 1
                    logger.debug(
                        "source call retried",
                        extra=log_extra(
                            connector=self.name,
                            operation=op,
                            attempt=attempt,
                            error_type=type(exc).__name__,
                            wait_s=wait,
                        ),
                    )
                    await asyncio.sleep(wait)
            if s is not None:
                extra = {"retries": attempt, **(counts(out) if counts else {})}
                tel.set_attrs(s, extra)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "source call",
                extra=log_extra(
                    connector=self.name,
                    operation=op,
                    retries=attempt or None,
                    duration_ms=round(timer.ms, 3),
                ),
            )
        return out
