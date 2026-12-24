from datetime import date

from recensio import HashingEmbedder, HybridRetriever, Ledger, MemoryStore, Record
from recensio.eval.metrics import duplicate_flags
from recensio.retrieval import Dedupe, SearchTrace, hybrid_graph, linear

D = date

LONG = (
    "Refunds are issued to the original payment method within the refund "
    "window, which is thirty days from the date of delivery for every order "
    "placed through the online store or the mobile application."
)


def rec(i, text, **kw):
    return Record(id=i, text=text, document_id=kw.pop("doc", i), segment_id=i, **kw)


async def history_ledger():
    ledger = Ledger(MemoryStore())
    await ledger.create_document(
        "refunds",
        "Refunds",
        f"{LONG}\n\nContact support for exceptions.\n\nOpened items are refunded."
        "\n\nContact support for exceptions.",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        "refunds",
        f"{LONG.replace('thirty', 'fourteen')}\n\nContact support for exceptions."
        "\n\nOpened items are refunded.\n\nContact support for exceptions.",
        effective_from=D(2025, 7, 1),
    )
    await ledger.create_document(
        "shipping",
        "Shipping",
        "Express orders ship the same day.\n\nContact support for exceptions.",
        effective_from=D(2025, 1, 1),
    )
    return ledger


async def test_repeated_text_collapses_into_one_hit():
    ledger = await history_ledger()
    hits = await ledger.search("contact support for exceptions", 5, as_of=D(2025, 8, 1))
    texts = [h.text for h in hits]
    assert texts.count("Contact support for exceptions.") == 1
    assert not any(duplicate_flags(texts))
    top = next(h for h in hits if h.text == "Contact support for exceptions.")
    # the copies folded into it stay citable
    assert len(top.duplicates) == 2
    corpus = await ledger.corpus()
    assert {corpus.records[i].document_key for i in top.duplicates} <= {
        "refunds",
        "shipping",
    }


async def test_near_duplicate_versions_keep_the_one_in_force():
    ledger = await history_ledger()
    hits = await ledger.search("refund window delivery", 5)  # no date: all history
    window = [h for h in hits if "refund window" in h.text]
    assert len(window) == 1
    assert window[0].version_number == 2 and "fourteen" in window[0].text
    assert len(window[0].duplicates) == 1
    assert not any(duplicate_flags([h.text for h in hits]))


async def test_in_force_copy_wins_even_when_ranked_lower():
    hr = HybridRetriever(HashingEmbedder())
    hr.index(
        [
            rec(
                "old", LONG + " Old.", valid_from=D(2025, 1, 1), valid_to=D(2025, 7, 1)
            ),
            rec("new", LONG, valid_from=D(2025, 7, 1)),
        ]
    )
    hits = await hr.search("refund window old", k=2)
    assert [h.id for h in hits] == ["new"]
    assert hits[0].duplicates == ["old"]


async def test_collapsing_does_not_starve_k():
    records = [rec(f"dup{i}", "the same boilerplate line") for i in range(12)] + [
        rec(f"other{i}", f"boilerplate line variant number {i} with more words")
        for i in range(5)
    ]
    hr = HybridRetriever(HashingEmbedder(), oversample=1)
    hr.index(records)
    hits = await hr.search("boilerplate line", k=4)
    assert len(hits) == 4
    assert not any(duplicate_flags([h.text for h in hits]))


async def test_trace_records_what_was_collapsed():
    ledger = await history_ledger()
    corpus = await ledger.corpus()
    trace = SearchTrace()
    hits = await hybrid_graph().search(
        "contact support for exceptions",
        5,
        corpus=corpus,
        as_of=D(2025, 8, 1),
        trace=trace,
    )
    last = trace.last
    collapsed = {c.hit.id: c for c in last.collapsed}
    top = next(h for h in hits if h.duplicates)
    assert {collapsed[i].into for i in top.duplicates} == {top.id}
    assert {collapsed[i].reason for i in top.duplicates} == {"exact"}
    assert set(last.kept).isdisjoint(collapsed)
    assert [h.id for h in hits] == last.kept[: len(hits)]


async def test_dedupe_can_be_switched_off():
    ledger = await history_ledger()
    corpus = await ledger.corpus()
    off = linear(dedupe=None)
    hits = await off.search(
        "contact support for exceptions", 5, corpus=corpus, as_of=D(2025, 8, 1)
    )
    assert [h.text for h in hits].count("Contact support for exceptions.") == 3
    near_only = linear(dedupe=Dedupe(near=None))
    hits = await near_only.search("refund window delivery", 5, corpus=corpus)
    assert len([h for h in hits if "refund window" in h.text]) == 2
