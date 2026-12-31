"""The MCP tools as plain async functions over a Ledger (no MCP dependency).

`recensio.mcp.server.build_server` registers these on an MCP server; they
can also be called directly (tests, other agent frameworks). Every result is
a JSON-ready dict. Dates are ISO strings: `YYYY-MM-DD` for valid time
(`as_of`, `effective_from`), and a full ISO datetime (or a date, meaning the
end of that day, UTC) for transaction time (`known_at`).
"""

import inspect
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Any, Awaitable, Callable, Literal

from pydantic import Field

from recensio.attest import attest as make_bundle
from recensio.dag import LedgerError
from recensio.impact import SavedQuery, impact
from recensio.ledger import Edit, Ledger, NotFound
from recensio.lifecycle import is_live
from recensio.lint import Finding, LintRule, Severity, rule_names
from recensio.model import Document, Resolution, SegmentView, Slot, Version
from recensio.records import Record
from recensio.retrieval.embed import Embedder, HashingEmbedder, cosine
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import Pipeline

ScopeResolver = Callable[[str | None], str | None | Awaitable[str | None]]

# Parameter types, with the descriptions agents see in the tool schemas.
DocumentRef = Annotated[str, Field(description="Document id or key")]
AsOfArg = Annotated[
    str | None,
    Field(
        description=(
            "Valid-time date YYYY-MM-DD: answer with the text in force on this "
            "date (the case's own date, not today, when they differ). Omitted: today."
        )
    ),
]
KnownAtArg = Annotated[
    str | None,
    Field(
        description=(
            "Transaction time, ISO datetime (or YYYY-MM-DD = end of that day, UTC): "
            "answer as the ledger knew things then, ignoring later corrections. "
            "Omitted: now."
        )
    ),
]
ScopeArg = Annotated[
    str | None,
    Field(description="Scope (tenant, team) whose overlays apply. Omitted: global."),
]
VersionRef = Annotated[
    str, Field(description="Version id, or its number in the document (e.g. 3 or v3)")
]


class ToolInputError(LedgerError):
    """A tool argument the agent can correct (bad date, unknown version...)."""


def parse_date(value: str | date | None, name: str) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value[:10])
    except ValueError as e:
        raise ToolInputError(f"{name}: expected YYYY-MM-DD, got {value!r}") from e


def parse_datetime(value: str | datetime | None, name: str) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif len(value) == 10:
        d = parse_date(value, name)
        assert d is not None
        dt = datetime.combine(d, time.max, tzinfo=timezone.utc)
    else:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as e:
            raise ToolInputError(
                f"{name}: expected an ISO datetime, got {value!r}"
            ) from e
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def document_json(d: Document) -> dict[str, Any]:
    return {
        "id": d.id,
        "key": d.key,
        "title": d.title,
        "kind": d.kind,
        "scope": d.scope,
    }


def version_json(v: Version) -> dict[str, Any]:
    return {
        "id": v.id,
        "number": v.number,
        "parents": list(v.parents),
        "effective_from": _iso(v.effective_from),
        "published_at": _iso(v.published_at),
        "status": v.status,
        "scope": v.scope,
        "author": v.author,
        "note": v.note,
        "source": v.source,
        "added": v.added,
        "removed": v.removed,
        "moved": v.moved,
        "withdrawn_at": _iso(v.withdrawn_at),
        "withdrawn_reason": v.withdrawn_reason,
        "expires_on": _iso(v.expires_on),
        "on_expiry": v.on_expiry,
        "links": [link.model_dump(mode="json") for link in v.links],
        "slots": [slot_json(x) for x in v.slots],
    }


def slot_json(s: Slot) -> dict[str, Any]:
    return s.model_dump(mode="json")


def hit_json(h: Hit) -> dict[str, Any]:
    return {
        "id": h.id,
        "text": h.text,
        "score": round(h.score, 6),
        "document_id": h.document_id,
        "document_key": h.document_key,
        "segment_id": h.segment_id,
        "version_id": h.version_id,
        "version_number": h.version_number,
        "valid_from": _iso(h.valid_from),
        "valid_to": _iso(h.valid_to),
        "start": h.start,
        "end": h.end,
        "window_of": h.window_of,
        "scope": h.scope,
        "why": list(h.why),
        "paths": [list(p) for p in h.paths],
        "slot": slot_json(h.slot) if h.slot else None,
    }


def record_json(r: Record) -> dict[str, Any]:
    return {
        "id": r.id,
        "text": r.text,
        "document_key": r.document_key,
        "segment_id": r.segment_id,
        "version_id": r.version_id,
        "version_number": r.version_number,
        "valid_from": _iso(r.valid_from),
        "valid_to": _iso(r.valid_to),
        "scope": r.scope,
    }


def segment_json(s: SegmentView) -> dict[str, Any]:
    return {
        "segment_id": s.segment_id,
        "text": s.text,
        "since_version": s.since_number,
        "since_effective_from": _iso(s.since_effective_from),
    }


def resolution_json(r: Resolution) -> dict[str, Any]:
    return {
        "found": True,
        "document": document_json(r.document),
        "version": version_json(r.version),
        "as_of": _iso(r.as_of),
        "known_at": _iso(r.known_at),
        "scope": r.scope,
        "segments": [segment_json(s) for s in r.segments],
        "text": r.text,
        "merged_with_version": r.merged_with.number if r.merged_with else None,
        "overlay_conflict": r.conflict,
        "compacted": r.compacted,
    }


async def scope_counts(ledger: Ledger) -> dict[str | None, int]:
    """Documents per scope in the store (None: unscoped, seen by every scope)."""
    counts: dict[str | None, int] = {}
    for d in await ledger.store.list_documents():
        counts[d.scope] = counts.get(d.scope, 0) + 1
    return counts


def _live(v: Version) -> bool:
    return is_live(v)


class RecensioTools:
    """The handlers behind the MCP server, one method per tool."""

    def __init__(
        self,
        ledger: Ledger,
        *,
        scope_resolver: ScopeResolver | None = None,
        read_only: bool = True,
        attest_key: bytes | str | None = None,
        pipeline: Pipeline | None = None,
        max_segments: int = 20,
        embedder: Embedder | None = None,
    ) -> None:
        self.ledger = ledger
        self.embedder = embedder or HashingEmbedder()
        self.scope_resolver = scope_resolver
        self.read_only = read_only
        self._attest_key = attest_key
        self.pipeline = pipeline
        self.max_segments = max_segments

    # -- helpers ---------------------------------------------------------------

    async def scope(self, requested: str | None) -> str | None:
        """The scope to use: the resolver's answer, else what the agent asked for."""
        if self.scope_resolver is None:
            return requested or None
        out = self.scope_resolver(requested or None)
        if inspect.isawaitable(out):
            out = await out
        return out

    def today(self) -> date:
        return self.ledger.clock.today()

    async def version(
        self, ref: str, document: str | None = None, scope: str | None = None
    ) -> Version:
        """A version by id, or by number within `document`."""
        ref = str(ref).strip()
        number = ref[1:] if ref[:1] in ("v", "V") else ref
        if number.isdigit() and document is not None:
            for v in await self.ledger.versions(document, scope):
                if v.number == int(number):
                    return v
            raise ToolInputError(f"{document!r} has no version {ref}")
        try:
            return await self.ledger.get_version(ref)
        except NotFound:
            hint = (
                " (pass the document to use version numbers)"
                if number.isdigit()
                else ""
            )
            raise ToolInputError(f"no version {ref!r}{hint}") from None

    async def scope_counts(self) -> dict[str | None, int]:
        """Documents per scope (None: unscoped), as far as this server may show.

        With a scope resolver only what it resolves an empty request to is
        listed (and the unscoped documents every scope sees), so a server
        pinned to one tenant does not reveal the others.
        """
        counts = await scope_counts(self.ledger)
        if self.scope_resolver is None:
            return counts
        use = await self.scope(None)
        return {s: n for s, n in counts.items() if s is None or s == use}

    async def scope_hint(self, use: str | None) -> str | None:
        """Why a call without a scope found nothing, when every document is scoped."""
        if use is not None or self.scope_resolver is not None:
            return None
        counts = await scope_counts(self.ledger)
        named = sorted(s for s in counts if s is not None)
        if counts.get(None) or not named:
            return None
        return f"no unscoped documents; pass scope= one of [{', '.join(named)}]"

    async def document(self, ref: str, use: str | None) -> Document:
        """The document, or NotFound with the scope hint when it applies."""
        try:
            return await self.ledger.get_document(ref, use)
        except NotFound as e:
            hint = await self.scope_hint(use)
            if hint:
                raise NotFound(f"{e}; {hint}") from None
            raise

    def _require_write(self) -> None:
        if self.read_only:
            raise ToolInputError("this server is read-only")

    # -- read tools ------------------------------------------------------------

    async def search(
        self,
        query: Annotated[
            str,
            Field(
                description=(
                    "What to look for: words, ids, codes. Each hit says why it was "
                    "found (exact, lexical, dense, graph); graph hits carry the "
                    "path of relations that reached them."
                )
            ),
        ],
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        k: Annotated[int, Field(ge=1, le=50, description="How many hits")] = 8,
        scope: ScopeArg = None,
        start_date: Annotated[
            str | None,
            Field(
                description=(
                    "YYYY-MM-DD: search everything in force at some point from this "
                    "date to end_date (give both, and no as_of). Results come as "
                    "lineages instead of hits: a passage and what took its place, "
                    "oldest first, each with its validity dates."
                )
            ),
        ] = None,
        end_date: Annotated[
            str | None,
            Field(description="YYYY-MM-DD, inclusive end of the start_date range"),
        ] = None,
    ) -> dict[str, Any]:
        if start_date or end_date:
            return await self._search_range(
                query, as_of, known_at, k, scope, start_date, end_date
            )
        on = parse_date(as_of, "as_of") or self.today()
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        hits = await self.ledger.search(
            query, k, as_of=on, scope=use, known_at=known, pipeline=self.pipeline
        )
        out: dict[str, Any] = {
            "query": query,
            "as_of": on.isoformat(),
            "known_at": _iso(known),
            "scope": use,
            "hits": [hit_json(h) for h in hits],
        }
        if not hits and use is None and self.scope_resolver is None:
            searched = await self._every_scope(query, k, on, known)
            if searched is not None:
                out.update(searched)
                return out
        return await self._hinted(out, not hits, use)

    async def _search_range(
        self,
        query: str,
        as_of: str | None,
        known_at: str | None,
        k: int,
        scope: str | None,
        start_date: str | None,
        end_date: str | None,
    ) -> dict[str, Any]:
        start = parse_date(start_date, "start_date")
        end = parse_date(end_date, "end_date")
        if start is None or end is None:
            raise ToolInputError("a date range needs both start_date and end_date")
        if end < start:
            raise ToolInputError("end_date is before start_date")
        if as_of:
            raise ToolInputError("give as_of or a start_date/end_date range, not both")
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        lineages = await self.ledger.search_range(
            query, start, end + timedelta(days=1), k, scope=use, known_at=known
        )
        out: dict[str, Any] = {
            "query": query,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "known_at": _iso(known),
            "scope": use,
            "lineages": [
                {
                    "document_id": li.document_id,
                    "document_key": li.document_key,
                    "score": round(li.score, 6),
                    "records": [record_json(r) for r in li.records],
                }
                for li in lineages
            ],
        }
        return await self._hinted(out, not lineages, use)

    async def _every_scope(
        self, query: str, k: int, on: date, known: datetime | None
    ) -> dict[str, Any] | None:
        """No scope was given and every document is scoped: search every scope.

        Each scope is searched on its own (its own in-force snapshot) and the
        hits are ranked by the embedder's similarity to the query (fusion
        scores do not compare across scopes); each hit names its scope.
        """
        counts = await scope_counts(self.ledger)
        named = sorted(s for s in counts if s is not None)
        if not named or counts.get(None):
            return None
        merged: list[Hit] = []
        for s in named:
            merged += await self.ledger.search(
                query, k, as_of=on, scope=s, known_at=known, pipeline=self.pipeline
            )
        # Scores are only comparable within one scope (fusion ranks), so the
        # merged hits are ordered by how close each passage is to the query.
        if merged:
            q, *vs = await self.embedder.embed([query] + [h.text for h in merged])
            near = {id(h): cosine(q, v) for h, v in zip(merged, vs)}
            merged.sort(key=lambda h: near[id(h)], reverse=True)
        top = merged[:k]
        found: dict[str, int] = {}
        for h in top:
            found[str(h.scope)] = found.get(str(h.scope), 0) + 1
        return {
            "scope": None,
            "scopes_searched": named,
            "hits_per_scope": found,
            "note": "no scope given: searched every scope and ranked the hits by "
            "similarity to the query; "
            "pass scope= to search one",
            "hits": [hit_json(h) for h in top],
        }

    async def _hinted(
        self, out: dict[str, Any], empty: bool, use: str | None
    ) -> dict[str, Any]:
        hint = await self.scope_hint(use) if empty else None
        if hint:
            out["hint"] = hint
        return out

    async def resolve_document(
        self,
        document: DocumentRef,
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        on = parse_date(as_of, "as_of") or self.today()
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        await self.document(document, use)
        r = await self.ledger.resolve(document, on, use, known)
        if r is None:
            return {
                "found": False,
                "as_of": on.isoformat(),
                "known_at": _iso(known),
                "reason": f"no version of {document!r} was in force on {on.isoformat()}",
            }
        slots = await self.ledger.slots(document, on, use, known)
        return {**resolution_json(r), "slots": [slot_json(x) for x in slots.values()]}

    async def get_slots(
        self,
        document: DocumentRef,
        names: Annotated[
            list[str] | None,
            Field(description="Slot names to read. Omitted: every slot in force."),
        ] = None,
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        on = parse_date(as_of, "as_of") or self.today()
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        doc = await self.document(document, use)
        slots = await self.ledger.slots(doc.id, on, use, known)
        missing = [n for n in names or () if n not in slots]
        out = {
            "document": document_json(doc),
            "as_of": on.isoformat(),
            "known_at": _iso(known),
            "slots": [
                slot_json(x) for n, x in slots.items() if names is None or n in names
            ],
            "missing": missing,
        }
        if missing:
            out["hint"] = (
                "No slot by that name is in force on that date. Slots in force: "
                + (", ".join(slots) or "none")
                + ". Try resolve_document for the text."
            )
        return out

    async def document_links(
        self,
        document: Annotated[
            str | None,
            Field(
                description=(
                    "Document id or key: its links and backlinks. Omitted: the "
                    "stale links of every document."
                )
            ),
        ] = None,
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        on = parse_date(as_of, "as_of") or self.today()
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        stale = await self.ledger.stale(on, use, known)
        out: dict[str, Any] = {"as_of": on.isoformat(), "known_at": _iso(known)}
        if document is None:
            out["stale"] = [x.model_dump(mode="json") for x in stale]
            return out
        doc = await self.document(document, use)
        out["document"] = document_json(doc)
        out["links"] = [
            x.model_dump(mode="json")
            for x in await self.ledger.links(doc.id, on, use, known)
        ]
        out["backlinks"] = [
            x.model_dump(mode="json")
            for x in await self.ledger.backlinks(doc.id, on, use, known)
        ]
        out["stale"] = [
            x.model_dump(mode="json")
            for x in stale
            if x.document_id == doc.id or x.link.target == doc.key
        ]
        return out

    async def document_history(
        self, document: DocumentRef, scope: ScopeArg = None
    ) -> dict[str, Any]:
        use = await self.scope(scope)
        doc = await self.document(document, use)
        versions = await self.ledger.versions(doc.id, use)
        head = await self.ledger.head(doc.id, use)
        pins = await self.ledger.pins(doc.id)
        numbers = {v.id: v.number for v in versions}
        return {
            "document": document_json(doc),
            "head_version": head.number if head else None,
            "versions": [version_json(v) for v in versions],
            "pins": [
                {
                    "version": numbers.get(p.version_id),
                    "version_id": p.version_id,
                    "reason": p.reason,
                    "ref": p.ref,
                    "created_at": _iso(p.created_at),
                }
                for p in pins
                if p.version_id in numbers
            ],
        }

    async def diff_versions(
        self,
        document: DocumentRef,
        from_version: Annotated[
            str, Field(description="Older version: id or number (e.g. 2)")
        ],
        to_version: Annotated[
            str, Field(description="Newer version: id or number (e.g. 3)")
        ],
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        use = await self.scope(scope)
        doc = await self.document(document, use)
        a = await self.version(from_version, doc.id, use)
        b = await self.version(to_version, doc.id, use)
        if a.document_id != doc.id or b.document_id != doc.id:
            raise ToolInputError(f"both versions must belong to {doc.key!r}")
        d = await self.ledger.diff(a.id, b.id)
        return {
            "document": document_json(doc),
            "from": version_json(a),
            "to": version_json(b),
            "added": [segment_json(s) for s in d.added],
            "removed": [segment_json(s) for s in d.removed],
            "moved": [segment_json(s) for s in d.moved],
            "unchanged": d.unchanged,
            "slots": [
                {
                    "name": c.name,
                    "before": slot_json(c.before) if c.before else None,
                    "after": slot_json(c.after) if c.after else None,
                }
                for c in d.slots
            ],
        }

    async def list_scopes(self) -> dict[str, Any]:
        counts = await self.scope_counts()
        return {
            "scopes": [
                {"scope": s, "documents": counts[s]}
                for s in sorted(c for c in counts if c is not None)
            ],
            "unscoped_documents": counts.get(None, 0),
        }

    async def list_documents(
        self,
        scope: ScopeArg = None,
        kind: Annotated[
            str | None, Field(description="Only documents of this kind")
        ] = None,
        key_prefix: Annotated[
            str | None, Field(description="Only documents whose key starts with this")
        ] = None,
        effective_since: Annotated[
            str | None,
            Field(
                description=(
                    "YYYY-MM-DD: only documents with a version that came into force "
                    "on or after this date (and on or before effective_until), "
                    "e.g. the release notes of a period"
                )
            ),
        ] = None,
        effective_until: Annotated[
            str | None,
            Field(description="YYYY-MM-DD, inclusive end of that range"),
        ] = None,
        limit: Annotated[
            int, Field(ge=1, le=500, description="Page size (with offset)")
        ] = 50,
        offset: Annotated[int, Field(ge=0, description="Documents to skip")] = 0,
    ) -> dict[str, Any]:
        since = parse_date(effective_since, "effective_since")
        until = parse_date(effective_until, "effective_until")
        if since and until and until < since:
            raise ToolInputError("effective_until is before effective_since")
        use = await self.scope(scope)
        docs = await self.ledger.documents(use, kind=kind)
        if key_prefix:
            docs = [d for d in docs if d.key.startswith(key_prefix)]
        by_doc: dict[str, list[Version]] = {}
        wanted = {d.id for d in docs}
        for v in await self.ledger.store.list_all_versions():
            if v.document_id in wanted and (v.scope is None or v.scope == use):
                by_doc.setdefault(v.document_id, []).append(v)
        rows = []
        for d in docs:
            versions = by_doc.get(d.id, [])
            dates = [v.effective_from for v in versions if _live(v)]
            if (since or until) and not any(
                (since is None or since <= e) and (until is None or e <= until)
                for e in dates
            ):
                continue
            rows.append(
                {
                    **document_json(d),
                    "versions": len(versions),
                    "latest_effective_from": _iso(max(dates)) if dates else None,
                }
            )
        out: dict[str, Any] = {
            "scope": use,
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "documents": rows[offset : offset + limit],
        }
        return await self._hinted(out, not rows, use)

    async def what_changed(
        self,
        since_date: Annotated[
            str, Field(description="Start date YYYY-MM-DD, inclusive")
        ],
        until_date: Annotated[
            str | None,
            Field(description="End date YYYY-MM-DD, inclusive. Omitted: today."),
        ] = None,
        scope: ScopeArg = None,
        by: Annotated[
            Literal["effective", "published"],
            Field(
                description=(
                    '"effective": versions that came into force in the range (valid '
                    'time). "published": versions published or withdrawn in the range '
                    "(when the ledger learned of them, which can be later or earlier)."
                )
            ),
        ] = "effective",
        include_text: Annotated[
            bool, Field(description="Include the added and removed text of each change")
        ] = True,
    ) -> dict[str, Any]:
        # Public API only: walks every visible document's versions. A
        # (date -> version) index in the store would make this a range scan.
        start = parse_date(since_date, "since_date")
        end = parse_date(until_date, "until_date") or self.today()
        assert start is not None
        if end < start:
            raise ToolInputError("until_date is before since_date")
        use = await self.scope(scope)
        changes: list[dict[str, Any]] = []
        for doc in await self.ledger.documents(use):
            versions = await self.ledger.versions(doc.id, use)
            for v in versions:
                events = self._events(v, by, start, end)
                for event, when in events:
                    item = {
                        "event": event,
                        "date": when.isoformat(),
                        "document": document_json(doc),
                        "version": version_json(v),
                    }
                    if include_text and event != "withdrawn":
                        item.update(await self._change_text(v))
                    changes.append(item)
        changes.sort(
            key=lambda c: (c["date"], c["document"]["key"], c["version"]["number"])
        )
        out = {
            "since_date": start.isoformat(),
            "until_date": end.isoformat(),
            "by": by,
            "scope": use,
            "changes": changes,
        }
        return await self._hinted(out, not changes, use)

    async def bisect_answer(
        self,
        contains: Annotated[
            str,
            Field(
                description=(
                    "Text to look for in the answer (case-insensitive). The bisect "
                    "finds where its presence changes; each flip carries the "
                    "versions on each side (author, note) and, for a document, the "
                    "text added and removed."
                )
            ),
        ],
        document: Annotated[
            str | None,
            Field(description="Document id or key to resolve. Give this or query."),
        ] = None,
        query: Annotated[
            str | None, Field(description="Search to run. Give this or document.")
        ] = None,
        over: Annotated[
            Literal["valid", "known"],
            Field(
                description=(
                    '"valid": over the dates the text in force changes (as known '
                    'now, or at known_at). "known": over the moments the ledger '
                    "learned of changes (publications, withdrawals), for the text "
                    "in force on as_of: finds the late correction that changed an "
                    "answer."
                )
            ),
        ] = "valid",
        since: Annotated[
            str | None,
            Field(
                description=(
                    "Start of the range: YYYY-MM-DD over valid time, an ISO "
                    "datetime over known time. Omitted: the first change."
                )
            ),
        ] = None,
        until: Annotated[
            str | None,
            Field(description="End of the range, inclusive, as for since."),
        ] = None,
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        scope: ScopeArg = None,
        k: Annotated[int, Field(ge=1, le=50, description="Hits per search")] = 8,
        every_flip: Annotated[
            bool,
            Field(
                description=(
                    "Check every change point and return every flip, not just "
                    "the first (for answers that change more than once)"
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        if (document is None) == (query is None):
            raise ToolInputError("give exactly one of document and query")
        use = await self.scope(scope)
        doc = await self.document(document, use) if document is not None else None
        needle = contains.casefold()
        if over == "valid":
            parse: Callable[[Any, str], Any] = parse_date
            point_args: dict[str, Any] = {
                "known_at": parse_datetime(known_at, "known_at")
            }
        else:
            parse = parse_datetime
            point_args = {"as_of": parse_date(as_of, "as_of") or self.today()}

        def check(answer: Any) -> bool:
            if isinstance(answer, Resolution):
                return needle in answer.text.casefold()
            return any(needle in h.text.casefold() for h in answer or [])

        result = await self.ledger.bisect(
            check,
            document=doc.id if doc else None,
            query=query,
            k=k,
            over=over,
            start=parse(since, "since"),
            end=parse(until, "until"),
            scope=use,
            exhaustive=every_flip,
            **point_args,
        )
        flips = []
        for f in result.flips:
            item: dict[str, Any] = {
                "before": _iso(f.before),
                "after": _iso(f.after),
                "contains_after": f.passed_after,
                "versions_before": [version_json(v) for v in f.versions_before],
                "versions_after": [version_json(v) for v in f.versions_after],
            }
            if f.diff is not None:
                item["added"] = [segment_json(s) for s in f.diff.added]
                item["removed"] = [segment_json(s) for s in f.diff.removed]
            flips.append(item)
        out = {
            "contains": contains,
            "over": over,
            "document": document_json(doc) if doc else None,
            "query": query,
            "scope": use,
            "change_points": result.points,
            "probes": result.steps,
            "contains_at_start": result.baseline,
            "flips": flips,
        }
        return await self._hinted(out, not result.points, use)

    async def lint_timeline(
        self,
        document: Annotated[
            str | None,
            Field(
                description=(
                    "Document id or key to check. Omitted: every document the "
                    "scope sees."
                )
            ),
        ] = None,
        scope: ScopeArg = None,
        rules: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Rules to run, by name. Omitted: all. Built in: "
                    + ", ".join(r.value for r in LintRule)
                    + ". Each finding has a severity (error, warning, info), the "
                    "versions involved, what it does to answers and a fix hint."
                )
            ),
        ] = None,
    ) -> dict[str, Any]:
        use = await self.scope(scope)
        doc = await self.document(document, use) if document is not None else None
        findings = await self.ledger.lint(
            use, document=doc.id if doc else None, rules=rules
        )
        counts = {s.value: 0 for s in Severity}
        for f in findings:
            counts[f.severity.value] += 1
        out = {
            "document": document_json(doc) if doc else None,
            "scope": use,
            "rules": list(rules) if rules is not None else list(rule_names()),
            "counts": counts,
            "findings": [await self._finding_json(f) for f in findings],
        }
        return await self._hinted(out, not findings, use)

    async def _finding_json(self, f: Finding) -> dict[str, Any]:
        versions = [await self.ledger.get_version(v) for v in f.versions]
        return {
            "rule": str(f.rule),
            "severity": f.severity.value,
            "documents": list(f.documents),
            "versions": [{"id": v.id, "number": v.number} for v in versions],
            "message": f.message,
            "hint": f.hint,
        }

    @staticmethod
    def _events(v: Version, by: str, start: date, end: date) -> list[tuple[str, date]]:
        if by == "effective":
            live = is_live(v)
            if live and start <= v.effective_from <= end:
                return [("in_force", v.effective_from)]
            return []
        out = []
        if v.published_at and start <= v.published_at.date() <= end:
            out.append(("published", v.published_at.date()))
        if v.withdrawn_at and start <= v.withdrawn_at.date() <= end:
            out.append(("withdrawn", v.withdrawn_at.date()))
        return out

    async def _change_text(self, v: Version) -> dict[str, Any]:
        if not v.parents:
            views = await self.ledger.materialise(v.id)
            added, removed = views, []
        else:
            d = await self.ledger.diff(v.parents[0], v.id)
            added, removed = d.added, d.removed
        n = self.max_segments
        return {
            "added_text": [s.text for s in added[:n]],
            "removed_text": [s.text for s in removed[:n]],
            "truncated": len(added) > n or len(removed) > n,
        }

    async def impact(
        self,
        document: DocumentRef,
        version: Annotated[
            str, Field(description="The draft (or version) to analyse: id or number")
        ],
        saved_queries: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Queries to re-run the day before and the day the version takes "
                    "effect, to see whether their top results change"
                )
            ),
        ] = None,
        hops: Annotated[
            int,
            Field(
                ge=0,
                le=3,
                description=(
                    "Graph walk depth: related rules and passages this many hops "
                    "away, as of the version's effective date. Pinned decisions "
                    "come with their reasons and references, to re-check."
                ),
            ),
        ] = 2,
        k: Annotated[int, Field(ge=1, le=20, description="Top-k per saved query")] = 5,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        use = await self.scope(scope)
        doc = await self.document(document, use)
        v = await self.version(version, doc.id, use)
        report = await impact(
            self.ledger,
            doc.id,
            v.id,
            scope=use,
            saved_queries=[SavedQuery(text=q, k=k) for q in saved_queries or ()],
            hops=hops,
            pipeline=self.pipeline,
        )
        out = report.model_dump(mode="json")
        out["summary"] = report.summary()
        return out

    async def attest(
        self,
        query: Annotated[str, Field(description="The question the evidence answers")],
        as_of: AsOfArg = None,
        known_at: KnownAtArg = None,
        k: Annotated[int, Field(ge=1, le=50, description="How many hits")] = 5,
        scope: ScopeArg = None,
        subject: Annotated[
            str | None,
            Field(
                description=(
                    "What the evidence is for: a case, ticket or decision id. Store "
                    "the bundle with that decision, so the text relied on can be "
                    "verified later."
                )
            ),
        ] = None,
    ) -> dict[str, Any]:
        on = parse_date(as_of, "as_of") or self.today()
        known = parse_datetime(known_at, "known_at")
        use = await self.scope(scope)
        hits = await self.ledger.search(
            query, k, as_of=on, scope=use, known_at=known, pipeline=self.pipeline
        )
        bundle = await make_bundle(
            hits,
            self.ledger,
            subject=subject,
            query=query,
            as_of=on,
            known_at=known,
            scope=use,
            key=self._attest_key,
        )
        return bundle.model_dump(mode="json")

    # -- write tools (only when read_only=False) --------------------------------

    async def ingest(
        self,
        document: DocumentRef,
        text: Annotated[
            str, Field(description="The full revised text of the document")
        ],
        effective_from: Annotated[
            str, Field(description="Date YYYY-MM-DD from which this text is in force")
        ],
        title: Annotated[
            str | None,
            Field(
                description=(
                    "Creates the document under this title if it does not exist"
                )
            ),
        ] = None,
        note: Annotated[str, Field(description="Why it changed")] = "",
        source: Annotated[str, Field(description="Where the text came from")] = "",
        draft: Annotated[
            bool,
            Field(
                description=(
                    "Store as a draft (not in force until published), to stage a "
                    "change for review with impact"
                )
            ),
        ] = False,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        self._require_write()
        use = await self.scope(scope)
        eff = parse_date(effective_from, "effective_from")
        try:
            doc = await self.ledger.get_document(document, use)
        except NotFound:
            if not title:
                raise ToolInputError(
                    f"no document {document!r}; pass a title to create it"
                ) from None
            doc, v = await self.ledger.create_document(
                document,
                title,
                text,
                effective_from=eff or self.today(),
                scope=use,
                note=note,
                source=source,
                draft=draft,
                author="agent",
            )
            return {"created": True, "unchanged": False, "version": version_json(v)}
        v = await self.ledger.ingest(
            doc.id,
            text,
            effective_from=eff,
            scope=use,
            note=note,
            source=source,
            draft=draft,
            author="agent",
        )
        if v is None:
            return {"created": False, "unchanged": True, "version": None}
        return {"created": False, "unchanged": False, "version": version_json(v)}

    async def publish_ops(
        self,
        document: DocumentRef,
        ops: Annotated[
            list[dict[str, Any]] | None,
            Field(
                description=(
                    'Edits applied in order: {"op": "add", "text", "after": segment_id '
                    'or null for the top}, {"op": "remove", "segment_id"}, {"op": "edit", '
                    '"segment_id", "text"}. Segment ids come from resolve_document.'
                )
            ),
        ] = None,
        effective_from: Annotated[
            str | None,
            Field(description="Date YYYY-MM-DD the new version is in force from"),
        ] = None,
        parent_version: Annotated[
            str | None, Field(description="Version the ops apply to. Omitted: the head")
        ] = None,
        draft_version: Annotated[
            str | None,
            Field(
                description=(
                    "Publish this existing draft instead (send no ops): id or number"
                )
            ),
        ] = None,
        note: Annotated[str, Field(description="Why it changed")] = "",
        draft: Annotated[
            bool, Field(description="Keep the new version as a draft")
        ] = False,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        self._require_write()
        use = await self.scope(scope)
        doc = await self.document(document, use)
        if draft_version is not None:
            if ops:
                raise ToolInputError("send either ops or draft_version, not both")
            v = await self.version(draft_version, doc.id, use)
            return {"version": version_json(await self.ledger.publish(v.id))}
        if not ops:
            raise ToolInputError("no ops to apply")
        edits = [
            Edit(
                op=o.get("op"),  # type: ignore[arg-type]
                text=o.get("text"),
                segment_id=o.get("segment_id"),
                after=o.get("after"),
                key=o.get("key"),
            )
            for o in ops
        ]
        parent = (
            (await self.version(parent_version, doc.id, use)).id
            if parent_version
            else None
        )
        v = await self.ledger.edit(
            doc.id,
            edits,
            parent=parent,
            effective_from=parse_date(effective_from, "effective_from"),
            scope=use,
            note=note,
            draft=draft,
            author="agent",
        )
        return {"version": version_json(v)}

    async def withdraw(
        self,
        version: VersionRef,
        reason: Annotated[str, Field(description="Why it is withdrawn")],
        document: Annotated[
            str | None, Field(description="Document id or key, to use a version number")
        ] = None,
        cascade: Annotated[
            bool,
            Field(
                description=(
                    "Also withdraw later versions built on it; without it, a "
                    "version with live later versions is refused"
                )
            ),
        ] = False,
        scope: ScopeArg = None,
    ) -> dict[str, Any]:
        self._require_write()
        use = await self.scope(scope)
        doc_id = (
            (await self.ledger.get_document(document, use)).id if document else None
        )
        v = await self.version(version, doc_id, use)
        out = await self.ledger.withdraw(v.id, reason, by="agent", cascade=cascade)
        return {"withdrawn": [version_json(x) for x in out]}


# What agents read: the server instructions (a system prompt) and one
# description per tool. The MCP server and recensio.agent_tools share them.
INSTRUCTIONS = """\
A versioned, point-in-time knowledge base. Documents (policies, contracts,
manuals) are revised over time, and every revision records the date it comes
into force. Dates decide the answer: always pass `as_of` as the date of the
case, event or question you are handling, not today's date, when they differ.
An answer for 28 February and one for 2 March can quote different text.
`known_at` asks what the knowledge base knew at an earlier moment (before a
late correction, say); leave it out to use everything known now.

Start with `search` (or `resolve_document` when you know the document). Cite
the version number and validity dates each hit carries. For an exact value (a
fee, a limit, a number of days) use the slot when there is one: a hit with
`slot` set, or `get_slots`. Use `attest` when the
answer must be auditable later. `list_documents` browses what is there (by
scope, kind, key prefix or the dates versions came into force), and
`list_scopes` lists the scopes.
"""


DESCRIPTIONS = {
    "search": (
        "Find passages in force on a date (as_of) or within a range (start_date "
        "to end_date). Use it first for any question. Hits carry document, "
        "version, validity dates (valid_to null: still in force), scope and why "
        "they matched."
    ),
    "list_scopes": (
        "List the scopes (tenants, teams) documents belong to, with document "
        "counts, and how many documents are unscoped (seen from every scope). "
        "Scoped documents are found only when their scope is passed."
    ),
    "list_documents": (
        "Browse documents by name, kind or date rather than content: key, title, "
        "kind, version count and when the latest version came into force. Filter "
        "and page with the parameters."
    ),
    "resolve_document": (
        "Get one document's full text in force on as_of, segment by segment, "
        "with the version each segment dates from and its slots (exact values). "
        "Use it for the exact wording of a known document. found=false: nothing "
        "was in force yet."
    ),
    "get_slots": (
        "Read a document's exact values (slots: a fee, a limit, a window in days) "
        "in force on as_of, with type and unit. Prefer them to numbers quoted "
        "in text. Search hits that answered from a slot carry it too."
    ),
    "document_links": (
        "A document's links to other documents and the documents that link to "
        "it, on as_of; stale ones are pinned to a version no longer in force. "
        "Without a document: every stale link, to review after a change."
    ),
    "document_history": (
        "List every version of a document (number, effective_from, published_at, "
        "status, note, change counts) and its pins, the decisions that relied on "
        "a version. Use it to see how a rule evolved or find numbers to diff."
    ),
    "diff_versions": (
        "Show what changed between two versions of a document: segments added, "
        "removed and moved, and slots changed. Use it to explain how a rule changed between two "
        "dates; get the version numbers from document_history."
    ),
    "what_changed": (
        "List the changes across all documents in a date range: versions that "
        "came into force, or, with by='published', that were recorded or "
        "withdrawn (late or backdated corrections). Use it for 'what is new "
        "since ...'."
    ),
    "bisect_answer": (
        "Find when an answer changed: the first point where `contains` appears "
        "in or leaves a document's text (document=) or a search's hits "
        "(query=), over valid or known time. Flips name the versions on each "
        "side."
    ),
    "lint_timeline": (
        "Check documents' timelines for problems resolve hides: same-date versions "
        "where neither corrects the other, versions that never applied, pins on "
        "withdrawn versions, stale drafts. Each finding has a severity and a fix "
        "hint."
    ),
    "impact": (
        "Before publishing a draft (or to review a version), see what it would "
        "affect: segments, entities, related rules in the knowledge graph, pinned "
        "decisions it would supersede, and saved_queries whose top results "
        "change. Read-only."
    ),
    "attest": (
        "Search like `search` and return an evidence bundle: the exact passages "
        "with sha256 hashes, versions, validity dates, as_of and known_at, and "
        "a digest (signed if the server has a key). Use it when an answer must "
        "be auditable."
    ),
    "ingest": (
        "Record a revised full text of a document as a new version, in force from "
        "effective_from. Only the changed segments are stored; identical text "
        "records nothing (unchanged=true)."
    ),
    "publish_ops": (
        "Apply precise edits (add, remove, edit segments by id, as returned by "
        "resolve_document) as a new version in force from effective_from, or "
        "publish an existing draft with draft_version."
    ),
    "withdraw": (
        "Withdraw a version that should never have applied: it stops resolving "
        "from now on (an earlier known_at still sees it). This does not delete "
        "history."
    ),
}


READ_TOOLS = (
    "search",
    "list_scopes",
    "list_documents",
    "resolve_document",
    "get_slots",
    "document_links",
    "document_history",
    "diff_versions",
    "what_changed",
    "bisect_answer",
    "lint_timeline",
    "impact",
    "attest",
)
WRITE_TOOLS = ("ingest", "publish_ops", "withdraw")
