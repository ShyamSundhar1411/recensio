"""Notion pages and databases as a source.

    NotionConnector(token, pages=["<page id>"], databases=["<database id>"])

Each page is an item: its id the external id, its `last_edited_time` the
revision and modified date. A database contributes every page in it.
`effective_property`, the name of a date property, gives the date a page's
content takes effect (`EffectiveFrom.FIELD`, the default). Other properties
are kept in the version's metadata (typed slots come with Phase 2).

Each top-level block is one piece, keyed by its block id, so an edited
paragraph is recorded as an edit of the same unit; nested blocks (toggles,
list children) are rendered into their parent's piece, indented. Archived
or trashed pages are reported as deleted.

A full sync (no cursor) lists everything and is complete, so a page that
is gone was deleted. The cursor is the latest `last_edited_time` seen; an
incremental sync asks databases only for pages edited since and re-reads
the listed pages.

Standard library only: requests go through `urllib` (Notion has no official
Python client). Pass `client`, any object with `async request(method, path,
body=None) -> dict`, to use your own. The token is held by the client and
never logged.
"""

import asyncio
import json
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Protocol, Sequence

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem

__all__ = ["NotionClient", "NotionConnector", "NotionError", "NotionHTTP"]

API = "https://api.notion.com/v1"
VERSION = "2022-06-28"


class NotionError(RuntimeError):
    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(f"Notion {status}: {message}" if status else message)
        self.status = status


class NotionClient(Protocol):
    async def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        ...


class NotionHTTP:
    """Notion's REST API over `urllib`."""

    def __init__(self, token: str, *, timeout: float = 30.0) -> None:
        self._token = token
        self.timeout = timeout

    def __repr__(self) -> str:
        return "NotionHTTP(token=***)"

    async def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            data = json.dumps(body).encode() if body is not None else None
            req = urllib.request.Request(
                API + path,
                data=data,
                method=method,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Notion-Version": VERSION,
                    "Content-Type": "application/json",
                },
            )
            try:
                # a fixed https:// base: never a file or other scheme
                with urllib.request.urlopen(
                    req, timeout=self.timeout
                ) as r:  # nosec B310
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                try:
                    message = json.loads(e.read()).get("message", "")
                except ValueError:
                    message = ""
                raise NotionError(e.code, message or str(e.reason)) from None
            except (urllib.error.URLError, TimeoutError) as e:
                raise NotionError(None, str(getattr(e, "reason", e))) from None

        return await asyncio.to_thread(call)


class NotionConnector(SourceConnector):
    system = "notion"
    concurrency = 3  # Notion allows about three requests a second

    def __init__(
        self,
        token: str | None = None,
        *,
        pages: Sequence[str] = (),
        databases: Sequence[str] = (),
        effective_property: str | None = None,
        name: str = "notion",
        client: NotionClient | None = None,
    ) -> None:
        if client is None and not token:
            raise ValueError("give a token or a client")
        self.client: NotionClient = client or NotionHTTP(token or "")
        self.pages = [_norm(p) for p in pages]
        self.databases = list(databases)
        self.effective_property = effective_property
        self.name = name

    def retryable(self, exc: BaseException) -> bool:
        if isinstance(exc, NotionError):
            return exc.status is None or exc.status == 429 or exc.status >= 500
        return super().retryable(exc)

    async def ping(self) -> None:
        await self.client.request("GET", "/users/me")

    # -- listing ------------------------------------------------------------------

    async def _list(self, cursor: str | None) -> Listing:
        found: dict[str, dict[str, Any]] = {}
        for page_id in self.pages:
            found[page_id] = await self.client.request("GET", f"/pages/{page_id}")
        for db in self.databases:
            body: dict[str, Any] = {"page_size": 100}
            if cursor:
                body["filter"] = {
                    "timestamp": "last_edited_time",
                    "last_edited_time": {"after": cursor},
                }
            while True:
                out = await self.client.request("POST", f"/databases/{db}/query", body)
                for page in out.get("results", []):
                    found[page["id"]] = page
                if not out.get("has_more"):
                    break
                body["start_cursor"] = out["next_cursor"]
        items, deleted = [], []
        latest = cursor
        for page in found.values():
            edited = page["last_edited_time"]
            if cursor and edited <= cursor and _norm(page["id"]) not in self.pages:
                continue
            item = self._item(page)
            if page.get("archived") or page.get("in_trash"):
                deleted.append(item)
            else:
                items.append(item)
            latest = max(latest or edited, edited)
        return Listing(
            items=items, deleted=deleted, cursor=latest, complete=cursor is None
        )

    def _item(self, page: dict[str, Any]) -> SourceItem:
        edited = datetime.fromisoformat(page["last_edited_time"].replace("Z", "+00:00"))
        return SourceItem(
            external_id=page["id"],
            revision=page["last_edited_time"],
            title=_title(page) or page["id"],
            url=page.get("url", ""),
            modified_at=edited,
            metadata={"properties": page.get("properties", {})},
        )

    # -- content ------------------------------------------------------------------

    async def _fetch(self, item: SourceItem) -> SourceContent:
        blocks = await self._children(item.external_id)
        pieces = []
        for block in blocks:
            text = await self._render(block, 0)
            if text.strip():
                pieces.append((text, block["id"]))
        if not pieces:
            pieces = [("", item.external_id)]
        props = item.metadata.get("properties", {})
        return SourceContent(
            pieces=pieces,
            effective_from=self._effective(props),
            metadata={"properties": {k: _plain(v) for k, v in props.items()}},
        )

    async def _children(self, block_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        path = f"/blocks/{block_id}/children?page_size=100"
        cursor = None
        while True:
            page = await self.client.request(
                "GET", path + (f"&start_cursor={cursor}" if cursor else "")
            )
            out += page.get("results", [])
            if not page.get("has_more"):
                return out
            cursor = page["next_cursor"]

    async def _render(self, block: dict[str, Any], depth: int) -> str:
        kind = block.get("type", "")
        data = block.get(kind, {}) if isinstance(block.get(kind), dict) else {}
        text = _rich(data.get("rich_text", []))
        if kind.startswith("heading_"):
            text = "#" * int(kind[-1]) + " " + text
        elif kind == "bulleted_list_item":
            text = "- " + text
        elif kind == "numbered_list_item":
            text = "1. " + text
        elif kind == "to_do":
            text = ("[x] " if data.get("checked") else "[ ] ") + text
        elif kind == "quote":
            text = "> " + text
        elif kind == "code":
            text = f"```{data.get('language', '')}\n{text}\n```"
        elif kind == "divider":
            text = "---"
        elif kind == "child_page":
            text = data.get("title", "")
        elif kind == "table_row":
            text = " | ".join(_rich(cell) for cell in data.get("cells", []))
        lines = ["  " * depth + text] if text else []
        if block.get("has_children") and kind != "child_page":
            for child in await self._children(block["id"]):
                rendered = await self._render(child, depth + 1)
                if rendered:
                    lines.append(rendered)
        return "\n".join(lines)

    def _effective(self, props: dict[str, Any]):
        if not self.effective_property:
            return None
        prop = props.get(self.effective_property) or {}
        start = (prop.get("date") or {}).get("start")
        return datetime.fromisoformat(start[:10]).date() if start else None


def _norm(page_id: str) -> str:
    """Notion ids with or without dashes, as Notion returns them."""
    raw = page_id.replace("-", "").lower()
    if len(raw) != 32:
        return page_id
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


def _rich(parts: list[dict[str, Any]]) -> str:
    return "".join(p.get("plain_text", "") for p in parts)


def _title(page: dict[str, Any]) -> str:
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return _rich(prop.get("title", []))
    return ""


def _plain(prop: dict[str, Any]) -> Any:
    """A property's value as plain JSON: text, a number, a date, names."""
    kind = prop.get("type")
    value = prop.get(kind) if kind else None
    if kind in ("title", "rich_text"):
        return _rich(value or [])
    if kind in ("select", "status"):
        return (value or {}).get("name")
    if kind == "multi_select":
        return [v.get("name") for v in value or []]
    if kind == "date":
        return (value or {}).get("start")
    if kind == "people":
        return [v.get("name") for v in value or []]
    if kind in ("number", "checkbox", "url", "email", "phone_number"):
        return value
    return None
