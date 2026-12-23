"""Mount Studio on a FastAPI app: the JSON API plus the prebuilt console.

    from recensio.studio import mount_studio
    mount_studio(app, ledger, prefix="/studio", reports_dir="reports")

The console is a static export shipped inside the package (`static/`), built
with a placeholder base path that is replaced by the mount prefix as files
are served, so one build works under any prefix. `{prefix}/config.json`
tells the console where the API is.
"""

import mimetypes
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse, Response

from recensio.ledger import Ledger
from recensio.studio.api import (
    DEFAULT_ATTENTION,
    Roles,
    ScopeResolver,
    StudioSettings,
    build_studio_router,
    default_presets,
)

STATIC = Path(__file__).parent / "static"
PLACEHOLDER = b"/__recensio_studio__"
TEXT_TYPES = (".html", ".js", ".css", ".json", ".txt", ".map", ".webmanifest")

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Recensio Studio</title>
<body style="font:14px system-ui;margin:3rem;max-width:40rem">
<h1 style="font-size:18px">Studio's console is not built</h1>
<p>The API is running under <code>{prefix}/api</code>. To build the console from
a source checkout:</p>
<pre>cd studio-ui && bun install && bun run build:package</pre>
<p>Installed packages ship it prebuilt.</p></body>"""


def store_kind(ledger: Ledger) -> str:
    """A label for the store, never its URL."""
    engine = getattr(ledger.store, "engine", None)
    if engine is not None:
        return getattr(getattr(engine, "dialect", None), "name", "sql")
    name = type(ledger.store).__name__
    return "memory" if name == "MemoryStore" else name


class _Static:
    """Serve the exported console with the base path filled in, SPA-style."""

    def __init__(self, root: Path, prefix: str) -> None:
        self.root = root.resolve()
        self.prefix = prefix
        self._cache: dict[str, tuple[bytes, str]] = {}

    def _file(self, rel: str) -> Path | None:
        rel = rel.lstrip("/")
        candidates = (
            [rel + "index.html"] if rel == "" or rel.endswith("/") else [rel]
        ) + ([rel.rstrip("/") + "/index.html", rel + ".html"] if rel else [])
        for c in candidates:
            p = (self.root / c).resolve()
            if p.is_file() and (p == self.root or self.root in p.parents):
                return p
        return None

    def response(self, rel: str) -> Response:
        if not (self.root / "index.html").is_file():
            return Response(
                NOT_BUILT.format(prefix=self.prefix), media_type="text/html"
            )
        p = self._file(rel)
        asset = "." in rel.rsplit("/", 1)[-1]
        if p is None:
            if asset:
                raise HTTPException(404, "not found")
            p = self.root / "index.html"  # client-side routes fall back to the shell
        key = str(p)
        cached = self._cache.get(key)
        if cached is None:
            body = p.read_bytes()
            if p.suffix in TEXT_TYPES:
                body = body.replace(PLACEHOLDER, self.prefix.encode())
            media = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if p.suffix == ".txt":
                media = "text/plain; charset=utf-8"
            cached = (body, media)
            self._cache[key] = cached
        immutable = "/_next/static/" in f"/{rel}"
        headers = {
            "Cache-Control": (
                "public, max-age=31536000, immutable" if immutable else "no-cache"
            ),
            "X-Content-Type-Options": "nosniff",
        }
        return Response(cached[0], media_type=cached[1], headers=headers)


def mount_studio(
    app: FastAPI,
    ledger: Ledger,
    prefix: str = "/studio",
    reports_dir: str | Path | None = None,
    read_only: bool = True,
    *,
    auth_dependency: Callable[..., Any] | None = None,
    scope_resolver: ScopeResolver | None = None,
    roles: Roles | None = None,
    attention: str = DEFAULT_ATTENTION,
    embedder: Any = None,
    index: Any = None,
    edge_sink: Any = None,
    demo: bool = False,
    title: str = "Recensio Studio",
    static_dir: str | Path | None = None,
) -> StudioSettings:
    """Serve Studio's API at `{prefix}/api` and its console at `{prefix}/`.

    - `read_only` (default): no write actions at all. With `read_only=False`,
      publishing a draft and withdrawing a version are allowed for principals
      whose role is "editor".
    - `auth_dependency`: a FastAPI dependency that returns the principal (and
      raises 401 for anyone signed out). It guards every API route.
    - `scope_resolver(principal, requested_scope)`: the scope the principal
      may see for a request (sync or async); raise `HTTPException(403)` to
      refuse. Default: the requested scope.
    - `roles(principal)`: "viewer" or "editor" (sync or async). Default:
      "editor" when writes are on, else "viewer".
    - `attention`: a regular expression over version notes, sources and
      text that flags a document as needing attention.
    - `embedder`, `index`: for the dense channel (default: hashing, in memory).
    - `edge_sink`: a `SqlEdgeSink` whose table the graph explorer can read.
    - `demo`: always read-only, and golden queries are not saved.

    Returns the settings object (mutable, for tests and hosts).
    """
    prefix = "/" + prefix.strip("/") if prefix.strip("/") else ""
    settings = StudioSettings(
        read_only=read_only or demo,
        reports_dir=Path(reports_dir) if reports_dir else None,
        attention=attention,
        presets=default_presets(embedder, index),
        edge_sink=edge_sink,
        demo=demo,
        store_kind=store_kind(ledger),
        title=title,
        dense_note=(
            f"{getattr(embedder, 'name', 'hashing')} embedder"
            + (f" over {type(index).__name__}" if index is not None else ", in memory")
        ),
        auth_dependency=auth_dependency,
        scope_resolver=scope_resolver,
        roles=roles,
    )
    app.include_router(
        build_studio_router(ledger, settings),
        prefix=f"{prefix}/api",
        tags=["Recensio Studio"],
    )
    static = _Static(Path(static_dir) if static_dir else STATIC, prefix)

    @app.get(f"{prefix}/config.json", include_in_schema=False)
    async def studio_config() -> JSONResponse:
        return JSONResponse(
            {"apiBase": f"{prefix}/api", "basePath": prefix, "title": title},
            headers={"Cache-Control": "no-cache"},
        )

    if prefix:

        @app.get(prefix, include_in_schema=False)
        async def studio_root() -> RedirectResponse:
            return RedirectResponse(f"{prefix}/")

    @app.get(prefix + "/{path:path}", include_in_schema=False)
    async def studio_static(path: str) -> Response:
        if path.startswith("api/") or path == "api":
            raise HTTPException(404, "not found")
        return static.response(path)

    return settings


__all__ = ["mount_studio", "store_kind"]
