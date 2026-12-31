"""The sync engine: one place for what a source's changes do to the ledger.

    syncer = Syncer(ledger, FilesConnector("docs/", include=["**/*.md"]))
    report = await syncer.sync()          # pass report.cursor next time

For each listed item:

1. Its document is found by key (`policy.key(item)`, by default
   `<connector name>/<external_id>`).
2. A new key creates the document.
3. A known key at the revision last synced is skipped without a fetch.
4. A new revision is ingested against the version last synced from the
   source (`ingest(since=...)`), so edits made in the ledger since then
   are kept; a clash goes to `policy.on_conflict`.
5. Items the source reports deleted, and, after a complete listing, the
   connector's documents whose item was not listed, go to
   `policy.on_delete`.

One failing item is recorded in the report and the sync goes on.

Sync state rides on fields the ledger already has, so no store changes:
`Document.metadata["source"]` holds the connector and external id, and each
synced version holds `Version.source` (the connector's name) and
`Version.metadata["source"]` (the revision and the source's modified time).
The cursor is returned in the report; the caller keeps it.

`published_at` stays when Recensio learned of a change. The source's own
times are kept in metadata and, by policy, used for `effective_from`, never
as knowledge time.
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Callable, Mapping

from pydantic import BaseModel, Field

from recensio import tracing
from recensio.clock import Timer
from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem
from recensio.dag import LedgerError, MergeConflict
from recensio.ledger import Ledger, NotFound
from recensio.lifecycle import ExpiryFallback
from recensio.logging import log_extra
from recensio.model import Document, Version
from recensio.segment import ExternalChunks, Segmenter

__all__ = [
    "EffectiveFrom",
    "ItemResult",
    "OnConflict",
    "OnDelete",
    "Outcome",
    "Publish",
    "SyncPolicy",
    "SyncReport",
    "Syncer",
]

logger = logging.getLogger(__name__)

SOURCE = "source"  # the metadata key sync state lives under


class EffectiveFrom(str, Enum):
    """Where a synced version's `effective_from` comes from."""

    FIELD = "field"  # the date the content states, else the item's modified date
    SOURCE_MODIFIED = "source_modified"  # the item's modified date, else today
    SYNC_DATE = "sync_date"  # the day of the sync


class OnDelete(str, Enum):
    """What an item deleted at the source does to its document."""

    RETIRE = "retire"  # a new, empty version from the day it was deleted
    WITHDRAW = "withdraw"  # withdraw the synced versions: they never applied
    KEEP = "keep"  # leave the document as it is


class OnConflict(str, Enum):
    """What happens when a source change clashes with an edit made in the ledger."""

    REPORT = "report"  # leave the ledger as it is and report the clash
    SOURCE_WINS = "source_wins"  # record the source's text over the ledger edit
    LEDGER_WINS = "ledger_wins"  # skip this revision


class Publish(str, Enum):
    AUTO = "auto"  # every change is published as it arrives
    DRAFT = "draft"  # every change arrives as a draft, to review with impact()


class Outcome(str, Enum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    DELETED = "deleted"
    CONFLICTED = "conflicted"
    FAILED = "failed"


@dataclass
class SyncPolicy:
    """Every choice the sync engine makes, in one place."""

    effective_from: EffectiveFrom = EffectiveFrom.FIELD
    on_delete: OnDelete = OnDelete.RETIRE
    on_conflict: OnConflict = OnConflict.REPORT
    publish: Publish = Publish.AUTO
    # one scope for every document, or one per item
    scope: str | None | Callable[[SourceItem], str | None] = None
    key: Callable[[SourceItem], str] | None = None  # default <name>/<external_id>
    kind: str = "document"
    segmenter: Segmenter | None = None  # for text; pieces use ExternalChunks
    author: str = "sync"

    def scope_for(self, item: SourceItem) -> str | None:
        return self.scope(item) if callable(self.scope) else self.scope


class ItemResult(BaseModel):
    key: str
    external_id: str
    outcome: Outcome
    revision: str = ""
    version_id: str | None = None
    error: str | None = None
    note: str | None = None


class SyncReport(BaseModel):
    connector: str
    cursor: str | None = None
    listings: int = 0
    items: list[ItemResult] = Field(default_factory=list)
    duration_ms: float = 0.0

    def count(self, outcome: Outcome | str) -> int:
        return sum(1 for i in self.items if i.outcome == outcome)

    def counts(self) -> dict[str, int]:
        return {o.value: self.count(o) for o in Outcome}

    @property
    def ok(self) -> bool:
        return not any(
            i.outcome in (Outcome.FAILED, Outcome.CONFLICTED) for i in self.items
        )

    def summary(self) -> str:
        counts = ", ".join(f"{n} {o}" for o, n in self.counts().items() if n)
        return f"{self.connector}: {counts or 'nothing listed'}"


@dataclass
class _Run:
    report: SyncReport
    seen: set[str] = field(default_factory=set)
    complete: bool = True


class Syncer:
    """Keeps a ledger in step with one source."""

    def __init__(
        self,
        ledger: Ledger,
        connector: SourceConnector,
        policy: SyncPolicy | None = None,
    ) -> None:
        self.ledger = ledger
        self.connector = connector
        self.policy = policy or SyncPolicy()

    def key(self, item: SourceItem) -> str:
        if self.policy.key is not None:
            return self.policy.key(item)
        return f"{self.connector.name}/{item.external_id}"

    async def sync(self, cursor: str | None = None) -> SyncReport:
        """List from `cursor` (None: everything) and apply every change.
        Returns the report; pass its `cursor` to the next sync."""
        timer = Timer.started()
        run = _Run(SyncReport(connector=self.connector.name, cursor=cursor))
        attrs = {"source.name": self.connector.name, "incremental": cursor is not None}
        with tracing.span("recensio.sync", attrs=attrs) as s:
            while True:
                listing = await self.connector.list(run.report.cursor)
                run.report.listings += 1
                run.complete = run.complete and listing.complete
                await self._apply(listing, run)
                run.report.cursor = listing.cursor
                if not listing.more:
                    break
            if cursor is None and run.complete:
                await self._deleted_since_last(run)
            tracing.set_attrs(
                s, {f"sync.{k}": v for k, v in run.report.counts().items()}
            )
        run.report.duration_ms = round(timer.ms, 3)
        logger.info(
            "source synced",
            extra=log_extra(
                connector=self.connector.name,
                duration_ms=run.report.duration_ms,
                **run.report.counts(),
            ),
        )
        return run.report

    # -- one listing ------------------------------------------------------------

    async def _apply(self, listing: Listing, run: _Run) -> None:
        todo: list[tuple[SourceItem, Document | None, Version | None]] = []
        for item in listing.items:
            run.seen.add(item.external_id)
            try:
                doc = await self._document(item)
                last = await self._last_synced(doc) if doc else None
            except LedgerError as exc:
                run.report.items.append(self._failed(item, exc))
                continue
            if last is not None and _revision(last) == item.revision:
                run.report.items.append(self._result(item, Outcome.UNCHANGED, last.id))
                continue
            todo.append((item, doc, last))
        contents = await self.connector.fetch_all([item for item, _, _ in todo])
        # write in listing order: a history is applied oldest first
        for (item, doc, last), content in zip(todo, contents):
            if isinstance(content, BaseException):
                run.report.items.append(self._failed(item, content))
                continue
            try:
                result = await self._write(item, content, doc, last)
            except LedgerError as exc:
                result = self._failed(item, exc)
            run.report.items.append(result)
        for item in listing.deleted:
            run.seen.discard(item.external_id)
            run.report.items.append(await self._delete_item(item))

    async def _document(self, item: SourceItem) -> Document | None:
        try:
            return await self.ledger.get_document(
                self.key(item), self.policy.scope_for(item)
            )
        except NotFound:
            return None

    async def _last_synced(self, doc: Document) -> Version | None:
        """The newest version written from this source."""
        versions = await self.ledger.versions(doc.id, doc.scope)
        synced = [v for v in versions if _revision(v) is not None]
        return max(synced, key=lambda v: v.number, default=None)

    async def _write(
        self,
        item: SourceItem,
        content: SourceContent,
        doc: Document | None,
        last: Version | None,
    ) -> ItemResult:
        p = self.policy
        body, segmenter = (
            (content.pieces, ExternalChunks())
            if content.pieces is not None
            else (content.text, p.segmenter)
        )
        effective = self._effective_from(item, content)
        meta = {SOURCE: _source_meta(item, content)}
        draft = p.publish == Publish.DRAFT
        if doc is None:
            scope = p.scope_for(item)
            _, v = await self.ledger.create_document(
                self.key(item),
                item.title or item.external_id,
                body,
                effective_from=effective,
                kind=p.kind,
                scope=scope,
                metadata={SOURCE: self._document_meta(item)},
                segmenter=segmenter,
                author=content.author or p.author,
                note=content.note or f"synced from {self.connector.name}",
                source=self.connector.name,
                draft=draft,
                version_metadata=meta,
            )
            return self._result(item, Outcome.CREATED, v.id)
        note = None
        head = await self.ledger.head(doc.id, doc.scope)
        floor = max(
            (v.effective_from for v in (head, last) if v is not None), default=None
        )
        if floor is not None and effective < floor:
            note = (
                f"effective_from {effective} is before {floor}: recorded from {floor}"
            )
            effective = floor
        kwargs: dict[str, Any] = {
            "effective_from": effective,
            "scope": doc.scope,
            "segmenter": segmenter,
            "author": content.author or p.author,
            "note": content.note or f"synced from {self.connector.name}",
            "source": self.connector.name,
            "draft": draft,
            "metadata": meta,
        }
        try:
            v = await self.ledger.ingest(
                doc.id, body, since=last.id if last else None, **kwargs
            )
        except MergeConflict as exc:
            if p.on_conflict == OnConflict.SOURCE_WINS:
                v = await self.ledger.ingest(doc.id, body, **kwargs)
                note = "conflicted with a ledger edit: the source's text was kept"
            elif p.on_conflict == OnConflict.LEDGER_WINS:
                return self._result(
                    item, Outcome.UNCHANGED, None, note=f"ledger edit kept: {exc}"
                )
            else:
                return self._result(item, Outcome.CONFLICTED, None, error=str(exc))
        if v is None:  # a new revision with the same text
            return self._result(item, Outcome.UNCHANGED, None, note=note)
        return self._result(item, Outcome.UPDATED, v.id, note=note)

    def _effective_from(self, item: SourceItem, content: SourceContent) -> date:
        today = self.ledger.clock.today()
        modified = item.modified_at.date() if item.modified_at else None
        how = self.policy.effective_from
        if how == EffectiveFrom.FIELD:
            return content.effective_from or modified or today
        if how == EffectiveFrom.SOURCE_MODIFIED:
            return modified or today
        return today

    def _document_meta(self, item: SourceItem) -> dict[str, Any]:
        out = {"connector": self.connector.name, "external_id": item.external_id}
        if item.url:
            out["url"] = item.url
        return out

    # -- deletions ----------------------------------------------------------------

    async def _deleted_since_last(self, run: _Run) -> None:
        """After a complete listing: this connector's documents not listed."""
        scopes: set[str | None] = (
            {self.policy.scope} if not callable(self.policy.scope) else set()
        )
        docs: list[Document] = []
        if scopes:
            for scope in scopes:
                docs += await self.ledger.documents(scope)
        else:  # a scope per item: every scope's documents
            docs = await self.ledger.store.list_documents()
        for doc in docs:
            src = doc.metadata.get(SOURCE) or {}
            if src.get("connector") != self.connector.name:
                continue
            if src.get("external_id") in run.seen:
                continue
            if await self._retired(doc):
                continue
            item = SourceItem(external_id=src.get("external_id", ""), revision="")
            run.report.items.append(await self._delete_item(item, doc))

    async def _retired(self, doc: Document) -> bool:
        last = await self._last_synced(doc)
        return last is None or (last.metadata.get(SOURCE) or {}).get("deleted", False)

    async def _delete_item(
        self, item: SourceItem, doc: Document | None = None
    ) -> ItemResult:
        p = self.policy
        try:
            doc = doc or await self._document(item)
            if doc is None or p.on_delete == OnDelete.KEEP:
                return self._result(item, Outcome.UNCHANGED, None, key=_key(doc))
            if await self._retired(doc):
                return self._result(item, Outcome.UNCHANGED, None, key=doc.key)
            if p.on_delete == OnDelete.WITHDRAW:
                # the first synced version and, by cascade, all that follow
                versions = await self.ledger.versions(doc.id, doc.scope)
                first = min(
                    (v for v in versions if _revision(v) is not None and v.is_live),
                    key=lambda v: v.number,
                )
                out = await self.ledger.withdraw(
                    first.id, "deleted at source", by=p.author, cascade=True
                )
                return self._result(
                    item, Outcome.DELETED, out[0].id if out else None, key=doc.key
                )
            # RETIRE: from the day it was deleted, the document holds no text
            on = item.modified_at.date() if item.modified_at else None
            on = on or self.ledger.clock.today()
            head = await self.ledger.head(doc.id, doc.scope)
            if head is not None and on < head.effective_from:
                on = head.effective_from
            v = await self.ledger.ingest(
                doc.id,
                "",
                effective_from=on,
                scope=doc.scope,
                author=p.author,
                note=f"deleted at {self.connector.name}",
                source=self.connector.name,
                draft=p.publish == Publish.DRAFT,
                metadata={SOURCE: {"deleted": True, **_source_meta(item, None)}},
                # an expiry carried over from the head must not let the old
                # text show through again once it passes
                on_expiry=ExpiryFallback.NONE,
            )
            return self._result(item, Outcome.DELETED, v.id if v else None, key=doc.key)
        except LedgerError as exc:
            return self._failed(item, exc, key=_key(doc))

    # -- results ----------------------------------------------------------------

    def _result(
        self,
        item: SourceItem,
        outcome: Outcome,
        version_id: str | None,
        *,
        key: str | None = None,
        error: str | None = None,
        note: str | None = None,
    ) -> ItemResult:
        return ItemResult(
            key=key or self.key(item),
            external_id=item.external_id,
            outcome=outcome,
            revision=item.revision,
            version_id=version_id,
            error=error,
            note=note,
        )

    def _failed(
        self, item: SourceItem, exc: BaseException, key: str | None = None
    ) -> ItemResult:
        logger.warning(
            "source item failed",
            extra=log_extra(
                connector=self.connector.name,
                item=item.external_id,
                error_type=type(exc).__name__,
            ),
        )
        return self._result(
            item, Outcome.FAILED, None, key=key, error=f"{type(exc).__name__}: {exc}"
        )


def _revision(v: Version) -> str | None:
    src = v.metadata.get(SOURCE)
    return src.get("revision") if isinstance(src, Mapping) else None


def _key(doc: Document | None) -> str | None:
    return doc.key if doc else None


def _source_meta(item: SourceItem, content: SourceContent | None) -> dict[str, Any]:
    out: dict[str, Any] = {"revision": item.revision}
    if item.modified_at:
        out["modified_at"] = item.modified_at.isoformat()
    if content is not None and content.metadata:
        out["metadata"] = dict(content.metadata)
    return out
