"""The rule optimizer, legacy and the presets; question-word rewriting."""

import importlib.util
from datetime import date
from pathlib import Path

import pytest

from recensio import Ledger, MemoryStore, Pattern, RegexExtractor
from recensio.eval import evaluate, load_golden
from recensio.plan import Preset
from recensio.query.stopwords import QuestionWords
from recensio.retrieval import BM25, RRF, Exact, Pipeline, hybrid_graph
from recensio.retrieval.pipeline import _dense

D = date
HERE = Path(__file__).parent.parent / "examples" / "quality"
_spec = importlib.util.spec_from_file_location("quality_fixture_o", HERE / "fixture.py")
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)

ALL = ["none", "legacy", "rule", "fast", "balanced", "audit-exact"]


def test_question_words_and_list_markers_are_dropped_from_the_query():
    q = QuestionWords()
    assert q("can I fly a small drone at night?") == "fly a small drone at night?"
    assert q("What does (i) say about R7 and 8518.30") == "say R7 and 8518.30"
    assert q("how do I") == "how do I"  # nothing left: unchanged
    assert q("Minimum age (a)(2) for pilots") == "Minimum age for pilots"


async def ledger() -> Ledger:
    led = Ledger(
        MemoryStore(), extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")])
    )
    await led.create_document(
        "night",
        "Night",
        "R1: no person may operate a small aircraft during night\n\n"
        "(i) civil twilight counts as night\n\n(ii) lighting is required",
        effective_from=D(2016, 8, 29),
    )
    await led.ingest(
        "night",
        "R1: a person may operate at night with lighting\n\n"
        "(i) night training is required\n\n(ii) lighting visible for three miles",
        effective_from=D(2021, 4, 21),
    )
    await led.create_document(
        "people",
        "People",
        "R2: no person may operate a small aircraft over a human being",
        effective_from=D(2016, 8, 29),
    )
    return led


async def test_rule_records_each_decision():
    led = await ledger()
    plan = await led.explain(
        "can I fly at night", 3, as_of=D(2019, 6, 1), optimizer="rule"
    )
    rules = {d.rule: d for d in plan.decisions}
    assert plan.rewritten == "fly at night"
    assert {s.channel: s.skipped for s in plan.scans}[
        "exact"
    ] == "query names no entity"
    assert rules["hashing"].action == "dense weight 1 -> 0.5"
    assert plan.weights["dense"] == 0.5
    assert {s.channel: s.query for s in plan.scans}["lexical"] == "rewritten"
    named = await led.explain("R1 at night", 3, as_of=D(2019, 6, 1), optimizer="rule")
    assert {s.channel: s.skipped for s in named.scans}["exact"] is None
    again = await led.explain(
        "can I fly at night", 3, as_of=D(2019, 6, 1), optimizer="rule"
    )
    assert (
        again.fingerprint == plan.fingerprint != (await led.explain("x", 3)).fingerprint
    )


async def test_none_can_opt_into_question_words():
    led = await ledger()
    corpus = await led.corpus()
    opted = hybrid_graph(query_rewrite=QuestionWords())
    plain = hybrid_graph()
    q = "can I fly at night"
    a = await opted.search(q, 3, corpus=corpus, as_of=D(2019, 6, 1))
    b = await plain.search("fly at night", 3, corpus=corpus, as_of=D(2019, 6, 1))
    assert [h.id for h in a] == [h.id for h in b]


async def test_legacy_is_the_old_ranking():
    led = await ledger()
    corpus = await led.corpus()
    old = Pipeline(
        [Exact(prefilter=False), BM25(prefilter=False), _dense(None, None)]
        + hybrid_graph().channels[3:],
        fuse=RRF(tiebreak="id"),
        filter_stage="fused",
    )
    for q, on in (
        ("night lighting", D(2019, 6, 1)),
        ("operate small aircraft", D(2022, 1, 1)),
    ):
        want = await old.search(q, 4, corpus=corpus, as_of=on)
        got = await led.search(q, 4, as_of=on, optimizer="legacy", track=False)
        assert [(h.id, h.score) for h in got] == [(h.id, h.score) for h in want]


async def test_fast_and_audit_exact_settings():
    led = await ledger()
    fast = await led.explain("night lighting", 3, as_of=D(2022, 1, 1), optimizer="fast")
    skipped = {s.channel: s.skipped for s in fast.scans}
    assert skipped["graph"] and skipped["dense"] and skipped["lexical"] is None
    assert (fast.oversample, fast.max_rounds, fast.dedupe) == (2, 2, "exact")
    audit = await led.explain(
        "night lighting", 3, as_of=D(2022, 1, 1), optimizer="audit-exact"
    )
    lexical = next(s for s in audit.scans if s.channel == "lexical")
    assert lexical.depth_fixed == audit.records and audit.max_rounds == 32
    defaults = hybrid_graph().fuse.weights
    assert audit.weights == {c: defaults[c] for c in audit.weights}  # never re-weighted
    assert all(s.skipped is None for s in audit.scans)


def test_preset_overrides_and_refusals():
    assert Preset("balanced", oversample=6).overrides == {"oversample": 6}
    with pytest.raises(ValueError):
        Preset("fastest")
    with pytest.raises(ValueError):
        Preset("fast", depth=3)


async def test_overrides_are_applied_and_recorded():
    led = await ledger()
    plan = await led.explain(
        "night", 3, optimizer=Preset("balanced", oversample=6, weights={"graph": 0.0})
    )
    assert plan.oversample == 6 and plan.weights["graph"] == 0.0
    assert {d.action for d in plan.decisions if d.rule == "override"} == {
        "oversample = 6",
        "weights = {'graph': 0.0}",
    }


@pytest.mark.parametrize("optimizer", ALL)
async def test_every_optimizer_keeps_time_and_citations_right(optimizer):
    target = await fixture.build()
    golden = load_golden(fixture.GOLDEN)
    report = await evaluate(golden, target, k=5, optimizer=optimizer)
    assert report.overall.temporal_violation_rate == 0.0
    assert report.config["optimizer"] == optimizer
    assert all(q.plan for q in report.queries)
    led = target.ledger
    for q in golden:
        for h in await led.search(
            q.query, 5, as_of=q.as_of, optimizer=optimizer, track=False
        ):
            assert h.citation() is not None
