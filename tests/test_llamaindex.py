from datetime import date

import pytest

pytest.importorskip("llama_index.core")

from llama_index.core.schema import MetadataMode  # noqa: E402

from recensio import Ledger, Lines, MemoryStore  # noqa: E402
from recensio.adapters.llamaindex import RecensioRetriever  # noqa: E402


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


async def test_nodes_carry_provenance_and_answer_for_the_date():
    ledger, _ = await corrected_terms()
    retriever = RecensioRetriever(ledger, k=1, as_of=date(2026, 6, 1))
    (hit,) = await retriever.aretrieve("refund window")
    assert hit.node.get_content() == "refund window: 14 days"
    md = hit.node.metadata
    assert md["version_number"] == 2 and md["valid_from"] == "2026-01-01"
    assert md["as_of"] == "2026-06-01" and hit.score > 0
    assert md["citation"].startswith("terms v2, in force from 2026-01-01")
    # the LLM sees the passage and its citation, not the bookkeeping
    llm_text = hit.node.get_content(metadata_mode=MetadataMode.LLM)
    assert "citation: terms v2" in llm_text and "segment_id" not in llm_text
    (old,) = await retriever.at(as_of="2025-06-01").aretrieve("refund window")
    assert old.node.get_content() == "refund window: 30 days"
    assert old.node.metadata["valid_to"] == "2026-01-01"
    assert retriever.as_of == date(2026, 6, 1)  # `at` returned a copy


async def test_wrapped_store_and_known_at():
    ledger, before = await corrected_terms()
    wrapped = ledger.wrap(FakeStore(await ledger.records()), with_ledger=False)
    retriever = RecensioRetriever(wrapped=wrapped, k=3, as_of=date(2026, 6, 1))
    assert [n.node.get_content() for n in await retriever.aretrieve("refund")] == [
        "refund window: 14 days"
    ]
    then = await retriever.at(known_at=before).aretrieve("refund")
    assert [n.node.get_content() for n in then] == ["refund window: 30 days"]
    assert then[0].node.metadata["known_at"] == before.isoformat()


async def test_sync_retrieve_inside_a_running_loop():
    ledger, _ = await corrected_terms()
    retriever = RecensioRetriever(ledger, k=1, as_of=date(2025, 6, 1))
    (hit,) = retriever.retrieve("refund window")
    assert hit.node.get_content() == "refund window: 30 days"


def test_needs_a_ledger_or_a_wrapped_retriever():
    with pytest.raises(ValueError):
        RecensioRetriever()
