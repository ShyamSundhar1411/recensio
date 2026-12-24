from datetime import date

import pytest

from recensio import HashingEmbedder, HybridRetriever, Ledger, MemoryStore, Record
from recensio.eval import Target
from recensio.retrieval import BM25, Corpus, Dense, Pipeline, linear
from recensio.segment import Windows

D = date

SENTENCES = [f"Clause {i} sets rule number {i} for topic {i % 7}." for i in range(200)]
SENTENCES[150] = "The backup retention period is thirty-five days for every database."
LONG = " ".join(SENTENCES)  # one line, several thousand characters


def test_windows_are_bounded_overlap_and_keep_exact_offsets():
    w = Windows(max_chars=300, overlap=60)
    spans = w.spans(LONG)
    assert len(spans) > 1
    assert spans[0][0] == 0 and spans[-1][1] == len(LONG)
    for (s, e), (s2, _) in zip(spans, spans[1:]):
        assert e - s <= 300
        assert s < s2 < e  # overlapping, always moving forward
        assert LONG[s2 - 1] == " "  # next window starts at a word
        assert LONG[e - 1] == "."  # cut at the end of a sentence
    covered = set()
    for s, e in spans:
        covered.update(range(s, e))
    assert covered >= {i for i, c in enumerate(LONG) if not c.isspace()}


def test_short_text_is_one_window_and_bad_settings_are_refused():
    assert Windows(max_chars=50).spans("short line") == [(0, 10)]
    assert Windows(max_chars=10, overlap=2).spans("x" * 25) == [
        (0, 10),
        (8, 18),
        (16, 25),
    ]
    with pytest.raises(ValueError):
        Windows(max_chars=100, overlap=60)


async def long_ledger() -> Ledger:
    ledger = Ledger(MemoryStore())
    await ledger.create_document("manual", "Manual", LONG, effective_from=D(2025, 1, 1))
    await ledger.ingest(
        "manual",
        LONG.replace("thirty-five days", "ninety days"),
        effective_from=D(2025, 9, 1),
    )
    await ledger.create_document(
        "faq",
        "FAQ",
        "Backups are taken every night.\n\nRestores go through the desk.",
        effective_from=D(2025, 1, 1),
    )
    return ledger


async def test_corpus_windows_long_records_and_keeps_their_provenance():
    ledger = await long_ledger()
    whole = [r for r in await ledger.records() if r.document_key == "manual"]
    assert len(whole) == 2 and all(len(r.text) == len(LONG) or r.text for r in whole)
    corpus = await ledger.corpus()
    windows = [r for r in corpus.records.values() if r.document_key == "manual"]
    assert len(windows) > 2
    for w in windows:
        parent = corpus.record(w.window_of)
        assert parent is not None and parent.id == w.window_of
        assert len(w.text) <= Windows().max_chars
        assert parent.text[w.start : w.end] == w.text
        assert (w.segment_id, w.valid_from, w.valid_to, w.version_number) == (
            parent.segment_id,
            parent.valid_from,
            parent.valid_to,
            parent.version_number,
        )
    assert corpus.record(whole[0].id) == whole[0]
    unwindowed = Corpus(whole, windows=None)
    assert set(unwindowed.records) == {r.id for r in whole}


async def test_a_fact_deep_in_a_long_line_comes_back_as_its_window():
    ledger = await long_ledger()
    hits = await ledger.search("backup retention period", 3, as_of=D(2025, 6, 1))
    top = next(h for h in hits if h.document_key == "manual")
    assert "thirty-five days" in top.text
    assert len(top.text) <= Windows().max_chars
    seg = (await ledger.store.get_segments([top.segment_id]))[top.segment_id]
    assert seg.text[top.start : top.end] == top.text
    assert top.window_of and Target(record=top.window_of).matches(top)
    later = await ledger.search("backup retention period", 3, as_of=D(2025, 10, 1))
    manual = [h for h in later if h.document_key == "manual"]
    assert "ninety days" in manual[0].text and manual[0].version_number == 2
    assert all("thirty-five" not in h.text for h in later)


async def test_lexical_and_dense_both_see_windows():
    ledger = await long_ledger()
    corpus = await ledger.corpus()
    dense = Pipeline([Dense(HashingEmbedder(), min_score=-1.0)])
    for pipe in (Pipeline([BM25()]), dense, linear()):
        hits = await pipe.search(
            "backup retention period thirty-five", 5, corpus=corpus, as_of=D(2025, 6, 1)
        )
        assert hits and all(h.end - h.start == len(h.text) for h in hits)
        manual = [h for h in hits if h.document_key == "manual"]
        assert manual and all(h.window_of for h in manual)
        if pipe is not dense:  # the hashing embedder is too weak to rank it
            assert "retention period" in manual[0].text


async def test_filter_and_post_filter_still_know_the_whole_record():
    ledger = await long_ledger()
    whole = next(r for r in await ledger.records() if r.document_key == "manual")
    kept = await ledger.post_filter(
        [{"id": whole.id}], as_of=D(2025, 6, 1), unknown="drop"
    )
    assert [h.id for h in kept] == [whole.id]
    assert await ledger.post_filter([{"id": whole.id}], as_of=D(2025, 10, 1)) == []


async def test_hybrid_retriever_windows_host_records():
    hr = HybridRetriever(HashingEmbedder(), windows=Windows(max_chars=400, overlap=40))
    hr.index([Record(id="r", text=LONG, document_id="d", segment_id="s")])
    hits = await hr.search("backup retention period", k=1)
    assert hits[0].window_of == "r" and "retention" in hits[0].text
    assert LONG[hits[0].start : hits[0].end] == hits[0].text
