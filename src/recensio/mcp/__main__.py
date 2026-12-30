"""Run a Recensio MCP server over stdio, for local MCP clients.

    python -m recensio.mcp --store sqlite:///kb.sqlite
    python -m recensio.mcp --store sqlite:///kb.sqlite --write --scope team-a
    python -m recensio.mcp --store sqlite:///app.sqlite --prefix kb_
    python -m recensio.mcp --store sqlite:///kb.sqlite \
        --chroma ./chroma --collection kb --embedder my_embed:factory

`--store` takes a SQLAlchemy URL (`sqlite:///path` is mapped to the async
`sqlite+aiosqlite` driver; needs the `sqlalchemy` extra) or `memory` for an
empty in-memory ledger. `--prefix` names the table prefix of an existing
store (default `rc_`, the library default). An existing store is opened as
it is; without `--write` a SQLite file is opened with a read-only connection.
A store with no tables under the prefix (and no other Recensio prefix) is
created. `--chroma PATH --collection NAME` makes `search` use an existing
persistent Chroma collection as its dense channel (as Studio does), queried
with the embedder `--embedder module:factory` returns. Logs go to stderr;
stdout carries the protocol.
"""

import argparse
import asyncio
import os
from typing import Any

from recensio.cli import add_dense_args, add_log_args, dense, say, setup_logging
from recensio.ledger import Ledger
from recensio.store import MemoryStore

DEFAULT_PREFIX = "rc_"


def store_url(url: str) -> str:
    for sync, aio in (
        ("sqlite://", "sqlite+aiosqlite://"),
        ("postgresql://", "postgresql+asyncpg://"),
        ("postgres://", "postgresql+asyncpg://"),
    ):
        if url.startswith(sync):
            return aio + url[len(sync) :]
    return url


def read_only_url(url: str) -> str:
    """The async URL; a SQLite file is opened read-only (no journal writes)."""
    url = store_url(url)
    head = "sqlite+aiosqlite:///"
    if url.startswith(head) and "mode=" not in url:
        path = url[len(head) :]
        if path and path != ":memory:":
            sep = "&" if "?" in path else "?"
            return f"{head}file:{path}{sep}mode=ro&uri=true"
    return url


def found_prefixes(tables: list[str]) -> list[str]:
    """Table prefixes that hold a Recensio store (documents + versions)."""
    return sorted(
        t[: -len("documents")]
        for t in tables
        if t.endswith("documents") and t[: -len("documents")] + "versions" in tables
    )


class NoStore(SystemExit):
    """No `{prefix}documents` table at that URL; `found` lists other prefixes."""

    def __init__(self, prefix: str, found: list[str]) -> None:
        hint = f" Found prefixes: {', '.join(found)}" if found else ""
        super().__init__(f"no {prefix}documents table in that store.{hint}")
        self.found = found


async def open_existing(url: str, prefix: str, write: bool) -> tuple[Any, list[str]]:
    """(engine, table names) over an existing store with tables under `prefix`.

    Read-only unless `write`: a SQLite file gets a read-only connection.
    Raises NoStore when the prefix has no tables there.
    """
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.ext.asyncio import create_async_engine

    async_url = store_url(url) if write else read_only_url(url)
    engine = create_async_engine(async_url)
    try:
        async with engine.connect() as conn:
            tables = await conn.run_sync(lambda c: sa_inspect(c).get_table_names())
    except OperationalError:
        await engine.dispose()
        if async_url == store_url(url):
            raise
        tables = []  # a read-only SQLite URL to a file that does not exist yet
    if f"{prefix}documents" not in tables:
        await engine.dispose()
        raise NoStore(prefix, found_prefixes(tables))
    return engine, tables


async def open_ledger(
    url: str, prefix: str = DEFAULT_PREFIX, write: bool = True
) -> Ledger:
    """A ledger over the store at `url`, its tables named `{prefix}...`.

    An existing store is opened as it is (read-only without `write`). When
    there are no Recensio tables at all, a new store is created; when there
    are, but under another prefix, this refuses and names them.
    """
    if url in ("memory", "memory://"):
        return Ledger(MemoryStore())
    from recensio.store import SqlAlchemyStore

    try:
        engine, _ = await open_existing(url, prefix, write)
    except NoStore as e:
        if e.found:
            raise
        store = SqlAlchemyStore(store_url(url), prefix=prefix)
        await store.create_all()
        return Ledger(store)
    return Ledger(SqlAlchemyStore(engine, prefix=prefix))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m recensio.mcp", description="Recensio MCP server (stdio)"
    )
    p.add_argument(
        "--store",
        default=os.environ.get("RECENSIO_STORE", "memory"),
        help="SQLAlchemy URL, e.g. sqlite:///kb.sqlite, or 'memory' (env RECENSIO_STORE)",
    )
    p.add_argument(
        "--prefix",
        default=os.environ.get("RECENSIO_PREFIX", DEFAULT_PREFIX),
        help="Table prefix of the store (default rc_, env RECENSIO_PREFIX)",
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
    add_dense_args(p)
    add_log_args(p)
    return p.parse_args(argv)


async def serve(args: argparse.Namespace) -> None:
    from recensio.mcp.server import build_server
    from recensio.mcp.tools import scope_counts

    # One event loop for the store and the server: async database drivers
    # bind their connections to the loop that opened them.
    key = os.environ.get(args.key_env) if args.key_env else None
    if args.key_env and not key:
        raise SystemExit(f"--key-env {args.key_env}: that variable is not set")
    embedder, index = dense(args)
    pipeline = None
    if embedder is not None or index is not None:
        from recensio.retrieval.pipeline import hybrid_graph

        # The ledger's default pipeline, with this dense channel.
        pipeline = hybrid_graph(embedder, index)
    ledger = await open_ledger(args.store, prefix=args.prefix, write=args.write)
    if index is not None:
        say(
            f"dense channel: Chroma collection {args.collection!r} "
            f"({await index.count()} records), "
            f"{getattr(embedder, 'name', 'hashing')} embedder"
        )
        if args.write:
            if embedder is not None:
                from recensio.adapters.chroma import ChromaSink

                # New versions reach the collection as they are published.
                ledger.add_sink(ChromaSink(index.collection, embedder))
            else:
                say(
                    "warning: without --embedder, versions written through this "
                    "server are not added to the Chroma collection"
                )
    fixed = args.scope
    counts = await scope_counts(ledger)
    if fixed:
        counts = {s: n for s, n in counts.items() if s is None or s == fixed}
    server = build_server(
        ledger,
        name=args.name,
        read_only=not args.write,
        scope_resolver=(lambda _requested: fixed) if fixed else None,
        attest_key=key,
        pipeline=pipeline,
        scopes=counts,
        embedder=embedder,
    )
    await server.run_stdio_async()


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    setup_logging(args.log_level)
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
