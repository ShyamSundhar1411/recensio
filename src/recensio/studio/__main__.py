"""`python -m recensio.studio`: open a ledger over an existing store and serve Studio.

    python -m recensio.studio --demo
    python -m recensio.studio --store sqlite:///kb.sqlite --prefix rc_ --reports reports/
    python -m recensio.studio --store sqlite:///kb.sqlite --write

Read-only by default: a SQLite store is opened with a read-only connection,
and no table is created. Binds to 127.0.0.1. On any other host it refuses
to start unless `--read-only` is given explicitly or `--auth module:dependency`
guards it, and it never serves writes there without `--auth`.
"""

import argparse
import asyncio
import importlib
import ipaddress
import os
import sys
from pathlib import Path
from typing import Any

from recensio.studio.api import DEFAULT_ATTENTION

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def say(message: str) -> None:
    """A line on stderr: the console's own messages stay out of stdout."""
    sys.stderr.write(message + "\n")


def is_loopback(host: str) -> bool:
    if host in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load(spec: str) -> Any:
    module, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit(f"expected module:attribute, got {spec!r}")
    obj: Any = importlib.import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def read_only_url(url: str) -> str:
    """The async URL; a SQLite file is opened read-only (no journal writes)."""
    from recensio.mcp.__main__ import store_url

    url = store_url(url)
    head = "sqlite+aiosqlite:///"
    if url.startswith(head) and "mode=" not in url:
        path = url[len(head) :]
        if path and path != ":memory:":
            sep = "&" if "?" in path else "?"
            return f"{head}file:{path}{sep}mode=ro&uri=true"
    return url


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m recensio.studio",
        description="Recensio Studio: a console to see a knowledge base and improve retrieval",
    )
    src = p.add_mutually_exclusive_group()
    src.add_argument(
        "--store",
        default=os.environ.get("RECENSIO_STORE"),
        help="SQLAlchemy URL, e.g. sqlite:///kb.sqlite (env RECENSIO_STORE)",
    )
    src.add_argument(
        "--demo", action="store_true", help="Serve a built-in demo store (read-only)"
    )
    p.add_argument("--prefix", default="rc_", help="Table prefix of the store (rc_)")
    p.add_argument(
        "--chroma", help="Path of a persistent Chroma directory (dense channel)"
    )
    p.add_argument("--collection", help="Chroma collection name (with --chroma)")
    p.add_argument(
        "--embedder",
        help="module:factory returning the embedder the index was filled with",
    )
    p.add_argument(
        "--extractor",
        help="module:attribute, an entity extractor (or a factory returning one)",
    )
    p.add_argument("--reports", help="Folder of eval reports (*.json) and golden.jsonl")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--mount", default="/studio", help="URL prefix (default /studio)")
    p.add_argument(
        "--write",
        action="store_true",
        help="Enable publish and withdraw (opens the store read-write)",
    )
    p.add_argument(
        "--read-only",
        action="store_true",
        help="Explicitly read-only (the default; required on a non-loopback host "
        "without --auth)",
    )
    p.add_argument(
        "--auth",
        help="module:dependency, a FastAPI dependency returning the principal; the "
        "module may also define scope_resolver(principal, scope) and roles(principal)",
    )
    p.add_argument(
        "--attention",
        default=DEFAULT_ATTENTION,
        help=f"Regex that flags a document as needing attention ({DEFAULT_ATTENTION!r})",
    )
    p.add_argument("--title", default="Recensio Studio")
    return p.parse_args(argv)


def check_exposure(args: argparse.Namespace) -> str | None:
    """None when it is safe to start; otherwise why not."""
    if args.write and args.read_only:
        return "--write and --read-only contradict each other"
    if args.demo and args.write:
        return "--demo is always read-only; drop --write"
    if is_loopback(args.host):
        return None
    if args.write and not args.auth:
        return (
            f"refusing to serve writes on {args.host} without --auth: anyone who "
            "can reach it could publish or withdraw versions"
        )
    if not (args.read_only or args.demo or args.auth):
        return (
            f"refusing to bind {args.host} without --auth: pass --read-only to serve "
            "this store read-only to anyone who can reach it, or --auth "
            "module:dependency to require sign-in"
        )
    return None


async def open_store(args: argparse.Namespace):
    """(ledger, edge_sink or None) over an existing SQL store."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.ext.asyncio import create_async_engine

    from recensio.ledger import Ledger
    from recensio.mcp.__main__ import store_url
    from recensio.store.edges import SqlEdgeSink
    from recensio.store.sqlalchemy import SqlAlchemyStore

    url = store_url(args.store) if args.write else read_only_url(args.store)
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda c: sa_inspect(c).get_table_names())
    if f"{args.prefix}documents" not in tables:
        found = sorted(
            t[: -len("documents")]
            for t in tables
            if t.endswith("documents") and t[: -len("documents")] + "versions" in tables
        )
        hint = f" Found prefixes: {', '.join(found)}" if found else ""
        raise SystemExit(f"no {args.prefix}documents table in that store.{hint}")
    store = SqlAlchemyStore(engine, prefix=args.prefix)
    kwargs: dict[str, Any] = {}
    if args.extractor:
        ext = load(args.extractor)
        usable = hasattr(ext, "extract") and not isinstance(ext, type)
        kwargs["extractor"] = ext if usable else ext()
    ledger = Ledger(store, **kwargs)
    edges = (
        SqlEdgeSink(engine, prefix=args.prefix)
        if f"{args.prefix}edges" in tables
        else None
    )
    return ledger, edges


def dense(args: argparse.Namespace) -> tuple[Any, Any]:
    embedder = load(args.embedder)() if args.embedder else None
    if not args.chroma:
        return embedder, None
    if not args.collection:
        raise SystemExit("--chroma needs --collection")
    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as e:
        raise SystemExit(
            "--chroma needs the chroma extra: pip install 'recensio[chroma]'"
        ) from e
    from recensio.adapters.chroma import ChromaIndex

    client = chromadb.PersistentClient(
        path=args.chroma, settings=Settings(anonymized_telemetry=False)
    )
    collection = client.get_collection(args.collection)
    filled_by = (collection.metadata or {}).get("embedder")
    if filled_by and embedder is not None and filled_by != embedder.name:
        say(
            f"warning: the collection was filled by {filled_by!r}, queries use "
            f"{embedder.name!r}",
        )
    return embedder, ChromaIndex(collection)


async def serve(args: argparse.Namespace) -> None:
    import uvicorn
    from fastapi import FastAPI

    from recensio.studio.app import mount_studio

    if args.demo:
        from recensio.studio.demo import build_demo

        ledger, edges = await build_demo(), None
    else:
        if not args.store:
            raise SystemExit("give --store URL (or --demo)")
        ledger, edges = await open_store(args)
    embedder, index = dense(args)
    auth = scope_resolver = roles = None
    if args.auth:
        auth = load(args.auth)
        module = importlib.import_module(args.auth.partition(":")[0])
        scope_resolver = getattr(module, "scope_resolver", None)
        roles = getattr(module, "roles", None)
    app = FastAPI(title=args.title, docs_url=None, redoc_url=None, openapi_url=None)
    mount_studio(
        app,
        ledger,
        prefix=args.mount,
        reports_dir=Path(args.reports) if args.reports else None,
        read_only=not args.write,
        auth_dependency=auth,
        scope_resolver=scope_resolver,
        roles=roles,
        attention=args.attention,
        embedder=embedder,
        index=index,
        edge_sink=edges,
        demo=args.demo,
        title=args.title,
    )
    mount = "/" + args.mount.strip("/") if args.mount.strip("/") else ""
    if mount:

        @app.get("/", include_in_schema=False)
        async def root():
            from fastapi.responses import RedirectResponse

            return RedirectResponse(f"{mount}/")

    mode = "read-write" if args.write else "read-only"
    shown = f"[{args.host}]" if ":" in args.host else args.host
    say(
        f"Recensio Studio ({mode}) on http://{shown}:{args.port}{mount}/",
    )
    if not is_loopback(args.host):
        say(
            f"warning: listening on {args.host}, not loopback"
            + (
                ""
                if args.auth
                else ", without sign-in: anyone who can reach it can read the store"
            ),
        )
    config = uvicorn.Config(app, host=args.host, port=args.port, log_level="warning")
    await uvicorn.Server(config).serve()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    problem = check_exposure(args)
    if problem:
        say(f"recensio.studio: {problem}")
        return 2
    asyncio.run(serve(args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
