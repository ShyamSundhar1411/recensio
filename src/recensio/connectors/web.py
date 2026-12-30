"""Web pages as a source: terms, SLAs, pricing and policy pages.

    WebConnector(["https://example.com/terms", "https://example.com/pricing"])

Each URL is an item. A listing fetches every page and extracts its text
(`<script>`, `<style>` and similar dropped; `<main>` or `<article>` only,
when the page has one and `main_only` is set), and the sha256 of that text
is the revision. So a change of markup, ads or tracking ids records
nothing; a change of wording records a version. Every listing is complete:
a page that answers 404 or 410 was deleted. Other failures fail that page
only.

`http` and `https` only. Standard library only (`urllib`, `html.parser`):
pass `fetch` to use your own HTTP client (an async callable from a URL to
`(status, headers, body bytes)`).
"""

import asyncio
import hashlib
import re
import urllib.error
import urllib.request
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Awaitable, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem

__all__ = ["WebConnector", "WebError", "html_text"]

Fetch = Callable[[str], Awaitable[tuple[int, Mapping[str, str], bytes]]]

_SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe", "form"}
_BLOCK = {
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table", "td", "th",
    "tr", "ul",
}  # fmt: skip
_GONE = {404, 410}


class WebError(RuntimeError):
    def __init__(self, url: str, status: int | None, message: str) -> None:
        super().__init__(f"{url}: {message}")
        self.url = url
        self.status = status


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.title: list[str] = []
        self.in_title = False
        self.parts: list[str] = []
        self.main: list[str] | None = None
        self.main_depth = 0

    def _out(self) -> list[str]:
        return self.main if self.main_depth and self.main is not None else self.parts

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self.in_title = True
        if tag in _SKIP:
            self.skip += 1
        if tag in ("main", "article"):
            if self.main is None:
                self.main = []
            self.main_depth += 1
        if tag in _BLOCK:
            self._out().append("\n")
            if tag == "li":
                self._out().append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in _SKIP and self.skip:
            self.skip -= 1
        if tag in _BLOCK:
            self._out().append("\n")
        if tag in ("main", "article") and self.main_depth:
            self.main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        if self.skip:
            return
        self._out().append(data)


def _tidy(parts: list[str]) -> str:
    lines = [
        re.sub(r"[ \t\r\f\v]+", " ", line).strip()
        for line in "".join(parts).split("\n")
    ]
    paragraphs, current = [], []
    for line in lines:
        if line:
            current.append(line)
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(p for p in paragraphs if p != "-")


def html_text(html: str, main_only: bool = True) -> tuple[str, str]:
    """(title, text) of an HTML page: one paragraph per block, `- ` before list items."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    title = " ".join("".join(parser.title).split())
    if main_only and parser.main:
        return title, _tidy(parser.main)
    return title, _tidy(parser.parts + (parser.main or []))


class WebConnector(SourceConnector):
    system = "http"

    def __init__(
        self,
        urls: Sequence[str],
        *,
        name: str = "web",
        main_only: bool = True,
        timeout: float = 30.0,
        max_bytes: int = 5_000_000,
        user_agent: str = "recensio",
        fetch: Fetch | None = None,
    ) -> None:
        for url in urls:
            if urlsplit(url).scheme not in ("http", "https"):
                raise ValueError(f"only http and https URLs: {url!r}")
        self.urls = list(dict.fromkeys(urls))
        self.name = name
        self.main_only = main_only
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self._get = fetch or self._urllib
        self._pages: dict[tuple[str, str], SourceContent] = {}

    def retryable(self, exc: BaseException) -> bool:
        if isinstance(exc, WebError):
            return exc.status is None or exc.status == 429 or exc.status >= 500
        return super().retryable(exc)

    async def ping(self) -> None:
        if self.urls:
            await self._page(self.urls[0])

    async def _list(self, cursor: str | None) -> Listing:
        gate = asyncio.Semaphore(max(1, self.concurrency))

        async def one(url: str):
            async with gate:
                try:
                    return await self._page(url)
                except Exception as exc:  # noqa: BLE001 - per page, below
                    return exc

        pages = await asyncio.gather(*(one(u) for u in self.urls))
        items, deleted = [], []
        self._pages = {}
        for url, page in zip(self.urls, pages):
            if isinstance(page, WebError) and page.status in _GONE:
                deleted.append(SourceItem(external_id=url, revision=""))
                continue
            if isinstance(page, BaseException):
                # unknown this time: listed with no revision, so fetch fails it
                items.append(SourceItem(external_id=url, revision=f"error:{page}"))
                self._pages[(url, items[-1].revision)] = page  # type: ignore[assignment]
                continue
            item, content = page
            items.append(item)
            self._pages[(url, item.revision)] = content
        # a page missing from the list was dropped by the caller, not deleted
        return Listing(items=items, deleted=deleted, complete=False)

    async def _fetch(self, item: SourceItem) -> SourceContent:
        page = self._pages.get((item.external_id, item.revision))
        if page is None:
            _, page = await self._page(item.external_id)
        if isinstance(page, BaseException):
            raise page
        return page

    async def _page(self, url: str) -> tuple[SourceItem, SourceContent]:
        status, headers, body = await self._get(url)
        if status >= 400:
            raise WebError(url, status, f"HTTP {status}")
        kind = _header(headers, "content-type") or "text/html"
        charset = re.search(r"charset=([\w-]+)", kind)
        text = body.decode(charset.group(1) if charset else "utf-8", errors="replace")
        if "html" in kind:
            title, text = html_text(text, self.main_only)
        elif kind.startswith("text/"):
            title = ""
        else:
            raise WebError(url, status, f"not text: {kind}")
        modified = _header(headers, "last-modified")
        when: datetime | None = None
        if modified:
            try:
                when = parsedate_to_datetime(modified)
            except (TypeError, ValueError):
                when = None
        item = SourceItem(
            external_id=url,
            revision=hashlib.sha256(text.encode()).hexdigest(),
            title=title or url,
            url=url,
            modified_at=when,
            metadata={"status": status},
        )
        return item, SourceContent(text=text, metadata={"url": url})

    async def _urllib(self, url: str) -> tuple[int, Mapping[str, str], bytes]:
        def get() -> tuple[int, Mapping[str, str], bytes]:
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            try:
                # the scheme was checked in __init__: http or https only
                with urllib.request.urlopen(
                    req, timeout=self.timeout
                ) as r:  # nosec B310
                    body = r.read(self.max_bytes + 1)
                    if len(body) > self.max_bytes:
                        raise WebError(url, r.status, f"over {self.max_bytes} bytes")
                    return r.status, dict(r.headers.items()), body
            except urllib.error.HTTPError as e:
                return e.code, dict(e.headers.items()), b""
            except (urllib.error.URLError, TimeoutError) as e:
                raise WebError(url, None, str(getattr(e, "reason", e))) from e

        return await asyncio.to_thread(get)


def _header(headers: Mapping[str, str], name: str) -> str | None:
    for k, v in headers.items():
        if k.lower() == name:
            return v
    return None
