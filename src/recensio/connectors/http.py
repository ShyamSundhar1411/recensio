"""A small HTTP client over `http.client`, for the connectors that need one.

`http.client` speaks only HTTP and HTTPS, so no URL can make it read a local
file. Redirects are followed by hand, to `http` or `https` only, at most
`redirects` times; bodies are cut off at `max_bytes`. Blocking: call it in a
thread (`asyncio.to_thread`).
"""

import http.client
from typing import Mapping
from urllib.parse import urljoin, urlsplit

__all__ = ["HTTPFailure", "request"]

_REDIRECTS = {301, 302, 303, 307, 308}


class HTTPFailure(RuntimeError):
    """No response at all: a refused connection, a timeout, a bad redirect."""


def request(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 30.0,
    max_bytes: int = 5_000_000,
    redirects: int = 5,
) -> tuple[int, dict[str, str], bytes]:
    """(status, headers, body) for `url`; an HTTP error status is returned, not raised."""
    for _ in range(redirects + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise HTTPFailure(f"only http and https URLs: {url!r}")
        conn_type = (
            http.client.HTTPSConnection
            if parts.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_type(parts.hostname, parts.port, timeout=timeout)
        target = parts.path or "/"
        if parts.query:
            target += "?" + parts.query
        try:
            conn.request(method, target, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            got = dict(resp.getheaders())
            if resp.status in _REDIRECTS and "location" in {k.lower() for k in got}:
                location = next(v for k, v in got.items() if k.lower() == "location")
                url = urljoin(url, location)
                if resp.status == 303:
                    method, body = "GET", None
                continue
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise HTTPFailure(f"{url}: over {max_bytes} bytes")
            return resp.status, got, data
        except (OSError, http.client.HTTPException) as exc:
            raise HTTPFailure(f"{url}: {exc}") from exc
        finally:
            conn.close()
    raise HTTPFailure(f"{url}: more than {redirects} redirects")
