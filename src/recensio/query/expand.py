"""Apply a parsed query in front of any retriever, without changing it.

    retriever = ExpandingRetriever(LedgerRetriever(ledger, hybrid_graph()), parser)
    hits = await retriever.search("SLA terms for the Pro plan in March 2025", k=5)

Modes:

- "fuse" (default): search with the query as asked and with the expanded
  query, then fuse the two rankings by RRF with the expanded ranking
  weighted `expansion_weight` (< 1), so expansions rank below what the
  original words found. With the default weight, a hit only the expanded
  search finds cannot displace the original's top k: fuse reorders a full
  result list and fills a short one.
- "append": search once with the expansions appended to the query.

With `use_time`, a time expression in the query sets `as_of` when the
caller did not pass one ("rates in March 2025"), and is then taken out of
the text sent to the retriever; an explicit `as_of` leaves the text as is. Unresolved expressions
("before X changed") are left as they are; resolve them first with
`resolve_relative`.
"""

import inspect
import time
from typing import Any, Literal

from recensio import tracing
from recensio.eval.runner import Retrieved
from recensio.query.parser import ParsedQuery, QueryParser
from recensio.retrieval.channels import to_hit
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import RRF


async def _call(
    inner: Any, query: str, k: int, kw: dict[str, Any]
) -> tuple[list[Hit], dict]:
    out = inner.search(query, k, **kw)
    if inspect.isawaitable(out):
        out = await out
    stages = dict(getattr(out, "stages", {}) or {})
    raw = getattr(out, "hits", out) or []
    return [to_hit(h, i) for i, h in enumerate(raw)], stages


class ExpandingRetriever:
    def __init__(
        self,
        inner: Any,
        parser: QueryParser,
        *,
        mode: Literal["fuse", "append"] = "fuse",
        expansion_weight: float = 0.5,
        min_weight: float = 0.0,
        use_time: bool = True,
        rrf_k: int = 60,
    ) -> None:
        if not 0.0 < expansion_weight < 1.0:
            raise ValueError("expansion_weight is above 0 and below 1")
        self.inner = inner
        self.parser = parser
        self.mode = mode
        self.expansion_weight = expansion_weight
        self.min_weight = min_weight
        self.use_time = use_time
        self.rrf = RRF(k=rrf_k, weights={"original": 1.0, "expanded": expansion_weight})
        self.pipeline = getattr(inner, "pipeline", None)
        self.last: ParsedQuery | None = None

    async def search(self, query: str, k: int = 8, **kw: Any) -> Retrieved:
        if not tracing.enabled():
            return await self._search(query, k, **kw)
        attrs = {"k": k, "mode": self.mode, "expansion_weight": self.expansion_weight}
        query_in = {"query": query} if tracing.captures("retrieval") else None
        with tracing.span("recensio.query.search", "retriever", attrs, query_in) as s:
            out = await self._search(query, k, **kw)
            parsed = self.last
            tracing.set_attrs(
                s,
                {
                    "as_of": kw.get("as_of"),
                    "expansions": len(parsed.expansions) if parsed else 0,
                    "hits": len(out.hits),
                },
            )
            tracing.set_documents(s, out.hits)
            return out

    async def _search(self, query: str, k: int = 8, **kw: Any) -> Retrieved:
        t0 = time.perf_counter()
        parsed = self.parser.parse(query)
        self.last = parsed
        text = parsed.text
        if self.use_time and kw.get("as_of") is None and parsed.as_of is not None:
            # The query's own date sets as_of, and leaves the text.
            kw["as_of"] = parsed.as_of
            text = parsed.residual or text
        expanded = " ".join(
            [text, *(e.term for e in parsed.expansions if e.weight >= self.min_weight)]
        ).strip()
        parse_ms = (time.perf_counter() - t0) * 1000
        if expanded == text:
            hits, stages = await _call(self.inner, text, k, kw)
        elif self.mode == "append":
            hits, stages = await _call(self.inner, expanded, k, kw)
        else:
            a, sa = await _call(self.inner, text, k, kw)
            b, sb = await _call(self.inner, expanded, k, kw)
            # RRF unions each hit's channel reasons (`why`) across both runs.
            hits = self.rrf([("original", a), ("expanded", b)])[:k]
            stages = {s: sa.get(s, 0.0) + sb.get(s, 0.0) for s in {*sa, *sb}}
        stages["parse"] = parse_ms
        return Retrieved(hits[:k], stages)
