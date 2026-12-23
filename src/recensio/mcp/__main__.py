"""Run a Recensio MCP server over stdio, for local MCP clients.

    python -m recensio.mcp --store sqlite:///kb.sqlite
    python -m recensio.mcp --store sqlite:///kb.sqlite --write --scope team-a

`--store` takes a SQLAlchemy URL (`sqlite:///path` is mapped to the async
`sqlite+aiosqlite` driver; needs the `sqlalchemy` extra) or `memory` for an
empty in-memory ledger. Tables are created if missing. Logs go to stderr;
stdout carries the protocol.
"""

import argparse
import asyncio
import os

from recensio.ledger import Ledger
from recensio.store import MemoryStore


def store_url(url: str) -> str:
    for sync, aio in (
        ("sqlite://", "sqlite+aiosqlite://"),
        ("postgresql://", "postgresql+asyncpg://"),
        ("postgres://", "postgresql+asyncpg://"),
    ):
        if url.startswith(sync):
            return aio + url[len(sync) :]
    return url


async def open_ledger(url: str) -> Ledger:
    if url in ("memory", "memory://"):
        return Ledger(MemoryStore())
    from recensio.store import SqlAlchemyStore

    store = SqlAlchemyStore(store_url(url))
    await store.create_all()
    return Ledger(store)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m recensio.mcp", description="Recensio MCP server (stdio)"
    )
    p.add_argument(
        "--store",
        default=os.environ.get("RECENSIO_STORE", "memory"),
        help="SQLAlchemy URL, e.g. sqlite:///kb.sqlite, or 'memory' (env RECENSIO_STORE)",
    )
    p.add_argument("--name", default="recensio", help="Server name shown to clients")
    p.add_argument(
        "--write",
        action="store_true",
        help="Also expose the write tools (ingest, publish_ops, withdraw)",
    )
    p.add_argument(
        "--scope", default=None, help="Pin every call to this scope (tenant, team)"
    )
    p.add_argument(
        "--key-env",
        default=None,
        metavar="VAR",
        help="Sign evidence bundles with the key in this environment variable",
    )
    return p.parse_args(argv)


async def serve(args: argparse.Namespace) -> None:
    from recensio.mcp.server import build_server

    # One event loop for the store and the server: async database drivers
    # bind their connections to the loop that opened them.
    ledger = await open_ledger(args.store)
    fixed = args.scope
    key = os.environ.get(args.key_env) if args.key_env else None
    server = build_server(
        ledger,
        name=args.name,
        read_only=not args.write,
        scope_resolver=(lambda _requested: fixed) if fixed else None,
        attest_key=key,
    )
    await server.run_stdio_async()


def main(argv: list[str] | None = None) -> None:
    asyncio.run(serve(parse_args(argv)))


if __name__ == "__main__":
    main()
