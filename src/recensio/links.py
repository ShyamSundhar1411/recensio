"""Document links: what a document links to, what links to it, and which
pinned links are stale, all on a date as known at a time.

A link lives on a version (`Version.links`), so links are bitemporal like the
text: the links of a document on `as_of` are those of its version in force
then. A link pinned to a version of its target is stale once another version
of the target is in force, or none is.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from recensio.errors import LedgerError
from recensio.model import Document, Link, Version
from recensio.resolve import choose

if TYPE_CHECKING:
    from recensio.ledger import Ledger

__all__ = ["Backlink", "StaleLink", "backlinks", "links", "stale"]


class Backlink(BaseModel):
    """A document whose version in force links to the one asked about."""

    document_id: str
    document_key: str
    version_id: str
    version_number: int
    link: Link


class StaleLink(BaseModel):
    """A pinned link whose target has moved on."""

    document_id: str
    document_key: str
    version_id: str
    version_number: int
    link: Link
    target_version_id: str | None = Field(
        None, description="The target's version in force instead (None: none is)"
    )
    target_version_number: int | None = None


async def _in_force(
    ledger: Ledger,
    doc: Document,
    as_of: date | None,
    scope: str | None,
    known_at: datetime | None,
) -> Version | None:
    choice = choose(await ledger._vmap(doc.id), as_of, scope, known_at)
    return choice.primary if choice else None


async def links(
    ledger: Ledger,
    document: str,
    as_of: date | None = None,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> list[Link]:
    doc = await ledger.get_document(document, scope)
    v = await _in_force(ledger, doc, as_of, scope, known_at)
    return list(v.links) if v else []


async def linking(
    ledger: Ledger,
    as_of: date | None,
    scope: str | None,
    known_at: datetime | None,
) -> list[tuple[Document, Version]]:
    out = []
    for doc in await ledger.documents(scope):
        v = await _in_force(ledger, doc, as_of, scope, known_at)
        if v is not None and v.links:
            out.append((doc, v))
    return out


async def backlinks(
    ledger: Ledger,
    document: str,
    as_of: date | None = None,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> list[Backlink]:
    target = await ledger.get_document(document, scope)
    return [
        Backlink(
            document_id=doc.id,
            document_key=doc.key,
            version_id=v.id,
            version_number=v.number,
            link=link,
        )
        for doc, v in await linking(ledger, as_of, scope, known_at)
        for link in v.links
        if link.target == target.key
    ]


async def stale(
    ledger: Ledger,
    as_of: date | None = None,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> list[StaleLink]:
    out = []
    targets: dict[str, Version | None] = {}
    for doc, v in await linking(ledger, as_of, scope, known_at):
        for link in v.links:
            if link.pinned_version is None:
                continue
            if link.target not in targets:
                try:
                    tdoc = await ledger.get_document(link.target, scope)
                except LedgerError:  # no such document
                    targets[link.target] = None
                else:
                    targets[link.target] = await _in_force(
                        ledger, tdoc, as_of, scope, known_at
                    )
            now = targets[link.target]
            if now is not None and now.id == link.pinned_version:
                continue
            out.append(
                StaleLink(
                    document_id=doc.id,
                    document_key=doc.key,
                    version_id=v.id,
                    version_number=v.number,
                    link=link,
                    target_version_id=now.id if now else None,
                    target_version_number=now.number if now else None,
                )
            )
    return out
