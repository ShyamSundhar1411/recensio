"""A FastAPI route a source can call when something changed (extra `[fastapi]`).

    app.include_router(
        build_sync_router({"handbook": syncer}, auth_dependency=check_secret)
    )

`POST /sync/{name}` runs that syncer from the cursor of its last sync and
returns the report. The request body is never read: a webhook only says
"something changed", and the connector fetches what did, so a forged
payload cannot put text in the ledger. Pass `auth_dependency` to check the
caller (a shared secret header, a signature). One sync per source runs at a
time; a call while one is running waits for it. Cursors are kept in
`cursors` (a dict in memory by default; pass any mutable mapping to keep
them elsewhere).
"""

import asyncio
from typing import Any, Callable, Mapping, MutableMapping

from fastapi import APIRouter, Depends, HTTPException

from recensio.connectors.sync import Syncer, SyncReport

__all__ = ["build_sync_router"]


def build_sync_router(
    syncers: Mapping[str, Syncer],
    *,
    prefix: str = "",
    tags: list[str] | None = None,
    auth_dependency: Callable[..., Any] | None = None,
    cursors: MutableMapping[str, str | None] | None = None,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=tags or ["Sync"])
    deps = [Depends(auth_dependency)] if auth_dependency else []
    state: MutableMapping[str, str | None] = cursors if cursors is not None else {}
    locks = {name: asyncio.Lock() for name in syncers}

    @router.post(
        "/sync/{name}",
        response_model=SyncReport,
        dependencies=deps,
        summary="Sync one source now",
    )
    async def sync(name: str) -> SyncReport:
        syncer = syncers.get(name)
        if syncer is None:
            raise HTTPException(404, f"no source {name!r}")
        async with locks[name]:
            report = await syncer.sync(state.get(name))
            state[name] = report.cursor
        return report

    @router.get("/sync", dependencies=deps, summary="Sources and their cursors")
    async def sources() -> dict[str, Any]:
        return {
            name: {"connector": s.connector.name, "cursor": state.get(name)}
            for name, s in syncers.items()
        }

    return router
