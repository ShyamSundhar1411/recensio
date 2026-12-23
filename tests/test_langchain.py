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
