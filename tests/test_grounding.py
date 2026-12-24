"""Every hit carries what a citation needs, the same through every channel and view."""

import json
from datetime import date

from recensio import Ledger, MemoryStore, Pattern, RegexExtractor, tracing
from recensio.adapters.langchain import to_document
from recensio.eval.golden import GoldenQuery
from recensio.eval.metrics import score_query
from recensio.mcp.tools import hit_json
from recensio.retrieval import (
    BM25,
    Citation,
    Dense,
    Exact,
    External,
    Graph,
    HashingEmbedder,
    Pipeline,
    SearchTrace,
    hybrid_graph,
)
from recensio.segment import Windows

D = date
LONG = " ".join(f"Clause {i} applies rule R{i} to topic {i % 5}." for i in range(120))


async def ledger() -> Ledger:
    led = Ledger(
        MemoryStore(),
        windows=Windows(max_chars=400),
        extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")]),
    )
    await led.create_document(
        "rules",
        "Rules",
        "R7: approvals above the limit need two signatures\n\nR8: refunds follow R7",
        effective_from=D(2025, 1, 1),
    )
    await led.ingest(
        "rules",
        "R7: approvals above the limit need three signatures\n\nR8: refunds follow R7",
        effective_from=D(2025, 6, 1),
    )
    await led.create_document("long", "Long", LONG, effective_from=D(2025, 2, 1))
    return led


async def verify(led: Ledger, hits) -> None:
    assert hits
    segs = await led.store.get_segments({h.segment_id for h in hits})
    for h in hits:
        c = h.citation()
        assert isinstance(c, Citation), h
        assert c.document_key and c.document_id and c.version_id
        assert c.version_number is not None and c.effective_from is not None
        assert segs[c.segment_id].text[c.start : c.end] == h.text
        v = await led.get_version(c.version_id)
        assert (v.number, v.document_id) == (c.version_number, c.document_id)


class PartialStore:
    """An existing RAG whose metadata kept only some rc_* fields."""

    def __init__(self, records):
        self.records = records

    async def search(self, query, k):
        return [
            {
                "id": r.id,
                "text": r.text,
                "score": 1.0,
                "metadata": {"rc_doc": r.document_id, "rc_segment": r.segment_id},
            }
            for r in self.records[:k]
        ]


async def test_every_channel_returns_citable_hits():
    led = await ledger()
    corpus = await led.corpus()
    rules = [r for r in corpus.records.values() if r.document_key == "rules"]
    channels = [
        Exact(),
        BM25(),
        Dense(HashingEmbedder(), min_score=-1.0),
        Graph(),
        External(PartialStore(rules)),
    ]
    for channel in channels:
        pipe = Pipeline([BM25(), channel] if channel.seeded else [channel])
        hits = await pipe.search("R7 approvals", 6, corpus=corpus, as_of=D(2025, 7, 1))
        await verify(led, [h for h in hits if channel.name in h.why])
    windows = await led.search("rule R95 topic", 3, as_of=D(2025, 7, 1))
    assert windows[0].window_of
    await verify(led, windows)


async def test_post_filter_fills_in_what_an_external_hit_lacks():
    led = await ledger()
    corpus = await led.corpus()
    rules = [r for r in corpus.records.values() if r.document_key == "rules"]
    raw = await PartialStore(rules).search("", 10)
    kept = await led.post_filter(raw, as_of=D(2025, 7, 1))
    assert kept
    await verify(led, kept)


async def test_citation_reads_as_a_reference():
    led = await ledger()
    (hit,) = await led.search("three signatures", 1, as_of=D(2025, 7, 1))
    c = hit.citation()
    assert str(c) == (
        f"rules v2, in force from 2025-06-01, segment {c.segment_id[:12]}"
        f" chars {c.start}-{c.end}"
    )


async def test_every_view_of_a_hit_carries_the_same_citation():
    led = await ledger()
    hits = await led.search("rule R95 topic", 3, as_of=D(2025, 7, 1))
    for h in hits:
        want = h.citation().model_dump(mode="json")
        lc = to_document(h).metadata
        mcp = hit_json(h)
        traced = tracing.documents([h])["documents"][0]["metadata"]
        for view in (lc, mcp, traced):
            got = {k: view.get(k) for k in want}
            got["effective_from"] = view.get("valid_from")
            if isinstance(got["effective_from"], date):
                got["effective_from"] = got["effective_from"].isoformat()
            assert got == want, view
    q = GoldenQuery(id="q", query="rule R95", as_of=D(2025, 7, 1))
    views = score_query(q, hits, 3, 1.0).hits
    for v, h in zip(views, hits):
        c = h.citation()
        assert (v.document, v.version, v.valid_from, v.segment, v.start, v.end) == (
            c.document_key,
            c.version_number,
            c.effective_from,
            c.segment_id,
            c.start,
            c.end,
        )


async def test_the_trace_agrees_with_the_hits():
    led = await ledger()
    corpus = await led.corpus()
    trace = SearchTrace()
    hits = await hybrid_graph().search(
        "R7 approvals signatures", 4, corpus=corpus, as_of=D(2025, 7, 1), trace=trace
    )
    fused = {h.id: h for h in trace.last.fused}
    for h in hits:
        assert fused[h.id].citation() == h.citation()
    for run in trace.last.channels:
        for h in run.hits:
            assert h.citation() is not None
    json.dumps([h.citation().model_dump(mode="json") for h in hits])
