"""Point-in-time search ranks as if the index held only the snapshot in force."""

from dataclasses import dataclass
from datetime import date

import pytest

from recensio import Hit, Ledger, MemoryStore, Record
from recensio.retrieval import BM25, RRF, Corpus, Pipeline, SearchTrace, linear

D = date


async def history() -> Ledger:
    ledger = Ledger(MemoryStore())
    await ledger.create_document(
        "night",
        "Night operations",
        "No person may operate a small aircraft during night.\n\n"
        "Civil twilight counts as night for this section.",
        effective_from=D(2016, 8, 29),
    )
    await ledger.ingest(
        "night",
        "A person may operate a small aircraft at night with lighting visible "
        "for three statute miles.\n\nNight operations need recurrent night "
        "training.\n\nNight is the time between evening and morning twilight.",
        effective_from=D(2021, 4, 21),
    )
    await ledger.create_document(
        "visibility",
        "Visibility",
        "Minimum flight visibility is three statute miles from the control station.",
        effective_from=D(2016, 8, 29),
    )
    await ledger.create_document(
        "waivers",
        "Waivers",
        "A certificate of waiver may allow a small aircraft operation that "
        "deviates from this part.",
        effective_from=D(2016, 8, 29),
    )
    return ledger


def snapshot(corpus: Corpus, on: date) -> Corpus:
    return Corpus(
        [
            r
            for r in corpus.records.values()
            if r.valid_from <= on and (r.valid_to is None or r.valid_to > on)
        ],
        windows=None,
    )


@pytest.mark.parametrize("on", [D(2019, 6, 1), D(2022, 6, 1)])
async def test_bm25_scores_like_an_index_of_the_snapshot(on):
    corpus = await (await history()).corpus()
    only = snapshot(corpus, on)
    query = "can I fly a small aircraft at night"
    got = await Pipeline([BM25()], dedupe=None).search(
        query, 5, corpus=corpus, as_of=on
    )
    want = await Pipeline([BM25()], dedupe=None).search(query, 5, corpus=only)
    assert [(h.id, round(h.channel_scores["lexical"], 9)) for h in got] == [
        (h.id, round(h.channel_scores["lexical"], 9)) for h in want
    ]


@pytest.mark.parametrize("on", [D(2019, 6, 1), D(2022, 6, 1)])
async def test_fused_ranking_is_the_snapshots_ranking(on):
    corpus = await (await history()).corpus()
    only = snapshot(corpus, on)
    query = "small aircraft at night visibility"
    got = await linear().search(query, 5, corpus=corpus, as_of=on)
    want = await linear().search(query, 5, corpus=only)
    assert [(h.id, h.score) for h in got] == [(h.id, h.score) for h in want]


@dataclass
class Fixed:
    """A channel that returns a fixed ranking."""

    name: str
    hits: list[Hit]
    seeded: bool = False

    async def retrieve(self, query, ctx):
        return [h.model_copy(deep=True) for h in self.hits[: ctx.limit]]


def hit(i, channel, valid_to=None):
    r = Record(
        id=i,
        text=f"text {i}",
        document_id=i,
        segment_id=i,
        valid_from=D(2020, 1, 1),
        valid_to=valid_to,
    )
    return Hit.from_record(r, 1.0, channel)


async def test_a_superseded_candidate_does_not_take_a_fusion_rank():
    old = hit("a-old", "lexical", valid_to=D(2021, 1, 1))
    pipe = Pipeline(
        [
            Fixed("lexical", [old, hit("b-current", "lexical")]),
            Fixed("dense", [hit("c-other", "dense")]),
        ],
        fuse=RRF(k=60, weights={"lexical": 1.01, "dense": 1.0}),
    )
    trace = SearchTrace()
    hits = await pipe.search("q", 2, as_of=D(2022, 1, 1), trace=trace)
    # b-current is lexical's best answer in force: rank 1 there, not 2
    assert [h.id for h in hits] == ["b-current", "c-other"]
    assert hits[0].score == round(1.01 / 61, 6)
    assert [(d.hit.id, d.reason) for d in trace.last.dropped] == [
        ("a-old", "superseded")
    ]
    assert trace.last.channels[0].hits[0].id == "a-old"  # what the channel said


def scored(i, channel, score):
    h = hit(i, channel)
    h.score = score
    h.channel_scores = {channel: score}
    return h


def test_rrf_ties_break_on_normalised_channel_scores_not_ids():
    # mirrored ranks give equal RRF scores; "z-strong" has the stronger evidence
    fused = RRF()(
        [
            (
                "lexical",
                [
                    scored("z-strong", "lexical", 9.0),
                    scored("a-weak", "lexical", 3.0),
                    scored("m", "lexical", 1.0),
                ],
            ),
            (
                "dense",
                [
                    scored("a-weak", "dense", 0.30),
                    scored("z-strong", "dense", 0.29),
                    scored("m", "dense", 0.1),
                ],
            ),
        ]
    )
    assert fused[0].score == fused[1].score
    assert [h.id for h in fused][:2] == ["z-strong", "a-weak"]
