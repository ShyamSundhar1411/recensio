"""An MCP server over a Ledger (extra `[mcp]`, the official `mcp` Python SDK).

    from recensio.mcp import build_server
    server = build_server(ledger)              # read-only tools
    server.run()                               # stdio

Or from a shell: `python -m recensio.mcp --store sqlite:///kb.sqlite`.
"""

import functools
import logging
from typing import Any, Callable, Mapping, Sequence

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from recensio import tracing
from recensio.clock import Timer
from recensio.dag import LedgerError
from recensio.ledger import Ledger
from recensio.logging import LogSink, attach, log_extra
from recensio.mcp.tools import (
    DESCRIPTIONS,
    INSTRUCTIONS,
    READ_TOOLS,
    WRITE_TOOLS,
    RecensioTools,
    ScopeResolver,
)
from recensio.retrieval.embed import Embedder
from recensio.retrieval.pipeline import Pipeline

logger = logging.getLogger(__name__)

__all__ = ["DESCRIPTIONS", "INSTRUCTIONS", "build_server", "scopes_note"]


def scopes_note(counts: Mapping[str | None, int]) -> str:
    """A paragraph for the instructions naming the scopes and their sizes."""
    named = sorted(s for s in counts if s is not None)
    if not named:
        return ""
    listed = ", ".join(f"{s} ({counts[s]} documents)" for s in named)
    unscoped = counts.get(None, 0)
    tail = (
        f" {unscoped} unscoped documents are visible from every scope."
        if unscoped
        else " Every document belongs to a scope: pass `scope` to search one."
        " A search without one covers every scope; other tools need it."
    )
    return f"\nScopes in this knowledge base: {listed}.{tail}\n"


def _guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn ledger errors into tool errors the agent can read and correct."""

    name = getattr(fn, "__name__", "tool")

    @functools.wraps(fn)
    async def call(*args: Any, **kwargs: Any) -> Any:
        timer = Timer.started()
        try:
            out = await _call_tool(fn, name, args, kwargs)
        except (LedgerError, ValueError) as e:
            logger.debug(
                "tool call refused",
                extra=log_extra(
                    tool=name, error_type=type(e).__name__, duration_ms=timer.ms
                ),
            )
            raise ToolError(f"{type(e).__name__}: {e}") from e
        except Exception as e:
            logger.exception(
                "tool call failed",
                extra=log_extra(
                    tool=name, error_type=type(e).__name__, duration_ms=timer.ms
                ),
            )
            raise
        logger.debug(
            "tool call", extra=log_extra(tool=name, duration_ms=round(timer.ms, 3))
        )
        return out

    return call


async def _call_tool(fn: Callable[..., Any], name: str, args: Any, kwargs: Any) -> Any:
    """Run a tool, inside an `execute_tool <name>` span when tracing (the
    GenAI and MCP semantic conventions). Its arguments are recorded only
    with capture_content="all": they can hold queries and document text."""
    owner = getattr(fn, "__self__", None)
    ledger = getattr(owner, "ledger", None)
    with tracing.use(getattr(ledger, "telemetry", None)):
        if not tracing.enabled():
            return await fn(*args, **kwargs)
        attrs = {"tool": name, "mcp.method": "tools/call"}
        payload = kwargs if kwargs and tracing.captures("all") else None
        with tracing.span(f"execute_tool {name}", "tool", attrs, payload):
            return await fn(*args, **kwargs)


def build_server(
    ledger: Ledger,
    *,
    name: str = "recensio",
    scope_resolver: ScopeResolver | None = None,
    read_only: bool = True,
    attest_key: bytes | str | None = None,
    pipeline: Pipeline | None = None,
    instructions: str | None = None,
    scopes: Mapping[str | None, int] | None = None,
    embedder: Embedder | None = None,
    log_sinks: Sequence[LogSink] = (),
) -> MCPServer:
    """An MCP server exposing the ledger to agents.

    `scope_resolver(requested_scope)` returns the scope to use (sync or
    async): pin every call to one tenant, check the request, or raise to
    refuse. Without one, the agent's `scope` argument is used as given.
    Write tools (`ingest`, `publish_ops`, `withdraw`) exist only when
    `read_only=False`. `attest_key` signs evidence bundles (HMAC-SHA256); it
    is kept in memory only. `pipeline` overrides the retrieval pipeline.
    `scopes` (scope -> document count, None for unscoped; see
    `recensio.mcp.tools.scope_counts`) are named in the instructions.
    `embedder` ranks hits when a search without a scope covers every scope
    (default: the hashing embedder). `log_sinks` are attached to the
    `recensio` logger (`recensio.logging.attach`) when the server is built.
    Tracing follows the ledger's `telemetry` (or the process-wide one).
    """
    for sink in log_sinks:
        attach(sink)
    tools = RecensioTools(
        ledger,
        scope_resolver=scope_resolver,
        read_only=read_only,
        attest_key=attest_key,
        pipeline=pipeline,
        embedder=embedder,
    )
    text = (instructions or INSTRUCTIONS) + (scopes_note(scopes) if scopes else "")
    server = MCPServer(name=name, instructions=text)
    for tool in READ_TOOLS:
        server.add_tool(
            _guard(getattr(tools, tool)),
            name=tool,
            description=DESCRIPTIONS[tool],
            annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
        )
    if not read_only:
        for tool in WRITE_TOOLS:
            server.add_tool(
                _guard(getattr(tools, tool)),
                name=tool,
                description=DESCRIPTIONS[tool],
                annotations=ToolAnnotations(
                    read_only_hint=False,
                    destructive_hint=tool == "withdraw",
                    open_world_hint=False,
                ),
            )
    return server
