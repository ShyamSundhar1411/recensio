"""Planning: identity with optimizer=None, EXPLAIN, caches, spans."""

import json
from datetime import date

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from recensio import Ledger, MemoryStore, Pattern, RegexExtractor, tracing
from recensio.plan import Depth, Plan, resolve
from recensio.retrieval import BM25, Pipeline, hybrid_graph

D = date


async def ledger() -> Ledger:
    led = Ledger(
        MemoryStore(), extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")])
    )
    await led.create_document(
        "refunds",
        "Refunds",
        "R1: the refund window is 30 days from delivery\n\n"
        "Contact support for exceptions.\n\nR2: refunds go to the original card",
        effective_from=D(2025, 1, 1),
    )
    await led.ingest(
        "refunds",
        "R1: the refund window is 14 days from delivery\n\n"
        "Contact support for exceptions.\n\nR2: refunds go to the original card",
        effective_from=D(2025, 7, 1),
    )
    await led.create_document(
        "shipping",
        "Shipping",
        "Orders ship within two days.\n\nContact support for exceptions.",
        effective_from=D(2025, 1, 1),
    )
    return led


def rows(hits):
    return [
        (h.id, h.score, h.why, sorted(h.channel_scores.items()), h.duplicates)
        for h in hits
    ]


QUERIES = [
    ("refund window", D(2025, 3, 1)),
    ("refund window", None),
    ("R1 refunds", D(2025, 8, 1)),
    ("contact support for exceptions", D(2025, 8, 1)),
]


@pytest.mark.parametrize("query,as_of", QUERIES)
async def test_the_none_plan_runs_the_pipeline_exactly(query, as_of):
    led = await ledger()
    plain = await led.search(query, 4, as_of=as_of, track=False)
    planned = await led.search(query, 4, as_of=as_of, track=False, optimizer="none")
    assert rows(planned) == rows(plain)
    corpus = await led.corpus()
    pipe = hybrid_graph()
    direct = await pipe.search(query, 4, corpus=corpus, as_of=as_of)
    via = await pipe.search(query, 4, corpus=corpus, as_of=as_of, optimizer="none")
    assert rows(via) == rows(direct) == rows(plain)


async def test_explain_describes_the_pipeline_and_analyze_runs_it():
    led = await ledger()
    plan = await led.explain("refund window", 4, as_of=D(2025, 3, 1))
    assert isinstance(plan, Plan) and plan.optimizer == "none"
    text = str(plan)
    assert text.startswith("Search k=4 as_of=2025-03-01 optimizer=none")
    for line in (
        "-> Dedupe near=0.9",
        "Fuse RRF k=60",
        "Scan   lexical",
        "Expand graph",
    ):
        assert line in text
    assert "filter pushdown, mask, snapshot statistics" in text
    again = await led.explain("refund window", 4, as_of=D(2025, 3, 1))
    assert again.fingerprint == plan.fingerprint
    assert (await led.explain("refund", 3)).fingerprint == plan.fingerprint
    assert plan.records == len(await led.corpus()) and plan.in_force == 5
    json.dumps(plan.to_dict())

    analysed = await led.explain("refund window", 4, as_of=D(2025, 3, 1), analyze=True)
    hits = await led.search("refund window", 4, as_of=D(2025, 3, 1), track=False)
    assert rows(analysed.hits) == rows(hits)
    a = analysed.analysis
    assert a.rounds >= 1 and {c.channel for c in a.channels} >= {"lexical", "dense"}
    assert all(c.depth == 16 for c in a.channels)
    assert "actual rounds" in str(analysed)
    assert json.dumps(analysed.to_dict(hits=True))


async def test_the_corpus_is_cached_per_epoch():
    led = await ledger()
    first = await led.explain("refund", 3)
    second = await led.explain("refund", 3)
    assert [c.hit for c in first.caches if c.kind == "corpus"] == [False]
    assert [c.hit for c in second.caches if c.kind == "corpus"] == [True]
    epoch = led.epoch
    await led.ingest(
        "shipping", "Orders ship within one day.", effective_from=D(2025, 9, 1)
    )
    assert led.epoch > epoch
    third = await led.explain("refund", 3)
    assert [c.hit for c in third.caches if c.kind == "corpus"] == [False]
    assert third.epoch == led.epoch


async def test_depth_scales_a_channel():
    led = await ledger()
    corpus = await led.corpus()
    pipe = Pipeline([Depth(BM25(), fixed=2)], max_rounds=1)
    hits = await pipe.search("refund delivery support", 5, corpus=corpus)
    assert len(hits) == 2
    assert Depth(BM25(), factor=0.5).depth_for(10) == 5


def test_unknown_optimizer_is_refused():
    with pytest.raises(ValueError, match="unknown optimizer"):
        resolve("fastest")
    with pytest.raises(TypeError):
        resolve(3)
    assert resolve(None) is None


async def test_the_plan_span_and_the_search_span_carry_the_plan():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracing.instrument(provider)
    try:
        led = await ledger()
        plan = await led.explain("refund window", 3, as_of=D(2025, 3, 1))
        exporter.clear()
        await led.search("refund window", 3, as_of=D(2025, 3, 1), optimizer="none")
        spans = {s.name: s for s in exporter.get_finished_spans()}
        p = spans["recensio.plan"].attributes
        assert p["recensio.optimizer"] == "none"
        assert p["recensio.fingerprint"] == plan.fingerprint
        s = spans["recensio.search"].attributes
        assert s["recensio.plan.fingerprint"] == plan.fingerprint
    finally:
        tracing.uninstrument()


async def test_masks_are_shared_by_every_date_between_two_boundaries():
    from recensio.filters import point_in_time
    from recensio.retrieval import Context

    led = await ledger()
    corpus = await led.corpus()

    def ctx(on, scope=None):
        return Context(corpus=corpus, as_of=on, scope=scope)

    a = corpus.mask(ctx(D(2025, 2, 1)))
    b = corpus.mask(ctx(D(2025, 6, 30)))  # same interval: no revision between
    assert a is b and corpus.mask_stats() == (1, 1)
    c = corpus.mask(ctx(D(2025, 7, 1)))  # the revision's day
    assert c is not a and corpus.mask_stats() == (1, 2)
    for on in (
        D(2024, 12, 31),
        D(2025, 1, 1),
        D(2025, 6, 30),
        D(2025, 7, 1),
        D(2030, 1, 1),
    ):
        for scope in (None, "team"):
            want = corpus.valid_mask(point_in_time(on, scope))
            assert corpus.mask(ctx(on, scope)) == want
    per_basis = {"signed": D(2025, 2, 1), "*": D(2025, 8, 1)}
    assert corpus.mask(Context(corpus=corpus, as_of=per_basis)) == corpus.valid_mask(
        point_in_time(per_basis)
    )
