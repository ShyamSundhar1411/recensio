from datetime import date

import pytest

pytest.importorskip("langchain_core")

from recensio import Ledger, Lines, MemoryStore  # noqa: E402
from recensio.adapters.langchain import RecensioRetriever  # noqa: E402


async def test_langchain_retriever_returns_versioned_documents():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await ledger.create_document(
        "terms", "Terms", "refund window: 30 days", effective_from=date(2025, 1, 1)
    )
    await ledger.ingest(
        doc.id, "refund window: 14 days", effective_from=date(2026, 1, 1)
    )
    old = RecensioRetriever(ledger=ledger, k=2, as_of=date(2025, 6, 1))
    docs = await old.ainvoke("refund window")
    assert docs[0].page_content == "refund window: 30 days"
    assert (
        docs[0].metadata["version_number"] == 1 and "lexical" in docs[0].metadata["why"]
    )
    new = RecensioRetriever(ledger=ledger, k=2, as_of=date(2026, 6, 1))
    assert (await new.ainvoke("refund window"))[
        0
    ].page_content == "refund window: 14 days"


class FakeStore:
    """A host vector store that knows nothing about versions."""

    def __init__(self, records):
        self.records = records

    async def search(self, query, k):
        return [
            {"id": r.id, "text": r.text, "score": 0.9 - i * 0.01, "metadata": r.flat()}
            for i, r in enumerate(self.records)
        ][:k]


async def corrected_terms():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await ledger.create_document(
        "terms", "Terms", "refund window: 30 days", effective_from=date(2025, 1, 1)
    )
    before = ledger.now()
    await ledger.ingest(
        doc.id, "refund window: 14 days", effective_from=date(2026, 1, 1)
    )
    return ledger, before


async def test_per_call_as_of_and_known_at_over_a_wrapped_store():
    ledger, before = await corrected_terms()
    wrapped = ledger.wrap(FakeStore(await ledger.records()), with_ledger=False)
    retriever = RecensioRetriever(wrapped=wrapped, k=3, as_of=date(2026, 6, 1))
    (now,) = await retriever.ainvoke("refund window")
    assert now.page_content == "refund window: 14 days"
    md = now.metadata
    assert md["version_number"] == 2 and md["valid_from"] == "2026-01-01"
    assert md["valid_to"] is None and md["as_of"] == "2026-06-01"
    assert md["citation"].startswith("terms v2, in force from 2026-01-01")
    (then,) = await retriever.ainvoke("refund window", as_of="2025-06-01")
    assert then.page_content == "refund window: 30 days"
    assert then.metadata["valid_to"] == "2026-01-01"
    (known,) = await retriever.ainvoke("refund window", known_at=before)
    assert known.page_content == "refund window: 30 days"
    assert known.metadata["known_at"] == before.isoformat()
    with pytest.raises(TypeError, match="as_off"):
        await retriever.ainvoke("refund window", as_off=date(2025, 6, 1))


async def test_as_of_as_a_configurable_field():
    from langchain_core.runnables import ConfigurableField

    ledger, _ = await corrected_terms()
    retriever = RecensioRetriever(ledger=ledger, k=1).configurable_fields(
        as_of=ConfigurableField(id="as_of")
    )
    docs = await retriever.ainvoke(
        "refund window", config={"configurable": {"as_of": "2025-06-01"}}
    )
    assert docs[0].page_content == "refund window: 30 days"


async def test_sync_invoke_inside_a_running_loop():
    ledger, _ = await corrected_terms()
    retriever = RecensioRetriever(ledger=ledger, k=1, as_of=date(2025, 6, 1))
    assert retriever.invoke("refund window")[0].page_content == "refund window: 30 days"


def test_needs_a_ledger_or_a_wrapped_retriever():
    with pytest.raises(ValueError):
        RecensioRetriever()
