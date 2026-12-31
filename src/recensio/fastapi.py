"""An optional FastAPI router over a Ledger (extra `[fastapi]`).

    app.include_router(build_router(ledger, prefix="/kb", auth_dependency=require_user))

`scope_dependency` maps a request to a scope (a tenant, a team); None means
global. `auth_dependency` guards every write. Errors map to 404 (not found),
409 (not the head, merge conflict, exists) and 422 (invalid ops).
"""

import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from recensio import tracing
from recensio.dag import InvalidOps, MergeConflict
from recensio.ledger import DocumentExists, Edit, HeadConflict, Ledger, NotFound
from recensio.lifecycle import ExpiryFallback
from recensio.logging import log_extra
from recensio.model import Diff, Document, Pin, Resolution, Slot, Version
from recensio.retention import CompactionPlan, LedgerStats, RetentionPolicy
from recensio.retrieval.hit import Hit
from recensio.segment import ExternalChunks

logger = logging.getLogger(__name__)


def _refused(endpoint: str, exc: Exception, status: int) -> None:
    logger.debug(
        "request refused",
        extra=log_extra(
            endpoint=endpoint, status=status, error_type=type(exc).__name__
        ),
    )


class Head(BaseModel):
    version_id: str
    number: int
    effective_from: date


class DocumentItem(BaseModel):
    document: Document
    head: Head | None
    versions: int


class Chunk(BaseModel):
    text: str
    key: str | None = None


class CreateDocument(BaseModel):
    key: str
    title: str
    kind: str = "document"
    effective_from: date
    text: str | None = None
    chunks: list[Chunk] | None = Field(
        None, description="Your own chunks instead of text"
    )
    source: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    expires_on: date | None = Field(
        None, description="In force until this date (exclusive)"
    )
    on_expiry: ExpiryFallback = Field(
        ExpiryFallback.PREVIOUS, description="What is in force after the expiry"
    )
    slots: dict[str, Any] | None = Field(
        None, description="Slots to set (a value or a slot object) or clear (null)"
    )


class OpIn(BaseModel):
    op: Literal["add", "remove", "edit"]
    text: str | None = None
    segment_id: str | None = None
    after: str | None = Field(
        None, description="Add after this segment; null: at the end"
    )


class NewVersion(BaseModel):
    parent_version_id: str | None = None
    effective_from: date | None = None
    note: str = ""
    source: str = ""
    ops: list[OpIn]
    branch: bool = False
    draft: bool = False
    expires_on: date | None = Field(
        None, description="In force until this date; null: the parent's expiry"
    )
    on_expiry: ExpiryFallback | None = None
    slots: dict[str, Any] | None = Field(
        None, description="Slots to set (a value or a slot object) or clear (null)"
    )


class IngestBody(BaseModel):
    text: str | None = None
    chunks: list[Chunk] | None = None
    effective_from: date | None = None
    note: str = ""
    source: str = ""
    since: str | None = Field(
        None, description="The version this text was revised from"
    )
    expires_on: date | None = Field(
        None, description="In force until this date; null: the parent's expiry"
    )
    on_expiry: ExpiryFallback | None = None
    slots: dict[str, Any] | None = Field(
        None, description="Slots to set (a value or a slot object) or clear (null)"
    )


class ExpiryBody(BaseModel):
    expires_on: date | None = Field(
        ..., description="The head ends on this date (exclusive); null: never"
    )
    on_expiry: ExpiryFallback = ExpiryFallback.PREVIOUS
    note: str = ""


class SlotsBody(BaseModel):
    slots: dict[str, Any] = Field(
        ..., description="Slots to set (a value or a slot object) or clear (null)"
    )
    note: str = ""


class MergeBody(BaseModel):
    parents: list[str]
    effective_from: date | None = None
    note: str = ""


class WithdrawBody(BaseModel):
    reason: str
    cascade: bool = False


class PinBody(BaseModel):
    reason: str
    ref: str | None = None


class CompactBody(BaseModel):
    policy: RetentionPolicy | None = None


class Unchanged(BaseModel):
    unchanged: bool = True


def _content(text: str | None, chunks: list[Chunk] | None) -> tuple[Any, Any]:
    if chunks is not None:
        return [c.model_dump() for c in chunks], ExternalChunks()
    if text is None:
        raise HTTPException(422, "send text or chunks")
    return text, None


def build_router(
    ledger: Ledger,
    *,
    prefix: str = "",
    tags: list[str] | None = None,
    auth_dependency: Callable[..., Any] | None = None,
    scope_dependency: Callable[..., str | None] | None = None,
    actor_dependency: Callable[..., str] | None = None,
    archive_path: str | Path | None = None,
) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=tags or ["Knowledge"])
    writes = [Depends(auth_dependency)] if auth_dependency else []

    async def no_scope() -> str | None:
        return None

    async def system() -> str:
        return "api"

    Scope = Depends(scope_dependency or no_scope)
    Actor = Depends(actor_dependency or system)

    def guard(fn):
        name = getattr(fn, "__name__", "endpoint")

        async def call(*args, **kwargs):
            try:
                with tracing.use(ledger.telemetry), tracing.span(
                    f"recensio.http.{name}", "span", {"endpoint": name}
                ):
                    return await fn(*args, **kwargs)
            except NotFound as e:
                _refused(name, e, 404)
                raise HTTPException(404, str(e)) from e
            except (HeadConflict, MergeConflict, DocumentExists) as e:
                _refused(name, e, 409)
                raise HTTPException(409, str(e)) from e
            except InvalidOps as e:
                _refused(name, e, 422)
                raise HTTPException(422, str(e)) from e

        return call

    @router.get("/documents", response_model=list[DocumentItem], summary="Documents")
    async def documents(
        kind: str | None = None, q: str | None = None, scope: str | None = Scope
    ):
        out = []
        for d in await ledger.documents(scope, kind, q):
            versions = await ledger.versions(d.id, scope)
            head = ledger._head({v.id: v for v in versions}, scope)
            out.append(
                DocumentItem(
                    document=d,
                    head=(
                        Head(
                            version_id=head.id,
                            number=head.number,
                            effective_from=head.effective_from,
                        )
                        if head
                        else None
                    ),
                    versions=len(versions),
                )
            )
        return out

    @router.post(
        "/documents",
        response_model=Version,
        dependencies=writes,
        summary="Create a document",
    )
    async def create(
        body: CreateDocument, scope: str | None = Scope, actor: str = Actor
    ):
        content, segmenter = _content(body.text, body.chunks)
        _, version = await guard(ledger.create_document)(
            body.key,
            body.title,
            content,
            effective_from=body.effective_from,
            kind=body.kind,
            scope=scope,
            metadata=body.metadata,
            segmenter=segmenter,
            author=actor,
            source=body.source,
            expires_on=body.expires_on,
            on_expiry=body.on_expiry,
            slots=body.slots,
        )
        return version

    @router.get(
        "/documents/{ref}", response_model=Resolution, summary="The version in force"
    )
    async def resolve(
        ref: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        scope: str | None = Scope,
    ):
        res = await guard(ledger.resolve)(ref, as_of, scope, known_at)
        if res is None:
            raise HTTPException(404, "no version in force on that date")
        return res

    @router.get(
        "/documents/{ref}/versions",
        response_model=list[Version],
        summary="The version DAG",
    )
    async def versions(ref: str, scope: str | None = Scope):
        return await guard(ledger.versions)(ref, scope)

    @router.get(
        "/documents/{ref}/diff", response_model=Diff, summary="Diff two versions"
    )
    async def diff(
        ref: str, from_: str = Query(..., alias="from"), to: str = Query(...)
    ):
        return await guard(ledger.diff)(from_, to)

    @router.post(
        "/documents/{ref}/versions", response_model=Version, dependencies=writes
    )
    async def new_version(
        ref: str, body: NewVersion, scope: str | None = Scope, actor: str = Actor
    ):
        edits = [Edit(o.op, o.text, o.segment_id, o.after) for o in body.ops]
        return await guard(ledger.edit)(
            ref,
            edits,
            parent=body.parent_version_id,
            effective_from=body.effective_from,
            scope=scope,
            branch=body.branch,
            author=actor,
            note=body.note,
            source=body.source,
            draft=body.draft,
            expires_on=body.expires_on,
            on_expiry=body.on_expiry,
            slots=body.slots,
        )

    @router.post(
        "/documents/{ref}/ingest",
        response_model=Version | Unchanged,
        dependencies=writes,
    )
    async def ingest(
        ref: str, body: IngestBody, scope: str | None = Scope, actor: str = Actor
    ):
        content, segmenter = _content(body.text, body.chunks)
        v = await guard(ledger.ingest)(
            ref,
            content,
            effective_from=body.effective_from,
            scope=scope,
            since=body.since,
            segmenter=segmenter,
            author=actor,
            note=body.note,
            source=body.source,
            expires_on=body.expires_on,
            on_expiry=body.on_expiry,
            slots=body.slots,
        )
        return v or Unchanged()

    @router.get(
        "/documents/{ref}/slots",
        response_model=dict[str, Slot],
        summary="The slots in force",
    )
    async def slots(
        ref: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        scope: str | None = Scope,
    ):
        return await guard(ledger.slots)(ref, as_of, scope, known_at)

    @router.post(
        "/documents/{ref}/slots",
        response_model=Version | Unchanged,
        dependencies=writes,
        summary="Set or clear slots on the head",
    )
    async def set_slots(
        ref: str, body: SlotsBody, scope: str | None = Scope, actor: str = Actor
    ):
        v = await guard(ledger.set_slots)(
            ref, body.slots, scope=scope, author=actor, note=body.note
        )
        return v or Unchanged()

    @router.post(
        "/documents/{ref}/expiry",
        response_model=Version | Unchanged,
        dependencies=writes,
        summary="Set or clear the head's expiry",
    )
    async def set_expiry(
        ref: str, body: ExpiryBody, scope: str | None = Scope, actor: str = Actor
    ):
        v = await guard(ledger.set_expiry)(
            ref,
            body.expires_on,
            on_expiry=body.on_expiry,
            scope=scope,
            author=actor,
            note=body.note,
        )
        return v or Unchanged()

    @router.post("/documents/{ref}/merge", response_model=Version, dependencies=writes)
    async def merge(
        ref: str, body: MergeBody, scope: str | None = Scope, actor: str = Actor
    ):
        return await guard(ledger.merge)(
            ref,
            body.parents,
            effective_from=body.effective_from,
            scope=scope,
            author=actor,
            note=body.note,
        )

    @router.post(
        "/versions/{version_id}/withdraw",
        response_model=list[Version],
        dependencies=writes,
    )
    async def withdraw(version_id: str, body: WithdrawBody, actor: str = Actor):
        return await guard(ledger.withdraw)(
            version_id, body.reason, actor, body.cascade
        )

    @router.post(
        "/versions/{version_id}/publish", response_model=Version, dependencies=writes
    )
    async def publish(version_id: str):
        return await guard(ledger.publish)(version_id)

    @router.post("/versions/{version_id}/pin", response_model=Pin, dependencies=writes)
    async def pin(version_id: str, body: PinBody):
        return await guard(ledger.pin)(version_id, body.reason, body.ref)

    @router.get("/search", response_model=list[Hit], summary="Point-in-time search")
    async def search(
        q: str, k: int = 8, as_of: date | None = None, scope: str | None = Scope
    ):
        return await ledger.search(q, k, as_of=as_of, scope=scope)

    @router.get("/stats", response_model=LedgerStats, summary="Storage")
    async def stats():
        return await ledger.stats()

    @router.post("/compact", response_model=CompactionPlan, dependencies=writes)
    async def compact(body: CompactBody | None = None, dry_run: bool = True):
        return await ledger.compact(
            body.policy if body else None, dry_run=dry_run, archive=archive_path
        )

    @router.post("/archive", response_model=CompactionPlan, dependencies=writes)
    async def archive(body: CompactBody | None = None):
        if archive_path is None:
            raise HTTPException(400, "no archive path configured")
        return await ledger.compact(
            body.policy if body else None, dry_run=False, archive=archive_path
        )

    return router
