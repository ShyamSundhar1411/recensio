from datetime import date

import pytest

from recensio import (
    BM25,
    RRF,
    Dense,
    Exact,
    Graph,
    HashingEmbedder,
    HybridRetriever,
    Ledger,
    Lines,
    MemoryStore,
    Pattern,
    Pipeline,
    Record,
    RegexExtractor,
    Tokenizer,
    hybrid_graph,
    linear,
)

D = date

EXTRACTOR = RegexExtractor(
    [
        Pattern("rule", r"\b(R\d+)\b"),
        Pattern(
            "setting",
            r"^([a-z]+(?:_[a-z]+)+):",
            relation="defines",
            when=lambda md: md.get("kind") == "config",
        ),
        Pattern("setting", r"\b([a-z]+(?:_[a-z]+)+)\b"),
        Pattern(
            "code",
            r"\b(\d{4}(?:\.\d{2}){0,2})\b",
            normalise=lambda v: v.replace(".", ""),
        ),
    ]
)


def test_tokenizer_keeps_codes_intact():
    tokens = Tokenizer()("HS 8518.30 under R31, CIF value 10,000 approval_limit")
    assert {
        "8518.30",
        "r31",
        "cif",
        "10000",
        "approval_limit",
        "approval",
        "limit",
    } <= set(tokens)


async def build(**records):
    return HybridRetriever(HashingEmbedder(), EXTRACTOR)


def rec(i, text, **kw):
    return Record(id=i, text=text, document_id=kw.pop("doc", i), segment_id=i, **kw)


async def test_exact_id_beats_paraphrase_noise():
    hr = HybridRetriever(HashingEmbedder(), EXTRACTOR)
    hr.index(
        [
            rec(
                "noise1",
                "approval needed for approval of approvals above the approval line",
            ),
            rec("noise2", "the approval rule for approvals"),
            rec(
                "target",
                "Approvals are recorded in the register",
                metadata={"entity": "rule:R7"},
            ),
        ]
    )
    hits = await hr.search("R7 approval", k=3)
    assert hits[0].id == "target" and "exact" in hits[0].why


async def test_paraphrase_found_by_dense_when_no_keyword_overlaps():
    hr = HybridRetriever(HashingEmbedder(), EXTRACTOR)
    hr.index(
        [
            rec("a", "Commercial invoices require attestation by the ministry"),
            rec("b", "Containers are sealed at the port"),
        ]
    )
    hits = await hr.search("attesting paperwork", k=1)
    assert hits[0].id == "a"
    assert hits[0].why == ["dense"]


async def test_superseded_record_is_never_returned():
    hr = HybridRetriever(HashingEmbedder(), EXTRACTOR)
    hr.index(
        [
            rec(
                "old",
                "refund window is 30 days",
                valid_from=D(2025, 1, 1),
                valid_to=D(2026, 1, 1),
            ),
            rec("new", "refund window is 14 days", valid_from=D(2026, 1, 1)),
        ]
    )
    hits = await hr.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert [h.id for h in hits] == ["new"]
    past = await hr.search("refund window", k=5, as_of=D(2025, 6, 1))
    assert [h.id for h in past] == ["old"]


async def test_oversampling_does_not_starve_after_filtering():
    records = [
        rec(
            f"old{i}",
            f"refund policy clause {i}",
            valid_from=D(2020, 1, 1),
            valid_to=D(2021, 1, 1),
        )
        for i in range(40)
    ] + [rec("current", "refund policy clause current", valid_from=D(2021, 1, 1))]
    hr = HybridRetriever(HashingEmbedder(), EXTRACTOR, oversample=2)
    hr.index(records)
    hits = await hr.search("refund policy clause", k=1, as_of=D(2024, 1, 1))
    assert [h.id for h in hits] == ["current"]


async def rule_ledger():
    ledger = Ledger(MemoryStore(), segmenter=Lines(), extractor=EXTRACTOR)
    rule, _ = await ledger.create_document(
        "rule:R7",
        "Rule R7",
        "R7: big purchases need sign-off above approval_limit",
        effective_from=D(2025, 1, 1),
        metadata={"entity": "rule:R7"},
    )
    config, _ = await ledger.create_document(
        "config",
        "Settings",
        "approval_limit: 5000\nretention_days: 30",
        effective_from=D(2025, 1, 1),
        kind="config",
    )
    return ledger, rule, config


async def test_graph_finds_a_segment_through_a_reference_edge():
    ledger, rule, config = await rule_ledger()
    hits = await ledger.search("R7", k=5, as_of=D(2025, 6, 1))
    by_text = {h.text: h for h in hits}
    target = by_text["approval_limit: 5000"]
    assert "graph" in target.why
    assert ("rule:R7", "references", "setting:approval_limit") in target.paths
    # no lexical or dense overlap with the query
    corpus = await ledger.corpus()
    assert target.id not in {i for i, _ in corpus.bm25.search("R7", 10)}


async def test_an_edge_superseded_before_as_of_is_not_traversed():
    ledger, rule, _ = await rule_ledger()
    await ledger.ingest(
        rule.id, "R7: big purchases need two signatures", effective_from=D(2026, 1, 1)
    )
    later = await ledger.search("R7", k=5, as_of=D(2026, 6, 1))
    assert "approval_limit: 5000" not in {h.text for h in later}
    earlier = await ledger.search("R7", k=5, as_of=D(2025, 6, 1))
    assert "approval_limit: 5000" in {h.text for h in earlier}


async def test_pipeline_composition_order_and_weights():
    ledger, _, _ = await rule_ledger()
    corpus = await ledger.corpus()
    only_lexical = Pipeline([BM25()])
    hits = await only_lexical.search("retention days", k=2, corpus=corpus)
    assert hits[0].why == ["lexical"]
    heavy_graph = Pipeline(
        [Graph(hops=2), BM25(), Exact()],
        fuse=RRF(k=60, weights={"graph": 5.0, "lexical": 0.1}, pin_exact=False),
    )
    hits = await heavy_graph.search("R7", k=3, corpus=corpus)
    assert "graph" in hits[0].why
    custom = Pipeline([Dense(HashingEmbedder(), min_score=0.0)])
    assert (await custom.search("signatures", k=1, corpus=corpus))[0].why == ["dense"]


async def test_presets():
    ledger, _, _ = await rule_ledger()
    corpus = await ledger.corpus()
    assert [c.name for c in linear().channels] == ["exact", "lexical", "dense"]
    assert [c.name for c in hybrid_graph().channels] == [
        "exact",
        "lexical",
        "dense",
        "graph",
    ]
    lin = await linear().search("R7", k=5, corpus=corpus)
    assert all("graph" not in h.why for h in lin)
    graph = await hybrid_graph().search("R7", k=5, corpus=corpus)
    assert any("graph" in h.why for h in graph)


async def test_hierarchy_codes_match_by_prefix():
    ext = RegexExtractor(
        [
            Pattern(
                "hs",
                r"\b(\d{4}(?:\.?\d{2}){0,2})\b",
                normalise=lambda v: v.replace(".", ""),
                hierarchy=lambda v: [v[:n] for n in (4, 2) if len(v) > n],
            ),
            Pattern("hs", r"prefix: '?(\d{2,8})", relation="defines"),
        ]
    )
    hr = HybridRetriever(HashingEmbedder(), ext)
    hr.index(
        [
            rec("p", "prefix: '8517' telecom approval"),
            rec("q", "prefix: '30' medicines"),
        ]
    )
    hits = await hr.search("HS 8517.62 smartwatch", k=2)
    assert hits[0].id == "p" and "exact" in hits[0].why


@pytest.mark.parametrize("weights", [{"dense": 0.0}, {"lexical": 0.0}])
async def test_weights_can_switch_channels_off(weights):
    hr = HybridRetriever(
        HashingEmbedder(), EXTRACTOR, weights={**RRF().weights, **weights}
    )
    hr.index([rec("a", "refund window 14 days")])
    assert (await hr.search("refund window", k=1))[0].id == "a"
