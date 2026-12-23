"""Expose a Recensio ledger to agents over MCP.

    uv run --extra mcp python examples/mcp_server.py           # demo, then exit
    uv run --extra mcp python examples/mcp_server.py --serve   # stdio server

The demo builds a small in-memory ledger (a travel policy revised once, plus
a draft revision), then calls the tools through the SDK's in-process client,
the way an agent would: search on two case dates, impact of the draft, and
an evidence bundle that is verified against the ledger. With `--serve` it
runs the same server over stdio for an MCP client instead.
"""

import asyncio
import sys
from datetime import date

from recensio import Ledger, Lines, MemoryStore
from recensio.attest import EvidenceBundle, verify_bundle

KEY = b"example-only-key"  # a real host loads its key from its own secret store


async def build_ledger() -> tuple[Ledger, str]:
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "travel-policy",
        "Travel policy",
        "Economy class for flights under 6 hours.\nHotels up to 150 per night.",
        effective_from=date(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "Economy class for flights under 8 hours.\nHotels up to 150 per night.",
        effective_from=date(2025, 7, 1),
        note="longer economy threshold",
    )
    await ledger.pin(v1.id, "expense claim approved under v1", ref="claim-0042")
    draft = await ledger.ingest(
        doc.id,
        "Economy class for flights under 8 hours.\nHotels up to 180 per night.",
        effective_from=date(2026, 1, 1),
        draft=True,
        note="hotel cap review",
    )
    assert draft is not None
    return ledger, draft.id


async def demo() -> None:
    from mcp import Client

    from recensio.mcp import build_server

    ledger, draft_id = await build_ledger()
    server = build_server(ledger, attest_key=KEY)
    async with Client(server) as client:
        tools = [t.name for t in (await client.list_tools()).tools]
        print("tools:", ", ".join(tools))

        for case_date in ("2025-03-01", "2025-09-01"):
            res = await client.call_tool(
                "search", {"query": "economy flights", "as_of": case_date, "k": 1}
            )
            hit = res.structured_content["hits"][0]
            print(f"{case_date}: {hit['text']!r} (v{hit['version_number']})")

        res = await client.call_tool(
            "impact",
            {
                "document": "travel-policy",
                "version": draft_id,
                "saved_queries": ["hotel per night"],
            },
        )
        print(res.structured_content["summary"])

        res = await client.call_tool(
            "attest",
            {"query": "hotel per night", "as_of": "2025-09-01", "subject": "trip-7"},
        )
        bundle = EvidenceBundle.model_validate(res.structured_content)
        result = await verify_bundle(bundle, ledger, key=KEY)
        print(f"evidence {bundle.digest[:16]}... verified: {result.ok}")


def serve() -> None:
    from recensio.mcp import build_server

    async def run() -> None:
        ledger, _ = await build_ledger()
        await build_server(ledger, attest_key=KEY).run_stdio_async()

    asyncio.run(run())


if __name__ == "__main__":
    try:
        import mcp  # noqa: F401
    except ImportError:
        print(
            "Install the extra first: uv run --extra mcp python examples/mcp_server.py"
        )
        sys.exit(0)
    serve() if "--serve" in sys.argv else asyncio.run(demo())
