"""Studio's JSON API: what the console reads (and, with writes on, two actions).

Mounted under `{prefix}/api`. Read-only unless the host turns writes on, and
then only `publish` (a draft) and `withdraw` (a version), for principals whose
role is "editor". The existing `recensio.fastapi.build_router` is included at
`{prefix}/api/kb` for resolve, versions, diff, search and stats, with every
write route refused.

Responses never carry store URLs, file paths or secrets: reports and golden
sets are addressed by file name inside the configured folder.
"""

import inspect
import json
import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Literal, Mapping

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from recensio.clock import SYSTEM_CLOCK
from recensio.dag import InvalidOps, LedgerError
from recensio.fastapi import build_router
from recensio.filters import And, Cmp, Filter, Or, point_in_time
from recensio.graph import Edge, KnowledgeGraph
from recensio.ledger import Ledger, NotFound
from recensio.lifecycle import is_draft, is_published, is_withdrawn
from recensio.model import Document, Version
from recensio.records import GLOBAL_TAG, OPEN_END, int_date
from recensio.resolve import choose
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import Pipeline, hybrid_graph, linear
from recensio.retrieval.trace import SearchTrace

Role = Literal["viewer", "editor"]
Principal = Any
ScopeResolver = Callable[[Principal, str | None], "str | None | Awaitable[str | None]"]
Roles = Callable[[Principal], "Role | Awaitable[Role]"]

DEFAULT_ATTENTION = r"confirm|placeholder"


async def _maybe(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


@dataclass
class StudioSettings:
    """How a Studio instance behaves. Built by `mount_studio`."""

    read_only: bool = True
    reports_dir: Path | None = None
    golden_file: str = "golden.jsonl"
    attention: str = DEFAULT_ATTENTION
    presets: dict[str, Callable[[], Pipeline]] = field(default_factory=dict)
    edge_sink: Any = None
    demo: bool = False
    store_kind: str = "memory"
    title: str = "Recensio Studio"
    dense_note: str = "in-memory hashing embedder"
    auth_dependency: Callable[..., Any] | None = None
    scope_resolver: ScopeResolver | None = None
    roles: Roles | None = None

    def preset(self, name: str) -> Pipeline:
        factory = self.presets.get(name)
        if factory is None:
            raise HTTPException(422, f"unknown preset {name!r}")
        return factory()


def default_presets(embedder: Any = None, index: Any = None) -> dict:
    made: dict[str, Pipeline] = {}

    def lazy(name: str, build: Callable[[], Pipeline]) -> Callable[[], Pipeline]:
        def get() -> Pipeline:
            if name not in made:
                made[name] = build()
            return made[name]

        return get

    return {
        "hybrid_graph": lazy("hybrid_graph", lambda: hybrid_graph(embedder, index)),
        "linear": lazy("linear", lambda: linear(embedder, index)),
    }


# -- request bodies ------------------------------------------------------------------


class SearchBody(BaseModel):
    query: str
    as_of: date | None = None
    known_at: datetime | None = None
    scope: str | None = None
    k: int = Field(8, ge=1, le=100)
    preset: str = "hybrid_graph"
    weights: dict[str, float] | None = Field(
        None, description="Override the fusion weights for this query"
    )


class TargetIn(BaseModel):
    record: str | None = None
    segment: str | None = None
    document: str | None = None
    version: int | None = None
    text: str | None = None


class GoldenIn(BaseModel):
    id: str | None = None
    query: str
    as_of: date | None = None
    known_at: datetime | None = None
    scope: str | None = None
    k: int | None = None
    expected: list[TargetIn] = Field(default_factory=list)
    must_not: list[TargetIn] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    note: str = ""


class WithdrawIn(BaseModel):
    reason: str = Field(min_length=1)
    cascade: bool = False


# -- helpers --------------------------------------------------------------------------


def render_filter(f: Filter | None) -> str:
    """The point-in-time filter, readable."""
    if f is None:
        return "true"
    if isinstance(f, Cmp):
        return f"{f.field} {f.op} {f.value!r}"
    joiner = " AND " if isinstance(f, And) else " OR "
    assert isinstance(f, (And, Or))
    return "(" + joiner.join(render_filter(i) for i in f.items) + ")"


_WORDS = re.compile(r"\w+")


def duplicate_of(texts: list[str], near: float = 0.9) -> list[tuple[int | None, bool]]:
    """For each text, (rank of the earlier text it repeats, exact?) or (None, False).

    The same rule as the evaluation harness: exact after normalising case and
    whitespace, or a token-set Jaccard similarity of at least `near`.
    """
    norms: list[str] = []
    sets: list[frozenset[str]] = []
    out: list[tuple[int | None, bool]] = []
    for text in texts:
        norm = " ".join(text.casefold().split())
        tokens = frozenset(_WORDS.findall(norm))
        found: tuple[int | None, bool] = (None, False)
        for i, (other_norm, other) in enumerate(zip(norms, sets)):
            if norm == other_norm:
                found = (i + 1, True)
                break
            if tokens and other and len(tokens & other) / len(tokens | other) >= near:
                found = (i + 1, False)
                break
        out.append(found)
        norms.append(norm)
        sets.append(tokens)
    return out


def _channel_config(c: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in ("hops", "decay", "seed_hits", "min_score", "prefilter"):
        if hasattr(c, name):
            out[name] = getattr(c, name)
    embedder = getattr(c, "embedder", None)
    if embedder is not None:
        out["embedder"] = getattr(embedder, "name", type(embedder).__name__)
    if getattr(c, "index", None) is not None:
        out["index"] = type(c.index).__name__
    return out


def _version_out(
    v: Version, pins: Mapping[str, list] | None = None, today: date | None = None
) -> dict:
    d = v.model_dump(mode="json")
    if pins is not None:
        d["pins"] = [p.model_dump(mode="json") for p in pins.get(v.id, [])]
    d["future"] = v.effective_from > (today or SYSTEM_CLOCK.today())
    return d


def _hit_out(h: Hit, text_chars: int | None = None) -> dict:
    d = h.model_dump(mode="json")
    if text_chars is not None and len(d["text"]) > text_chars:
        d["text"] = d["text"][:text_chars] + "…"
    return d


def _node_label(node: str, corpus: Corpus) -> tuple[str, str, dict]:
    """(label, kind, extra) for a graph node."""
    if node.startswith("rec:"):
        r = corpus.records.get(node[4:])
        if r is None:
            return node[4:16], "record", {}
        text = r.text if len(r.text) <= 90 else r.text[:90] + "…"
        return (
            f"{r.document_key} v{r.version_number}",
            "record",
            {
                "text": text,
                "document_key": r.document_key,
                "document_id": r.document_id,
                "version_number": r.version_number,
            },
        )
    kind = node.split(":", 1)[0] if ":" in node else "entity"
    return node, kind, {}


def _edge_out(e: Edge) -> dict:
    return {
        "id": e.id,
        "src": e.src,
        "dst": e.dst,
        "relation": e.relation,
        "record_id": e.record_id,
        "scope": e.scope,
        "valid_from": e.valid_from.isoformat() if e.valid_from else None,
        "valid_to": e.valid_to.isoformat() if e.valid_to else None,
    }


def _valid_on(e: Edge, day: date | None) -> bool:
    if day is None:
        return e.valid_to is None
    return (e.valid_from is None or e.valid_from <= day) and (
        e.valid_to is None or e.valid_to > day
    )


# -- the router -------------------------------------------------------------------------


def build_studio_router(ledger: Ledger, settings: StudioSettings) -> APIRouter:
    s = settings

    async def anonymous() -> Principal:
        return None

    principal_dep = s.auth_dependency or anonymous
    Who = Depends(principal_dep)

    async def resolve_scope(principal: Principal, requested: str | None) -> str | None:
        if s.scope_resolver is None:
            return requested
        return await _maybe(s.scope_resolver(principal, requested))

    async def scope_dep(
        scope: str | None = Query(None, description="Scope to view as"),
        principal: Principal = Who,
    ) -> str | None:
        return await resolve_scope(principal, scope or None)

    async def role_of(principal: Principal) -> Role:
        if s.roles is not None:
            return await _maybe(s.roles(principal))
        return "viewer" if s.read_only else "editor"

    async def require_write(principal: Principal = Who) -> Principal:
        if s.read_only or s.demo:
            raise HTTPException(
                403, "Studio is read-only (start it with --write to enable actions)"
            )
        if await role_of(principal) != "editor":
            raise HTTPException(403, "your role cannot change the knowledge base")
        return principal

    async def deny(request: Request) -> None:
        raise HTTPException(403, "Studio's knowledge API is read-only")

    router = APIRouter(dependencies=[Who])
    Scope = Depends(scope_dep)

    # Corpus cache: building BM25 and the graph is the slow part of a search.
    corpora: OrderedDict[tuple, Corpus] = OrderedDict()

    async def corpus_for(scope: str | None, known_at: datetime | None) -> Corpus:
        key = (scope, known_at, getattr(ledger, "_generation", 0))
        hit = corpora.get(key)
        if hit is not None:
            corpora.move_to_end(key)
            return hit
        c = await ledger.corpus(scope, known_at)
        corpora[key] = c
        while len(corpora) > 6:
            corpora.popitem(last=False)
        return c

    async def visible_docs(scope: str | None) -> list[Document]:
        return await ledger.documents(scope)

    async def doc_or_404(ref: str, scope: str | None) -> Document:
        try:
            return await ledger.get_document(ref, scope)
        except NotFound as e:
            raise HTTPException(404, str(e)) from e

    async def version_or_404(version_id: str, scope: str | None) -> Version:
        try:
            v = await ledger.get_version(version_id)
        except NotFound as e:
            raise HTTPException(404, str(e)) from e
        doc = await ledger.store.get_document(v.document_id)
        if (
            doc is None
            or (doc.scope is not None and doc.scope != scope)
            or (v.scope is not None and v.scope != scope)
        ):
            raise HTTPException(404, f"no version {version_id!r}")
        return v

    def scoped_versions(vs: Iterable[Version], scope: str | None) -> list[Version]:
        return [v for v in vs if v.scope is None or v.scope == scope]

    async def all_scopes() -> list[str]:
        found = {d.scope for d in await ledger.store.list_documents() if d.scope}
        found |= {v.scope for v in await ledger.store.list_all_versions() if v.scope}
        return sorted(found)

    attention_re = re.compile(s.attention, re.IGNORECASE) if s.attention else None

    # -- meta -----------------------------------------------------------------------

    @router.get("/meta")
    async def meta(principal: Principal = Who):
        from recensio import __version__

        scopes = []
        for sc in await all_scopes():
            try:
                if await resolve_scope(principal, sc) == sc:
                    scopes.append(sc)
            except HTTPException:
                continue
        try:
            default_scope = await resolve_scope(principal, None)
        except HTTPException:
            default_scope = scopes[0] if scopes else None
        role = await role_of(principal)
        published = [
            v for v in await ledger.store.list_all_versions() if v.published_at
        ]
        return {
            "title": s.title,
            "version": __version__,
            "read_only": s.read_only or s.demo,
            "can_write": not (s.read_only or s.demo) and role == "editor",
            "role": role,
            "demo": s.demo,
            "store": s.store_kind,
            "scopes": scopes,
            "default_scope": default_scope,
            "reports": s.reports_dir is not None,
            "golden": s.reports_dir is not None and not s.demo,
            "graph_sources": ["derived"] + (["stored"] if s.edge_sink else []),
            "presets": list(s.presets),
            "dense": s.dense_note,
            "attention": s.attention,
            "today": ledger.clock.today().isoformat(),
            "range": {
                "earliest": min((v.effective_from for v in published), default=None),
                "latest": max((v.effective_from for v in published), default=None),
                "first_recorded": min(
                    (v.published_at for v in published), default=None
                ),
                "last_recorded": max((v.published_at for v in published), default=None),
            },
        }

    # -- overview -------------------------------------------------------------------

    def attention_hits(doc: Document, vs: list[Version], head_text: list[str]):
        if attention_re is None:
            return []
        out = []
        for k, val in doc.metadata.items():
            if isinstance(val, str) and attention_re.search(val):
                out.append(
                    {"where": f"document.{k}", "version": None, "text": val[:200]}
                )
        for v in vs:
            for where, text in (("note", v.note), ("source", v.source)):
                if text and attention_re.search(text):
                    out.append(
                        {"where": where, "version": v.number, "text": text[:200]}
                    )
            for k, val in v.metadata.items():
                if isinstance(val, str) and attention_re.search(val):
                    out.append(
                        {
                            "where": f"metadata.{k}",
                            "version": v.number,
                            "text": val[:200],
                        }
                    )
        for line in head_text:
            if attention_re.search(line):
                out.append({"where": "text", "version": None, "text": line[:200]})
        return out

    @router.get("/overview")
    async def overview(scope: str | None = Scope):
        docs = await visible_docs(scope)
        ids = {d.id for d in docs}
        by_doc: dict[str, list[Version]] = defaultdict(list)
        for v in scoped_versions(await ledger.store.list_all_versions(), scope):
            if v.document_id in ids:
                by_doc[v.document_id].append(v)
        pins = [p for p in await ledger.pins() if p.document_id in ids]
        stats = await ledger.stats()
        rows = [r for r in stats.by_document if r.id in ids]
        if s.edge_sink is not None:
            edge_count = await s.edge_sink.count()
            edge_source = "stored"
        else:
            edge_count = len((await corpus_for(scope, None)).graph.edges)
            edge_source = "derived"
        referenced = await ledger.store.referenced_segment_ids()
        all_ids = await ledger.store.all_segment_ids()
        orphan_ids = sorted(all_ids - referenced)
        orphan_texts = await ledger.store.get_segments(orphan_ids[:20])
        events = []
        attention = []
        empty = []
        for d in docs:
            vs = sorted(by_doc.get(d.id, []), key=lambda v: v.number)
            for v in vs:
                base = {
                    "document_id": d.id,
                    "document_key": d.key,
                    "version_id": v.id,
                    "version": v.number,
                    "effective_from": v.effective_from,
                    "scope": v.scope,
                    "note": v.note,
                    "author": v.author,
                }
                if v.published_at:
                    events.append({**base, "kind": "publish", "at": v.published_at})
                elif is_draft(v):
                    events.append({**base, "kind": "draft", "at": v.recorded_at})
                if v.withdrawn_at:
                    events.append(
                        {
                            **base,
                            "kind": "withdraw",
                            "at": v.withdrawn_at,
                            "reason": v.withdrawn_reason,
                            "by": v.withdrawn_by,
                        }
                    )
            res = await ledger.resolve(d.id, None, scope) if vs else None
            head_text = [seg.text for seg in res.segments] if res else []
            found = attention_hits(d, vs, head_text)
            if found:
                attention.append(
                    {"document_id": d.id, "document_key": d.key, "matches": found}
                )
            if not head_text:
                empty.append(
                    {
                        "document_id": d.id,
                        "document_key": d.key,
                        "title": d.title,
                        "reason": (
                            "no versions"
                            if not vs
                            else "nothing published"
                            if res is None
                            else "no segments"
                        ),
                    }
                )
        events.sort(key=lambda e: e["at"], reverse=True)
        versions = [v for vs in by_doc.values() for v in vs]
        return {
            "counts": {
                "documents": len(docs),
                "versions": len(versions),
                "segments": stats.segments,
                "edges": edge_count,
                "edge_source": edge_source,
                "pins": len(pins),
                "drafts": sum(is_draft(v) for v in versions),
                "withdrawn": sum(is_withdrawn(v) for v in versions),
                "future": sum(
                    v.effective_from > ledger.clock.today() for v in versions
                ),
                "snapshots": stats.snapshots,
            },
            "storage": {
                "bytes": stats.bytes,
                "growth_per_week": stats.growth_per_week,
                "alerts": [a.model_dump() for a in stats.alerts],
                "by_document": [r.model_dump() for r in rows[:15]],
            },
            "events": events[:40],
            "attention": attention,
            "attention_rule": s.attention,
            "empty": empty,
            "orphans": {
                "count": len(orphan_ids),
                "sample": [
                    {"segment_id": i, "text": t.text[:160]}
                    for i, t in orphan_texts.items()
                ],
            },
        }

    # -- documents ------------------------------------------------------------------

    @router.get("/documents")
    async def documents(
        scope: str | None = Scope,
        kind: str | None = None,
        q: str | None = None,
        as_of: date | None = None,
        known_at: datetime | None = None,
    ):
        docs = await ledger.documents(scope, kind or None, q or None)
        all_versions = scoped_versions(await ledger.store.list_all_versions(), scope)
        by_doc: dict[str, list[Version]] = defaultdict(list)
        for v in all_versions:
            by_doc[v.document_id].append(v)
        pin_count: dict[str, int] = defaultdict(int)
        for p in await ledger.pins():
            pin_count[p.document_id] += 1
        today = ledger.clock.today()
        out = []
        for d in docs:
            vs = by_doc.get(d.id, [])
            vmap = {v.id: v for v in vs}
            head = ledger._head(vmap, scope)
            chosen = choose(vmap, as_of or today, scope, known_at)
            flagged = attention_re is not None and (
                any(
                    attention_re.search(v.note or "")
                    or attention_re.search(v.source or "")
                    for v in vs
                )
                or any(
                    isinstance(val, str) and attention_re.search(val)
                    for val in d.metadata.values()
                )
            )
            out.append(
                {
                    "id": d.id,
                    "key": d.key,
                    "title": d.title,
                    "kind": d.kind,
                    "scope": d.scope,
                    "metadata": d.metadata,
                    "versions": len(vs),
                    "drafts": sum(is_draft(v) for v in vs),
                    "withdrawn": sum(is_withdrawn(v) for v in vs),
                    "overlays": sum(v.scope is not None for v in vs),
                    "pins": pin_count.get(d.id, 0),
                    "head": (
                        {
                            "id": head.id,
                            "number": head.number,
                            "effective_from": head.effective_from,
                        }
                        if head
                        else None
                    ),
                    "in_force": (
                        {
                            "id": chosen.primary.id,
                            "number": chosen.primary.number,
                            "effective_from": chosen.primary.effective_from,
                        }
                        if chosen
                        else None
                    ),
                    "latest_effective": max(
                        (v.effective_from for v in vs), default=None
                    ),
                    "future": any(
                        v.effective_from > today and is_published(v) for v in vs
                    ),
                    "attention": bool(flagged),
                    "updated_at": max(
                        (v.recorded_at for v in vs), default=d.created_at
                    ),
                }
            )
        return out

    @router.get("/documents/{ref}")
    async def document(ref: str, scope: str | None = Scope):
        d = await doc_or_404(ref, scope)
        vs = scoped_versions(await ledger.store.list_versions(d.id), scope)
        vs.sort(key=lambda v: v.number)
        pins = await ledger.pins(d.id)
        pin_map: dict[str, list] = defaultdict(list)
        for p in pins:
            pin_map[p.version_id].append(p)
        head = ledger._head({v.id: v for v in vs}, scope)
        tombstones = await ledger.store.list_tombstones(d.id)
        return {
            "document": d.model_dump(mode="json"),
            "versions": [_version_out(v, pin_map, ledger.clock.today()) for v in vs],
            "head_id": head.id if head else None,
            "pins": [p.model_dump(mode="json") for p in pins],
            "tombstones": [t.model_dump(mode="json") for t in tombstones],
        }

    @router.get("/documents/{ref}/resolve")
    async def resolve(
        ref: str,
        as_of: date | None = None,
        known_at: datetime | None = None,
        scope: str | None = Scope,
    ):
        d = await doc_or_404(ref, scope)
        res = await ledger.resolve(d.id, as_of, scope, known_at)
        if res is None:
            return {"resolution": None}
        return {"resolution": res.model_dump(mode="json")}

    @router.get("/versions/{version_id}/text")
    async def version_text(version_id: str, scope: str | None = Scope):
        v = await version_or_404(version_id, scope)
        segs = await ledger.materialise(v.id)
        return {
            "version": _version_out(v, today=ledger.clock.today()),
            "segments": [x.model_dump(mode="json") for x in segs],
        }

    @router.get("/diff")
    async def diff(
        from_: str = Query(..., alias="from"),
        to: str = Query(...),
        scope: str | None = Scope,
    ):
        a = await version_or_404(from_, scope)
        b = await version_or_404(to, scope)
        if a.document_id != b.document_id:
            raise HTTPException(422, "versions of different documents")
        d = await ledger.diff(a.id, b.id)
        return {
            "from": _version_out(a, today=ledger.clock.today()),
            "to": _version_out(b, today=ledger.clock.today()),
            "a": [x.model_dump(mode="json") for x in await ledger.materialise(a.id)],
            "b": [x.model_dump(mode="json") for x in await ledger.materialise(b.id)],
            "added": [x.segment_id for x in d.added],
            "removed": [x.segment_id for x in d.removed],
            "moved": [x.segment_id for x in d.moved],
            "unchanged": d.unchanged,
        }

    # -- timeline -------------------------------------------------------------------

    @router.get("/timeline")
    async def timeline(scope: str | None = Scope):
        docs = await visible_docs(scope)
        ids = {d.id: d for d in docs}
        items = []
        for v in scoped_versions(await ledger.store.list_all_versions(), scope):
            d = ids.get(v.document_id)
            if d is None:
                continue
            items.append(
                {
                    "document_id": d.id,
                    "document_key": d.key,
                    "title": d.title,
                    "kind": d.kind,
                    "version_id": v.id,
                    "number": v.number,
                    "parent_id": v.parents[0] if v.parents else None,
                    "parents": v.parents,
                    "effective_from": v.effective_from,
                    "published_at": v.published_at,
                    "recorded_at": v.recorded_at,
                    "withdrawn_at": v.withdrawn_at,
                    "status": v.status,
                    "scope": v.scope,
                    "note": v.note,
                    "added": v.added,
                    "removed": v.removed,
                    "moved": v.moved,
                    "future": v.effective_from > ledger.clock.today(),
                }
            )
        items.sort(key=lambda i: (i["effective_from"], i["document_key"], i["number"]))
        return {"today": ledger.clock.today(), "items": items}

    # -- graph ------------------------------------------------------------------------

    async def graph_for(
        source: str, scope: str | None
    ) -> tuple[KnowledgeGraph, Corpus]:
        corpus = await corpus_for(scope, None)
        if source == "stored":
            if s.edge_sink is None:
                raise HTTPException(422, "no stored edge table")
            return KnowledgeGraph(await stored_edges(scope)), corpus
        return corpus.graph, corpus

    async def stored_edges(scope: str | None) -> list[Edge]:
        from sqlalchemy import select

        t = s.edge_sink.table
        scopes = [GLOBAL_TAG] + ([scope] if scope else [])
        stmt = select(t).where(t.c.scope.in_(scopes), t.c.valid_to != 0)
        async with s.edge_sink.engine.connect() as conn:
            rows = (await conn.execute(stmt)).mappings().all()
        return [
            Edge(
                r["src"],
                r["relation"],
                r["dst"],
                r["record_id"],
                None if r["scope"] == GLOBAL_TAG else r["scope"],
                int_date(r["valid_from"]),
                None if r["valid_to"] >= OPEN_END else int_date(r["valid_to"]),
            )
            for r in rows
        ]

    @router.get("/graph/overview")
    async def graph_overview(
        source: str = "derived", as_of: date | None = None, scope: str | None = Scope
    ):
        g, _ = await graph_for(source, scope)
        relations: dict[str, int] = defaultdict(int)
        degree: dict[str, int] = defaultdict(int)
        dates: set[date] = set()
        for e in g.edges:
            if e.valid_from:
                dates.add(e.valid_from)
            if e.valid_to:
                dates.add(e.valid_to)
            if not _valid_on(e, as_of):
                continue
            relations[e.relation] += 1
            for n in (e.src, e.dst):
                if not n.startswith("rec:"):
                    degree[n] += 1
        top = sorted(degree.items(), key=lambda kv: (-kv[1], kv[0]))[:40]
        return {
            "edges": len(g.edges),
            "relations": dict(sorted(relations.items())),
            "entities": len(degree),
            "top": [{"node": n, "degree": c} for n, c in top],
            "dates": sorted(dates),
        }

    @router.get("/graph/search")
    async def graph_search(
        q: str, source: str = "derived", scope: str | None = Scope, limit: int = 30
    ):
        g, _ = await graph_for(source, scope)
        needle = q.lower()
        degree: dict[str, int] = defaultdict(int)
        for e in g.edges:
            for n in (e.src, e.dst):
                if not n.startswith("rec:") and needle in n.lower():
                    degree[n] += 1
        ranked = sorted(
            degree.items(), key=lambda kv: (not kv[0].lower().endswith(needle), -kv[1])
        )
        return [{"node": n, "degree": c} for n, c in ranked[:limit]]

    @router.get("/graph/neighbourhood")
    async def neighbourhood(
        node: str,
        hops: int = Query(1, ge=1, le=4),
        source: str = "derived",
        relations: str | None = None,
        records: bool = True,
        scope: str | None = Scope,
        max_nodes: int = Query(300, ge=10, le=2000),
    ):
        """Nodes within `hops` of `node` over edges valid at any time; each
        edge carries its validity so the client can scrub dates without asking
        again."""
        g, corpus = await graph_for(source, scope)
        allowed = set(relations.split(",")) if relations else None
        seen = {node: 0}
        frontier = [node]
        edges: dict[str, Edge] = {}
        truncated = False
        for depth in range(1, hops + 1):
            nxt = []
            for n in frontier:
                for e in list(g.out.get(n, ())) + list(g.inc.get(n, ())):
                    if allowed is not None and e.relation not in allowed:
                        continue
                    other = e.dst if e.src == n else e.src
                    if not records and other.startswith("rec:"):
                        continue
                    if other not in seen:
                        if len(seen) >= max_nodes:
                            truncated = True
                            continue
                        seen[other] = depth
                        nxt.append(other)
                    edges[e.id] = e
            frontier = nxt
        nodes = []
        for n, depth in seen.items():
            label, kind, extra = _node_label(n, corpus)
            nodes.append(
                {"id": n, "label": label, "kind": kind, "hops": depth, **extra}
            )
        # Edges between nodes already in view (closing triangles), too.
        for n in seen:
            for e in g.out.get(n, ()):
                if e.dst in seen and (allowed is None or e.relation in allowed):
                    edges.setdefault(e.id, e)
        return {
            "center": node,
            "nodes": nodes,
            "edges": [_edge_out(e) for e in edges.values()],
            "truncated": truncated,
        }

    @router.get("/graph/path")
    async def graph_path(
        src: str,
        dst: str,
        as_of: date | None = None,
        source: str = "derived",
        scope: str | None = Scope,
        max_hops: int = Query(6, ge=1, le=10),
    ):
        g, _ = await graph_for(source, scope)
        prev: dict[str, tuple[str, Edge] | None] = {src: None}
        frontier = [src]
        for _ in range(max_hops):
            nxt = []
            for n in frontier:
                for e in list(g.out.get(n, ())) + list(g.inc.get(n, ())):
                    if not _valid_on(e, as_of):
                        continue
                    other = e.dst if e.src == n else e.src
                    if other in prev:
                        continue
                    prev[other] = (n, e)
                    nxt.append(other)
            if dst in prev:
                break
            frontier = nxt
        if dst not in prev:
            return {"found": False, "nodes": [], "edges": []}
        nodes, edges = [dst], []
        while prev[nodes[-1]] is not None:
            n, e = prev[nodes[-1]]  # type: ignore[misc]
            edges.append(_edge_out(e))
            nodes.append(n)
        return {"found": True, "nodes": nodes[::-1], "edges": edges[::-1]}

    # -- retrieval playground ---------------------------------------------------------

    @router.post("/search")
    async def search(body: SearchBody, principal: Principal = Who):
        scope = await resolve_scope(principal, body.scope)
        corpus = await corpus_for(scope, body.known_at)
        pipe = s.preset(body.preset)
        if body.weights:
            from recensio.retrieval.pipeline import RRF

            pipe = Pipeline(
                pipe.channels,
                fuse=RRF(
                    k=pipe.fuse.k,
                    weights={**pipe.fuse.weights, **body.weights},
                    pin_exact=pipe.fuse.pin_exact,
                ),
                filter=pipe.filter,
                rerank=pipe.rerank,
                oversample=pipe.oversample,
                max_rounds=pipe.max_rounds,
                dedupe=pipe.dedupe,
            )
        trace = SearchTrace()
        hits = await pipe.search(
            body.query,
            body.k,
            corpus=corpus,
            as_of=body.as_of,
            scope=scope,
            known_at=body.known_at,
            trace=trace,
        )
        last = trace.last
        ranks: dict[str, dict[str, dict[str, float]]] = defaultdict(dict)
        if last is not None:
            for run in last.channels:
                for i, h in enumerate(run.hits):
                    ranks[h.id][run.name] = {"rank": i + 1, "score": round(h.score, 6)}
        fused_rank = {h.id: i + 1 for i, h in enumerate(last.fused)} if last else {}
        dups = duplicate_of([h.text for h in hits])
        out_hits = []
        for i, (h, (dup, exact)) in enumerate(zip(hits, dups)):
            d = _hit_out(h)
            d.update(
                rank=i + 1,
                fused_rank=fused_rank.get(h.id),
                channels=ranks.get(h.id, {}),
                duplicate_of=dup,
                duplicate_exact=exact,
            )
            out_hits.append(d)
        dropped = []
        if last is not None:
            for dr in last.dropped[:60]:
                d = _hit_out(dr.hit, 300)
                d.update(
                    reason=dr.reason,
                    stage=dr.stage,
                    fused_rank=fused_rank.get(dr.hit.id),
                    channels=ranks.get(dr.hit.id, {}),
                )
                dropped.append(d)
        overlaid = frozenset(corpus.overlaid.get(scope, ())) if scope else frozenset()
        f = point_in_time(body.as_of, scope, overlaid, corpus.basis_field)
        warnings = []
        if any(d is not None for d, _ in dups):
            warnings.append("duplicate or near-duplicate hits in the results")
        if not hits:
            warnings.append("no results")
        elif not any("exact" in h.why or len(h.why) > 1 for h in hits):
            warnings.append("weak: no exact hit, and no hit that two channels agree on")
        explain = {
            "preset": body.preset,
            "query": body.query,
            "k": body.k,
            "as_of": body.as_of,
            "known_at": body.known_at,
            "scope": scope,
            "entities": corpus.query_entities(body.query, ancestors=True),
            "corpus": {
                "records": len(corpus),
                "documents": len({r.document_id for r in corpus.records.values()}),
            },
            "channels": [
                {
                    "name": c.name,
                    "seeded": bool(getattr(c, "seeded", False)),
                    "config": _channel_config(c),
                    "returned": next(
                        (
                            len(r.hits)
                            for r in (last.channels if last else [])
                            if r.name == c.name
                        ),
                        0,
                    ),
                    "ms": round(
                        next(
                            (
                                r.ms
                                for r in (last.channels if last else [])
                                if r.name == c.name
                            ),
                            0.0,
                        ),
                        3,
                    ),
                }
                for c in pipe.channels
            ],
            "fusion": {
                "kind": "rrf",
                "k": pipe.fuse.k,
                "weights": dict(pipe.fuse.weights),
                "pin_exact": pipe.fuse.pin_exact,
            },
            "filter": render_filter(f),
            "oversample": pipe.oversample,
            "max_rounds": pipe.max_rounds,
            "dedupe": ({"near": pipe.dedupe.near} if pipe.dedupe is not None else None),
            "collapsed": [
                {"id": c.hit.id, "into": c.into, "reason": c.reason}
                for c in (last.collapsed if last else [])
            ],
            "rounds": [
                {
                    "limit": r.limit,
                    "fused": len(r.fused),
                    "kept": len(r.kept),
                    "dropped": len(r.dropped),
                    "saturated": r.saturated,
                    "seeds": len(r.seeds),
                }
                for r in trace.rounds
            ],
            "dropped_by_reason": _count(
                d.reason for d in (last.dropped if last else [])
            ),
            "reranked": trace.reranked,
            "stages_ms": {k: round(v, 3) for k, v in trace.stages_ms.items()},
            "dense": s.dense_note,
        }
        return {
            "hits": out_hits,
            "dropped": dropped,
            "explain": explain,
            "warnings": warnings,
        }

    # -- golden queries -----------------------------------------------------------------

    def golden_path() -> Path:
        if s.reports_dir is None:
            raise HTTPException(
                409, "no reports folder: start Studio with --reports DIR"
            )
        return s.reports_dir / s.golden_file

    @router.get("/golden")
    async def golden_list():
        if s.reports_dir is None:
            return {"file": None, "queries": []}
        path = golden_path()
        queries = []
        if path.exists():
            for line in path.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    try:
                        queries.append(json.loads(line))
                    except ValueError:
                        continue
        return {"file": s.golden_file, "queries": queries}

    @router.post("/golden")
    async def golden_add(body: GoldenIn, principal: Principal = Who):
        if s.demo:
            raise HTTPException(403, "the demo does not save golden queries")
        if s.roles is not None and await role_of(principal) != "editor":
            raise HTTPException(403, "your role cannot save golden queries")
        if not body.expected and not body.must_not:
            raise HTTPException(422, "give at least one expected or must-not target")
        path = golden_path()
        scope = await resolve_scope(principal, body.scope)
        row: dict[str, Any] = {
            "id": body.id
            or f"studio-{ledger.clock.now().strftime('%Y%m%d-%H%M%S-%f')}",
            "query": body.query,
        }
        if body.as_of:
            row["as_of"] = body.as_of.isoformat()
        if body.known_at:
            row["known_at"] = body.known_at.isoformat()
        if scope:
            row["scope"] = scope
        if body.expected:
            row["expected"] = [t.model_dump(exclude_none=True) for t in body.expected]
        if body.must_not:
            row["must_not"] = [t.model_dump(exclude_none=True) for t in body.must_not]
        row["tags"] = sorted(set(body.tags) | {"studio"})
        if body.k:
            row["k"] = body.k
        row["source"] = "studio" + (f": {body.note}" if body.note else "")
        try:  # validate against the evaluation harness's format when present
            from recensio.eval.golden import GoldenQuery

            GoldenQuery.model_validate(row)
        except ImportError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as fh:
            fh.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n")
        return {"saved": row, "file": s.golden_file}

    # -- evaluation reports -------------------------------------------------------------

    def report_files() -> dict[str, Path]:
        if s.reports_dir is None or not s.reports_dir.is_dir():
            return {}
        return {
            p.name: p
            for p in sorted(s.reports_dir.glob("*.json"))
            if p.is_file() and not p.name.startswith(".")
        }

    def load_report_json(name: str) -> dict:
        files = report_files()
        if name not in files:
            raise HTTPException(404, f"no report {name!r}")
        try:
            data = json.loads(files[name].read_text())
        except ValueError as e:
            raise HTTPException(422, f"{name} is not JSON") from e
        if not isinstance(data, dict) or "overall" not in data:
            raise HTTPException(422, f"{name} is not an evaluation report")
        return data

    @router.get("/reports")
    async def reports():
        out = []
        for name, p in report_files().items():
            try:
                data = json.loads(p.read_text())
            except ValueError:
                continue
            if not isinstance(data, dict) or "overall" not in data:
                continue
            overall = data.get("overall") or {}
            out.append(
                {
                    "name": name,
                    "report": data.get("name"),
                    "created_at": data.get("created_at"),
                    "k": data.get("k"),
                    "n": overall.get("n"),
                    "recall": overall.get("recall"),
                    "mrr": overall.get("mrr"),
                    "ndcg": overall.get("ndcg"),
                    "temporal_violation_rate": overall.get("temporal_violation_rate"),
                }
            )
        out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        return {"enabled": s.reports_dir is not None, "reports": out}

    @router.get("/reports/diff")
    async def reports_diff(baseline: str, candidate: str):
        a, b = load_report_json(baseline), load_report_json(candidate)
        try:
            from recensio.eval.report import Report
            from recensio.eval.report import diff as report_diff
        except ImportError as e:
            raise HTTPException(501, "recensio.eval is not installed") from e
        d = report_diff(Report.model_validate(a), Report.model_validate(b))
        return d.model_dump(mode="json")

    @router.get("/reports/{name}")
    async def report(name: str):
        return load_report_json(name)

    # -- impact -----------------------------------------------------------------------

    @router.get("/impact")
    async def impact_report(
        document: str,
        version: str,
        hops: int = Query(2, ge=1, le=3),
        q: list[str] = Query(default_factory=list),
        k: int = Query(5, ge=1, le=20),
        scope: str | None = Scope,
    ):
        from recensio.impact import SavedQuery, impact

        d = await doc_or_404(document, scope)
        await version_or_404(version, scope)
        try:
            rep = await impact(
                ledger,
                d.id,
                version,
                scope,
                saved_queries=[SavedQuery(text=t, k=k) for t in q if t.strip()],
                hops=hops,
            )
        except NotFound as e:
            raise HTTPException(404, str(e)) from e
        out = rep.model_dump(mode="json")
        out["summary"] = rep.summary()
        return out

    # -- audit ------------------------------------------------------------------------

    @router.get("/audit")
    async def audit(
        document: str | None = None,
        q: str | None = None,
        group: Literal["auto", "ref", "none"] = "auto",
        as_of: date | None = None,
        known_at: datetime | None = None,
        limit: int = Query(500, ge=1, le=5000),
        scope: str | None = Scope,
    ):
        """Pins (what applications kept for audit), newest first, with what is in
        force now (or on `as_of`, as known at `known_at`) beside each one."""
        as_of = as_of or ledger.clock.today()
        docs = {d.id: d for d in await visible_docs(scope)}
        all_pins = [p for p in await ledger.pins() if p.document_id in docs]
        vmaps: dict[str, dict[str, Version]] = {}
        for v in scoped_versions(await ledger.store.list_all_versions(), scope):
            if v.document_id in docs:
                vmaps.setdefault(v.document_id, {})[v.id] = v
        doc_filter = None
        if document:
            doc_filter = (await doc_or_404(document, scope)).id
        needle = (q or "").strip().lower()
        pins = []
        hidden = 0
        for p in all_pins:
            if doc_filter and p.document_id != doc_filter:
                continue
            if known_at is not None and p.created_at > known_at:
                hidden += 1
                continue
            d = docs[p.document_id]
            hay = " ".join([p.reason, p.ref or "", d.key, d.title]).lower()
            if needle and needle not in hay:
                continue
            pins.append(p)
        pins.sort(key=lambda p: p.created_at, reverse=True)
        pins = pins[:limit]

        def ref_parts(ref: str | None) -> list[dict]:
            out = []
            for part in (ref or "").split("/"):
                if not part:
                    continue
                label, sep, value = part.partition(":")
                out.append(
                    {"label": label, "value": value}
                    if sep
                    else {"label": "", "value": part}
                )
            return out

        def status(p, vmap) -> dict:
            v = vmap.get(p.version_id)
            choice = choose(vmap, as_of, scope, known_at)
            now = choice.primary if choice else None
            if v is None:
                st = "compacted" if p.version_id not in elsewhere else "other scope"
            elif v.withdrawn_at is not None and (
                known_at is None or v.withdrawn_at <= known_at
            ):
                st = "withdrawn"
            elif now is not None and now.id == v.id:
                st = "in force"
            elif v.effective_from > as_of:
                st = "not in force yet"
            elif now is None:
                st = "nothing in force"
            else:
                st = "superseded"
            return {
                "status": st,
                "version_id": now.id if now else None,
                "number": now.number if now else None,
                "effective_from": now.effective_from if now else None,
            }

        # pinned versions this scope cannot see (another scope's overlay)
        elsewhere: dict[str, Version] = {}
        for p in pins:
            if p.version_id not in vmaps.get(p.document_id, {}):
                found = await ledger.store.get_version(p.version_id)
                if found is not None:
                    elsewhere[p.version_id] = found
        rows = []
        for p in pins:
            vmap = vmaps.get(p.document_id, {})
            v = vmap.get(p.version_id) or elsewhere.get(p.version_id)
            d = docs[p.document_id]
            rows.append(
                {
                    "id": p.id,
                    "created_at": p.created_at,
                    "reason": p.reason,
                    "ref": p.ref,
                    "ref_parts": ref_parts(p.ref),
                    "document": {"id": d.id, "key": d.key, "title": d.title},
                    "version": (
                        {
                            "id": v.id,
                            "number": v.number,
                            "effective_from": v.effective_from,
                            "published_at": v.published_at,
                            "status": v.status,
                            "parent_id": v.parents[0] if v.parents else None,
                            "note": v.note,
                        }
                        if v
                        else {"id": p.version_id, "number": None}
                    ),
                    "now": status(p, vmap),
                }
            )
        shared: dict[str, int] = defaultdict(int)
        for r in rows:
            if r["ref"]:
                shared[r["ref"]] += 1
        grouping = group
        if group == "auto":
            grouping = "ref" if any(n > 1 for n in shared.values()) else "none"
        groups = []
        if grouping == "ref":
            by: dict[str, list[dict]] = {}
            for r in rows:
                by.setdefault(r["ref"] or "", []).append(r)
            for key, rs in by.items():
                groups.append(
                    {
                        "ref": key or None,
                        "ref_parts": ref_parts(key),
                        "pins": [r["id"] for r in rs],
                        "first_at": min(r["created_at"] for r in rs),
                        "last_at": max(r["created_at"] for r in rs),
                        "documents": len({r["document"]["id"] for r in rs}),
                    }
                )
            groups.sort(key=lambda g: g["last_at"], reverse=True)
        per_doc: dict[str, int] = defaultdict(int)
        for p in all_pins:
            per_doc[p.document_id] += 1
        tombstones = []
        for t in await ledger.store.list_tombstones():
            d = docs.get(t.document_id)
            if d is None:
                continue
            into = vmaps.get(t.document_id, {}).get(t.into or "")
            tombstones.append(
                {
                    "id": t.id,
                    "document_key": d.key,
                    "numbers": t.numbers,
                    "into_number": into.number if into else None,
                    "recorded_from": t.recorded_from,
                    "recorded_to": t.recorded_to,
                    "reason": t.reason,
                    "created_at": t.created_at,
                }
            )
        tombstones.sort(key=lambda t: t["created_at"], reverse=True)
        return {
            "total": len(all_pins),
            "count": len(rows),
            "hidden_by_known_at": hidden,
            "grouping": grouping,
            "pins": rows,
            "groups": groups,
            "documents": [
                {"key": docs[i].key, "title": docs[i].title, "pins": n}
                for i, n in sorted(per_doc.items(), key=lambda x: docs[x[0]].key)
            ],
            "tombstones": tombstones,
        }

    # -- writes (only with --write, for editors) ------------------------------------------

    @router.post("/versions/{version_id}/publish")
    async def publish(
        version_id: str,
        scope: str | None = Scope,
        principal: Principal = Depends(require_write),
    ):
        await version_or_404(version_id, scope)
        try:
            v = await ledger.publish(version_id)
        except (InvalidOps, LedgerError) as e:
            raise HTTPException(422, str(e)) from e
        return _version_out(v, today=ledger.clock.today())

    @router.post("/versions/{version_id}/withdraw")
    async def withdraw(
        version_id: str,
        body: WithdrawIn,
        scope: str | None = Scope,
        principal: Principal = Depends(require_write),
    ):
        await version_or_404(version_id, scope)
        by = getattr(principal, "name", None) or (
            principal if isinstance(principal, str) else "studio"
        )
        try:
            out = await ledger.withdraw(version_id, body.reason, str(by), body.cascade)
        except (InvalidOps, LedgerError) as e:
            raise HTTPException(422, str(e)) from e
        return [_version_out(v, today=ledger.clock.today()) for v in out]

    # -- the existing knowledge router, reads only ----------------------------------------

    router.include_router(
        build_router(
            ledger,
            prefix="/kb",
            tags=["Studio: knowledge (read-only)"],
            auth_dependency=deny,
            scope_dependency=scope_dep,
        )
    )
    return router


def _count(items: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for i in items:
        out[i] += 1
    return dict(out)


__all__ = [
    "DEFAULT_ATTENTION",
    "SearchBody",
    "StudioSettings",
    "build_studio_router",
    "default_presets",
    "duplicate_of",
    "render_filter",
]
