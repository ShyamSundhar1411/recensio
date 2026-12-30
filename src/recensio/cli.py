"""Command-line helpers shared by `python -m recensio.mcp` and `python -m recensio.studio`.

The dense channel options (`--chroma PATH --collection NAME --embedder
module:factory`) are parsed and opened here, so both entry points search a
persistent Chroma collection the same way: the point-in-time filter pushed
down as a `where` clause, and the same checks before anything is served.
"""

import argparse
import importlib
import os
import sys
from pathlib import Path
from typing import Any


def say(message: str) -> None:
    """A line on stderr: stdout stays free (for the MCP protocol, say)."""
    sys.stderr.write(message + "\n")


def add_log_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--log-level",
        default=os.environ.get("RECENSIO_LOG_LEVEL", "WARNING"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        type=str.upper,
        help="Recensio's log records at this level and above go to stderr "
        "(default WARNING, env RECENSIO_LOG_LEVEL)",
    )


def setup_logging(level: str = "WARNING") -> Any:
    """Send the `recensio` logger's records to stderr, one line each.

    Only the command-line entry points call this; the library itself adds no
    handlers. Returns the handler (see `recensio.logging.detach`).
    """
    from recensio.logging import StdlibSink, attach

    return attach(StdlibSink(), level)


def load(spec: str) -> Any:
    """The object named by `module:attribute` (dots allowed after the colon)."""
    module, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit(f"expected module:attribute, got {spec!r}")
    # The operator names this module on the command line (like uvicorn's module:app).
    # nosemgrep: python.lang.security.audit.non-literal-import.non-literal-import
    obj: Any = importlib.import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj


def add_dense_args(p: argparse.ArgumentParser) -> None:
    """`--chroma`, `--collection` and `--embedder`, with environment defaults."""
    p.add_argument(
        "--chroma",
        default=os.environ.get("RECENSIO_CHROMA"),
        metavar="PATH",
        help="Path of a persistent Chroma directory for the dense channel "
        "(env RECENSIO_CHROMA)",
    )
    p.add_argument(
        "--collection",
        default=os.environ.get("RECENSIO_COLLECTION"),
        metavar="NAME",
        help="Chroma collection name, with --chroma (env RECENSIO_COLLECTION)",
    )
    p.add_argument(
        "--embedder",
        default=os.environ.get("RECENSIO_EMBEDDER"),
        metavar="MODULE:FACTORY",
        help="Factory returning the embedder the index was filled with "
        "(env RECENSIO_EMBEDDER)",
    )


def _names(collections: Any) -> list[str]:
    # chromadb < 0.6 lists Collection objects, later versions list names.
    return sorted(getattr(c, "name", c) for c in collections)


def dense(args: argparse.Namespace) -> tuple[Any, Any]:
    """(embedder or None, ChromaIndex or None) from the dense channel options.

    Without `--chroma` the index is None (the pipeline builds one in memory
    on first use, with the embedder if one is given). With it, the directory
    and the collection must exist: nothing is created. A collection whose
    metadata records another embedder than the one queries will use gets a
    warning on stderr.
    """
    if args.collection and not args.chroma:
        raise SystemExit("--collection needs --chroma")
    embedder = load(args.embedder)() if args.embedder else None
    if not args.chroma:
        return embedder, None
    if not args.collection:
        raise SystemExit("--chroma needs --collection")
    try:
        import chromadb
        from chromadb.config import Settings
    except ImportError as e:
        raise SystemExit("--chroma needs chromadb: pip install chromadb") from e
    from recensio.adapters.chroma import ChromaIndex

    if not Path(args.chroma).is_dir():
        raise SystemExit(f"--chroma {args.chroma}: no such directory")
    client = chromadb.PersistentClient(
        path=args.chroma, settings=Settings(anonymized_telemetry=False)
    )
    names = _names(client.list_collections())
    if args.collection not in names:
        found = f" Found: {', '.join(names)}" if names else " It has none."
        raise SystemExit(f"no collection {args.collection!r} in {args.chroma}.{found}")
    collection = client.get_collection(args.collection)
    filled_by = (collection.metadata or {}).get("embedder")
    queries_by = embedder.name if embedder is not None else "hashing"
    if filled_by and filled_by != queries_by:
        say(
            f"warning: the collection was filled by {filled_by!r}, queries use "
            f"{queries_by!r}" + ("" if embedder is not None else " (pass --embedder)"),
        )
    return embedder, ChromaIndex(collection)
