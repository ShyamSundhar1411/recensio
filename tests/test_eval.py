import json
import sys
from datetime import date

import pytest

from recensio import Hit, Ledger, Lines, MemoryStore, Pipeline, linear
from recensio.eval import (
    CallbackTraceSink,
    GoldenQuery,
    JsonlTraceSink,
    LedgerRetriever,
    MemoryTraceSink,
    RegressionError,
    RetrievalTracer,
    Retrieved,
    Target,
    assert_no_regression,
    diff,
    evaluate,
    load_golden,
    load_report,
    percentile,
    read_traces,
    render,
    render_diff,
    save_golden,
    score_query,
    temporal_probes,
)
from recensio.eval.__main__ import main as cli
from recensio.eval.metrics import duplicate_flags

D = date


def hit(i, doc="d", seg=None, version=1, why=("lexical",), text=None, **kw):
    return Hit(
        id=i,
        text=text or f"text {i}",
        document_id=f"id-{doc}",
        document_key=doc,
        segment_id=seg or i,
        version_number=version,
        why=list(why),
        **kw,
    )


# -- golden format -------------------------------------------------------------


def test_target_matches_every_given_field():
    h = hit("r1", doc="policy", seg="s1", version=2, text="Refund window 30 days")
    assert Target(document="policy").matches(h)
    assert Target(document="id-policy", version=2).matches(h)
    assert Target(segment="s1", text="WINDOW").matches(h)
    assert not Target(document="policy", version=1).matches(h)
    assert not Target(record="r2").matches(h)


def test_golden_round_trip_and_shorthand(tmp_path):
    q = GoldenQuery(
        id="q1",
        query="refund window",
        as_of={"signed": D(2026, 1, 1), "*": D(2026, 2, 1)},
        expected=["policy"],
        tags=["lookup"],
    )
    assert q.expected[0].document == "policy" and q.scored
    path = tmp_path / "g.jsonl"
    save_golden([q], path)
    (back,) = load_golden(path)
    assert back == q


def test_load_golden_names_the_bad_line(tmp_path):
    path = tmp_path / "g.jsonl"
    path.write_text('{"id": "a", "query": "x"}\n{"query": 3}\n')
    with pytest.raises(ValueError, match=":2:"):
        load_golden(path)


# -- metrics ---------------------------------------------------------------------


def test_ranking_metrics():
    q = GoldenQuery(
        id="q",
        query="x",
        expected=[Target(document="a"), Target(document="b")],
    )
    hits = [hit("1", doc="z"), hit("2", doc="a"), hit("3", doc="a"), hit("4", doc="c")]
    r = score_query(q, hits, k=4, latency_ms=1.0)
    assert r.recall == 0.5
    assert r.rr == 0.5
    assert r.precision == 2 / 4  # both "a" lines are relevant hits
    # one target credited at rank 2; ideal has two targets at ranks 1, 2
    assert r.ndcg == pytest.approx(
        (1 / 1.584962500721156) / (1 + 1 / 1.584962500721156)
    )
    assert r.found == [2, None] and r.missed == ["document=b"]
    assert r.relevant_channels == {"lexical": 1} and r.unique_channels == {"lexical": 1}


def test_temporal_violations_are_classified():
    q = GoldenQuery(
        id="q",
        query="x",
        as_of=D(2026, 3, 1),
        must_not=[Target(segment="old")],
    )
    hits = [
        hit("ok", valid_from=D(2026, 1, 1)),
        hit("early", valid_from=D(2026, 4, 1)),
        hit("late", valid_from=D(2025, 1, 1), valid_to=D(2026, 3, 1)),
        hit("old", seg="old", valid_from=D(2025, 1, 1)),
        hit("other", scope="tenant-b", valid_from=D(2025, 1, 1)),
    ]
    r = score_query(q, hits, k=10, latency_ms=1.0)
    assert r.violations == {
        "not_yet_valid": 1,
        "superseded": 1,
        "must_not": 1,
        "wrong_scope": 1,
    }
    assert [h.violation for h in r.hits][0] is None


def test_per_basis_as_of_is_used_for_violations():
    q = GoldenQuery(
        id="q", query="x", as_of={"signed": D(2026, 1, 10), "*": D(2026, 6, 1)}
    )
    on_signed = hit("a", valid_from=D(2026, 2, 1), metadata={"basis": "signed"})
    other = hit("b", valid_from=D(2026, 2, 1), metadata={"basis": "shipped"})
    r = score_query(q, [on_signed, other], k=5, latency_ms=0)
    assert r.violations == {"not_yet_valid": 1}


def test_duplicates_exact_and_near():
    texts = [
        "- Certificate of Origin",
        "-  certificate of origin",
        "Certificate of origin issued by the chamber",
        "certificate of origin issued by the chamber of commerce",
        "something else",
    ]
    assert duplicate_flags(texts) == [False, True, False, False, False]
    assert duplicate_flags(texts, near=0.8) == [False, True, False, True, False]


def test_percentile_nearest_rank():
    assert percentile([5, 1, 3, 2, 4], 50) == 3
    assert percentile([1, 2, 3, 4, 100], 95) == 100
    assert percentile([], 50) == 0.0


# -- runner over a ledger --------------------------------------------------------


@pytest.fixture
async def ledger():
    led = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await led.create_document(
        "policy:refunds",
        "Refunds",
        "Refunds are allowed within 14 days of purchase\n"
        "Annual plans are refunded pro rata after cancellation\n"
        "Contact support by email for refund requests",
        effective_from=D(2025, 1, 1),
    )
    await led.ingest(
        doc.id,
        "Refunds are allowed within 30 days of purchase\n"
        "Annual plans are refunded pro rata after cancellation\n"
        "Contact support by email for refund requests",
        effective_from=D(2026, 3, 1),
    )
    await led.create_document(
        "policy:shipping",
        "Shipping",
        "Orders ship within two business days\nExpress delivery costs extra",
        effective_from=D(2025, 6, 1),
    )
    return led


async def test_temporal_probes_from_history(ledger):
    probes = await temporal_probes(ledger)
    by_id = {p.id: p for p in probes}
    revision = [p for p in probes if "temporal:revision" in p.tags]
    assert len(revision) == 2
    on = next(p for p in revision if p.id.endswith(":on"))
    before = next(p for p in revision if p.id.endswith(":before"))
    assert on.as_of == D(2026, 3, 1) and before.as_of == D(2026, 2, 28)
    assert on.expected[0].version == 2 and before.expected[0].version == 1
    assert on.must_not[0].segment == before.expected[0].segment
    assert before.must_not[0].segment == on.expected[0].segment
    assert "30 days" in on.query
    initial = [p for p in probes if "temporal:initial" in p.tags]
    assert len(initial) == 4  # one segment per first version, two dates each
    assert all(p.source.startswith("version history") for p in by_id.values())


async def test_point_in_time_pipeline_has_no_violations(ledger):
    golden = await temporal_probes(ledger)
    report = await evaluate(golden, LedgerRetriever(ledger, linear()), k=3)
    m = report.overall
    assert m.recall == 1.0 and m.temporal_violation_rate == 0.0
    assert m.n == len(golden) and m.n_scored == sum(1 for g in golden if g.expected)
    assert set(m.stages_p50_ms) == {"corpus", "pipeline"}
    assert "temporal:revision" in report.by_tag
    assert report.config["channels"] == ["exact", "lexical", "dense"]


async def test_a_retriever_without_point_in_time_is_caught(ledger):
    golden = await temporal_probes(ledger)
    corpus = await ledger.corpus()

    async def unfiltered(q: GoldenQuery, k: int):
        return await linear().search(q.query, k, corpus=corpus)  # no as_of

    report = await evaluate(golden, unfiltered, k=3)
    assert report.overall.temporal_violation_rate > 0
    assert report.overall.violations.get("must_not", 0) > 0


async def test_evaluate_accepts_plain_search_and_reports_errors():
    class Plain:
        async def search(self, query, k):  # no as_of: not passed
            if query == "boom":
                raise RuntimeError("down")
            return [{"id": "x", "text": query, "metadata": {}}]

    golden = [
        GoldenQuery(id="a", query="hello", expected=[Target(record="x")]),
        GoldenQuery(id="b", query="boom", as_of=D(2026, 1, 1)),
    ]
    report = await evaluate(golden, Plain(), k=5, warmup=0)
    assert report.overall.recall == 1.0 and report.overall.errors == 1
    assert report.queries[1].error == "RuntimeError: down"


async def test_pipeline_needs_a_corpus_or_ledger(ledger):
    with pytest.raises(ValueError):
        await evaluate([], Pipeline([]))
    report = await evaluate(
        [GoldenQuery(id="a", query="refund", expected=["policy:refunds"])],
        linear(),
        ledger=ledger,
        k=3,
    )
    assert report.overall.recall == 1.0


async def test_retrieved_carries_stage_timings():
    async def fn(q, k):
        return Retrieved([hit("1", doc="a")], {"embed": 2.0})

    report = await evaluate([GoldenQuery(id="a", query="x", expected=["a"])], fn)
    assert report.overall.stages_p50_ms == {"embed": 2.0}


# -- reports, diff, gate -------------------------------------------------------


async def _report(name, docs):
    async def fn(q, k):
        return [hit(str(i), doc=d) for i, d in enumerate(docs[q.id])]

    golden = [
        GoldenQuery(id="q1", query="x", expected=["a"], tags=["t1"]),
        GoldenQuery(id="q2", query="y", expected=["b"], tags=["t2"]),
    ]
    return await evaluate(golden, fn, k=3, name=name, warmup=0)


async def test_diff_marks_regressions_and_gate_raises(tmp_path):
    base = await _report("base", {"q1": ["a"], "q2": ["b"]})
    worse = await _report("cand", {"q1": ["a"], "q2": ["z", "z2"]})
    d = diff(base, worse)
    regressed = {(r.group, r.metric) for r in d.regressions}
    assert ("all", "recall") in regressed and ("t2", "mrr") in regressed
    assert ("t1", "recall") not in regressed
    text = render_diff(d, colour=False)
    assert "REGRESSION" in text and "regression(s)" in text
    with pytest.raises(RegressionError, match="all/recall"):
        assert_no_regression(worse, base, latency=False)
    # a tolerance wide enough lets it through
    assert_no_regression(
        worse,
        base,
        dict.fromkeys(
            ("recall", "recall@1", "mrr", "ndcg", "hit_rate", "precision"), 1.0
        ),
        latency=False,
    )
    path = base.save(tmp_path / "base.json")
    assert load_report(path).overall == base.overall
    assert "R@3" in render(base) and "t2" in render(base, tags=["t*"])
    assert "t2" not in render(base, tags=False)


def test_latency_regression_needs_both_relative_and_absolute():
    from recensio.eval.report import Tolerance, _status

    tol = Tolerance(relative=0.5, absolute_ms=5.0)
    assert _status("latency_p50_ms", 10.0, 14.0, tol) == "worse"  # +40%
    assert _status("latency_p50_ms", 1.0, 4.0, tol) == "worse"  # +3 ms
    assert _status("latency_p50_ms", 10.0, 20.0, tol) == "regression"
    assert _status("temporal_violation_rate", 0.0, 0.01, Tolerance()) == "regression"


# -- tracer ----------------------------------------------------------------------


async def test_tracer_records_each_retrieval(ledger, tmp_path):
    memory = MemoryTraceSink()
    traced = RetrievalTracer(memory).wrap(LedgerRetriever(ledger, linear()))
    out = await traced.search(
        "  Refund   WINDOW ", k=3, as_of=D(2026, 4, 1), trace_context={"run": "r1"}
    )
    assert out.hits
    (event,) = memory.events
    assert event.normalised == "refund window" and event.k == 3
    assert event.as_of == D(2026, 4, 1) and event.context == {"run": "r1"}
    assert event.plan["channels"] == ["exact", "lexical", "dense"]
    assert event.hits[0].why and event.latency_ms > 0
    assert not event.empty and set(event.stages_ms) == {"corpus", "pipeline"}

    path = tmp_path / "t.jsonl"
    traced = RetrievalTracer(JsonlTraceSink(path)).wrap(
        LedgerRetriever(ledger, linear())
    )
    await traced.search("nothing matches zzzz", k=3, as_of=D(2026, 4, 1))
    (event,) = read_traces(path)
    assert event.empty and not event.weak


async def test_tracer_flags_weak_and_survives_a_failing_sink():
    seen = []

    async def sink(event):
        seen.append(event)
        raise RuntimeError("table locked")

    class One:
        async def search(self, query, k, **kw):
            return [hit("1", why=("dense",))]

    traced = RetrievalTracer(CallbackTraceSink(sink)).wrap(One())
    hits = await traced.search("q", k=1)
    assert len(hits) == 1 and seen[0].weak


async def test_tracer_records_errors_and_reraises():
    memory = MemoryTraceSink()

    class Broken:
        async def search(self, query, k, **kw):
            raise ValueError("bad")

    with pytest.raises(ValueError):
        await RetrievalTracer(memory).wrap(Broken()).search("q", k=1)
    assert memory.events[0].error == "ValueError: bad"


# -- command line ----------------------------------------------------------------


def test_cli_run_show_diff(tmp_path, monkeypatch, capsys):
    module = tmp_path / "evalfactory.py"
    module.write_text(
        "from recensio import Hit\n"
        "class R:\n"
        "    async def search(self, query, k, **kw):\n"
        "        return [Hit(id='1', text=query, document_key='a', why=['lexical'])]\n"
        "def good():\n"
        "    return R()\n"
        "async def bad():\n"
        "    async def fn(q, k):\n"
        "        return []\n"
        "    return fn\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    golden = tmp_path / "g.jsonl"
    golden.write_text(json.dumps({"id": "q", "query": "x", "expected": ["a"]}) + "\n")
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert (
        cli(
            [
                "run",
                "--golden",
                str(golden),
                "--pipeline",
                "evalfactory:good",
                "--out",
                str(a),
            ]
        )
        == 0
    )
    assert (
        cli(
            [
                "run",
                "--golden",
                str(golden),
                "--pipeline",
                "evalfactory:bad",
                "--out",
                str(b),
            ]
        )
        == 0
    )
    assert cli(["show", str(a)]) == 0
    assert cli(["diff", str(a), str(b), "--no-latency"]) == 0
    assert cli(["diff", str(a), str(b), "--fail-on-regression", "--no-latency"]) == 1
    out = capsys.readouterr().out
    assert "REGRESSION" in out
    sys.modules.pop("evalfactory", None)
