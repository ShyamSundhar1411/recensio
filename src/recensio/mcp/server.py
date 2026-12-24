"""An MCP server over a Ledger (extra `[mcp]`, the official `mcp` Python SDK).

    from recensio.mcp import build_server
    server = build_server(ledger)              # read-only tools
    server.run()                               # stdio

Or from a shell: `python -m recensio.mcp --store sqlite:///kb.sqlite`.
"""

import functools
from typing import Any, Callable, Mapping

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from recensio.dag import LedgerError
from recensio.ledger import Ledger
from recensio.mcp.tools import READ_TOOLS, WRITE_TOOLS, RecensioTools, ScopeResolver
from recensio.retrieval.embed import Embedder
from recensio.retrieval.pipeline import Pipeline

INSTRUCTIONS = """\
A versioned, point-in-time knowledge base. Documents (policies, contracts,
manuals) are revised over time, and every revision records the date it comes
into force. Dates decide the answer: always pass `as_of` as the date of the
case, event or question you are handling, not today's date, when they differ.
An answer for 28 February and one for 2 March can quote different text.
`known_at` asks what the knowledge base knew at an earlier moment (before a
late correction, say); leave it out to use everything known now.

Start with `search` (or `resolve_document` when you know the document). Cite
the version number and validity dates each hit carries. Use `attest` when the
answer must be auditable later. `list_documents` browses what is there (by
scope, kind, key prefix or the dates versions came into force), and
`list_scopes` lists the scopes.
"""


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


DESCRIPTIONS = {
    "search": (
        "Find the passages in force on a date. Use this first for any question "
        "the knowledge base may answer. Pass as_of = the date of the case or "
        "event in question (it defaults to today, which is wrong for past or "
        "future cases). Each hit carries its document, version number, the dates "
        "it is valid between (valid_to null = still in force), its scope, why it was found "
        "(exact, lexical, dense, graph) and, for graph hits, the path of "
        "relations that reached it."
    ),
    "list_scopes": (
        "List the scopes (tenants, teams, collections) documents belong to, with "
        "how many documents each has, and how many documents are unscoped "
        "(visible from every scope). Documents in a scope are only found when "
        "that scope is passed."
    ),
    "list_documents": (
        "Browse the documents visible in a scope: key, title, kind, number of "
        "versions and the date the latest one came into force. Filter by kind, "
        "key prefix, or effective_since/effective_until (documents with a version "
        "that came into force in that range, e.g. release notes of a period); "
        "page with limit and offset. Use it to find documents by name or date "
        "rather than by content (that is search)."
    ),
    "resolve_document": (
        "Get the full text of one document as it stood on a date: the version in "
        "force on as_of, segment by segment, with the version each segment dates "
        "from. Use it when you know which document governs and need its exact "
        "wording, or to quote a whole clause in context. found=false means no "
        "version was in force yet on that date."
    ),
    "document_history": (
        "List every version of a document: number, effective_from (when it comes "
        "into force), published_at (when it was recorded), status (draft, "
        "published, withdrawn), notes and change counts, plus pins (decisions "
        "that relied on a version). Use it to see how a rule evolved or to find "
        "the version numbers to diff."
    ),
    "diff_versions": (
        "Show what changed between two versions of a document: segments added, "
        "removed and moved. Versions can be given by number (2, v3) or id. Use it "
        "to explain how a rule changed between two dates; get the numbers from "
        "document_history."
    ),
    "what_changed": (
        "List the changes across all documents in a date range. by='effective' "
        "(default): versions that came into force between since_date and "
        "until_date. by='published': versions recorded or withdrawn in that range, "
        "which catches late or backdated corrections. Use it to answer 'what is "
        "new since ...' or to review changes before acting on recent cases."
    ),
    "impact": (
        "Before publishing a draft (or to review a version), analyse what it "
        "would affect: segments changed, entities whose definitions change, "
        "related rules and passages one or two hops away in the knowledge graph "
        "as of its effective date, pinned decisions it would supersede (with "
        "their reasons and references, to re-check), and, for any saved_queries, "
        "whether their top results change between the day before and the day it "
        "takes effect. Read-only."
    ),
    "attest": (
        "Search like `search`, and return an evidence bundle: the exact passages "
        "with sha256 hashes, their document, version and validity dates, the "
        "as_of and known_at used, and a digest over all of it (signed if the "
        "server has a key). Use it when an answer must be auditable: store the "
        "bundle with the decision so the text relied on can be verified later."
    ),
    "ingest": (
        "Record a revised full text of a document as a new version, in force "
        "from effective_from. Only the changed segments are stored; identical "
        "text records nothing (unchanged=true). Pass a title to create a new "
        "document. Use draft=true to stage a change for review (see impact)."
    ),
    "publish_ops": (
        "Apply precise edits (add, remove, edit segments by id, as returned by "
        "resolve_document) as a new version in force from effective_from, or "
        "publish an existing draft by passing draft_version and no ops."
    ),
    "withdraw": (
        "Withdraw a version that should never have applied: it stops resolving "
        "from now on (asking with an earlier known_at still sees it). Versions "
        "built on it are refused unless cascade=true. This does not delete history."
    ),
}


def _guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Turn ledger errors into tool errors the agent can read and correct."""

    @functools.wraps(fn)
    async def call(*args: Any, **kwargs: Any) -> Any:
        try:
            return await fn(*args, **kwargs)
        except (LedgerError, ValueError) as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e

    return call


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
    (default: the hashing embedder).
    """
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
