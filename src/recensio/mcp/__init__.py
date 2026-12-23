"""Recensio for agents over MCP (extra `[mcp]`).

    from recensio.mcp import build_server
    build_server(ledger).run()                 # stdio

`RecensioTools` holds the tool handlers as plain async methods and needs no
MCP dependency; `build_server` registers them on the official SDK's server.
"""

from recensio.mcp.tools import READ_TOOLS, WRITE_TOOLS, RecensioTools

__all__ = ["READ_TOOLS", "WRITE_TOOLS", "RecensioTools", "build_server"]


def __getattr__(name: str):
    if name == "build_server":
        from recensio.mcp.server import build_server

        return build_server
    raise AttributeError(name)
