"""The optional pipeline trace: observes every stage, changes nothing."""

from datetime import date

from recensio import Ledger, Lines, MemoryStore, Pattern, RegexExtractor
from recensio.retrieval import SearchTrace, hybrid_graph, linear

D = date


async def make_ledger() -> Ledger:
    ledger = Ledger(
        MemoryStore(),
        segmenter=Lines(),
        extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")]),
    )
    doc, _ = await ledger.create_document(
        "refunds",
        "Refunds",
        "R1 refund window is 30 days\nR2 refunds go to the original card",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id,
        "R1 refund window is 14 days\nR2 refunds go to the original card",
        effective_from=D(2026, 3, 1),
    )
    await ledger.create_document(
        "shipping",
        "Shipping",
        "Shipping is free over 50\nReturns of refunds follow R1",
        effective_from=D(2025, 6, 1),
    )
    return ledger


QUERIES = ["refund window", "R1", "original card", "shipping free", "nothing here"]


async def test_trace_changes_nothing():
    ledger = await make_ledger()
    corpus = await ledger.corpus()
    for pipe in (linear(), hybrid_graph()):
        for q in QUERIES:
            for as_of in (None, D(2025, 2, 1), D(2026, 6, 1), D(2024, 1, 1)):
                plain = await pipe.search(q, 3, corpus=corpus, as_of=as_of)
                trace = SearchTrace()
                traced = await pipe.search(
                    q, 3, corpus=corpus, as_of=as_of, trace=trace
                )
                assert [h.model_dump() for h in plain] == [
                    h.model_dump() for h in traced
                ]
                assert trace.rounds


async def test_trace_records_channels_and_dropped_reasons():
    ledger = await make_ledger()
    corpus = await ledger.corpus()
    trace = SearchTrace()
    hits = await hybrid_graph().search(
        "refund window", 5, corpus=corpus, as_of=D(2026, 6, 1), trace=trace
    )
    last = trace.last
    assert last is not None
    assert {c.name for c in last.channels} >= {"exact", "lexical", "dense", "graph"}
    assert last.kept == [h.id for h in hits][: len(last.kept)]
    reasons = {d.hit.text: d.reason for d in last.dropped}
    assert reasons["R1 refund window is 30 days"] == "superseded"
    assert "total" in trace.stages_ms

    early = SearchTrace()
    await linear().search(
        "refund window", 5, corpus=corpus, as_of=D(2025, 2, 1), trace=early
    )
    reasons = {d.hit.text: d.reason for d in early.last.dropped}
    assert reasons["R1 refund window is 14 days"] == "not_yet_valid"


async def test_trace_marks_wrong_scope():
    ledger = await make_ledger()
    await ledger.create_document(
        "private",
        "Private",
        "refund window for team a is 60 days",
        effective_from=D(2025, 1, 1),
        scope="team-a",
    )
    corpus = await ledger.corpus("team-a")
    trace = SearchTrace()
    await linear().search("refund window", 5, corpus=corpus, scope=None, trace=trace)
    reasons = {d.hit.text: d.reason for d in trace.last.dropped}
    assert reasons["refund window for team a is 60 days"] == "wrong_scope"
