"""The cost optimizer: depth from selectivity, soft budgets, learned estimates."""

from datetime import date

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from recensio import Ledger, MemoryStore, tracing
from recensio.plan import CostOptimizer, PlanStats

D = date


async def ledger() -> Ledger:
    led = Ledger(MemoryStore())
    text = "\n\n".join(f"clause {i} on refunds and returns" for i in range(6))
    await led.create_document("a", "A", text, effective_from=D(2025, 1, 1))
    await led.ingest(
        "a",
        "\n\n".join(f"clause {i} on refunds and exchanges" for i in range(6)),
        effective_from=D(2025, 6, 1),
    )
    return led


def by(plan, channel):
    return next(s for s in plan.scans if s.channel == channel)


async def test_post_filtered_channels_go_deeper_when_few_records_are_in_force():
    led = await ledger()
    opt = CostOptimizer()
    plan = await led.explain("refunds", 4, as_of=D(2025, 3, 1), optimizer=opt)
    assert plan.in_force == 6 and plan.records == 12
    assert by(plan, "graph").depth_factor == 2.0  # 1 / (6 / 12)
    assert by(plan, "lexical").depth_factor == 1.0  # filters while it searches
    assert any(d.rule == "depth" and d.source == "cost" for d in plan.decisions)
    blind = await led.explain("refunds", 4, optimizer=opt)  # no date: all in force
    assert by(blind, "graph").depth_factor == 1.0


async def test_the_budget_is_soft_it_lowers_depth_and_never_drops_a_channel():
    led = await ledger()
    stats = PlanStats(ms_per_row={"lexical": 1.0, "dense": 1.0, "graph": 1.0})
    opt = CostOptimizer(latency_budget_ms=10.0, stats=stats)
    plan = await led.explain("refunds", 4, as_of=D(2025, 8, 1), optimizer=opt)
    assert plan.oversample == 1 and plan.budget_ms == 10.0
    actions = [d.action for d in plan.decisions if d.source == "budget"]
    assert actions[:3] == [
        "oversample 4 -> 3",
        "oversample 3 -> 2",
        "oversample 2 -> 1",
    ]
    assert actions[-1] == "not met at oversample 1; no channel dropped"
    assert [s.channel for s in plan.scans if s.skipped] == ["exact"]  # rule, not budget
    roomy = CostOptimizer(latency_budget_ms=10_000.0, stats=stats)
    plan = await led.explain("refunds", 4, as_of=D(2025, 8, 1), optimizer=roomy)
    assert plan.oversample == 4
    assert not [d for d in plan.decisions if d.source == "budget"]


async def test_statistics_are_learned_from_the_searches_it_plans():
    led = await ledger()
    opt = CostOptimizer()
    first = await led.explain("refunds", 4, as_of=D(2025, 8, 1), optimizer=opt)
    assert by(first, "lexical").est_ms is None
    hits = await led.search("refunds", 4, as_of=D(2025, 8, 1), optimizer=opt)
    plain = await led.search(
        "refunds", 4, as_of=D(2025, 8, 1), optimizer=CostOptimizer()
    )
    assert [h.id for h in hits] == [h.id for h in plain]  # observing changes nothing
    assert opt.stats.runs["lexical"] == 1
    later = await led.explain(
        "refunds", 4, as_of=D(2025, 8, 1), optimizer=opt, analyze=True
    )
    lexical = by(later, "lexical")
    assert lexical.est_ms is not None and lexical.est_rows == 6
    actual = {c.channel: c for c in later.analysis.channels}["lexical"]
    assert actual.depth == 16 and actual.hits == 6
    text = str(later)
    assert "est rows 6" in text and "actual depth 16, 6 hits" in text


async def test_channel_spans_carry_the_estimates():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracing.instrument(provider)
    try:
        led = await ledger()
        stats = PlanStats(ms_per_row={"lexical": 0.01})
        await led.search(
            "refunds", 4, as_of=D(2025, 8, 1), optimizer=CostOptimizer(stats=stats)
        )
        span = next(
            s
            for s in exporter.get_finished_spans()
            if s.name == "recensio.channel.lexical"
        )
        assert span.attributes["recensio.est_rows"] == 6
        assert span.attributes["recensio.est_ms"] == 0.16
        assert span.attributes["recensio.latency_ms"] >= 0
    finally:
        tracing.uninstrument()
