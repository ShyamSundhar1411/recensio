"""Recensio on top of an existing Chroma-based RAG: a proof of concept.

    uv run --with chromadb python examples/overlay_chroma.py

1. A policy is ingested, then a revised copy is ingested twice: only the
   difference is stored, and the identical re-upload is a no-op.
2. Point-in-time: the same question, asked for a case dated before and after
   the revision, gets the text that was in force on each date.
3. Overlay on your RAG: a ChromaSink mirrors every version into the host's
   *existing* collection (rc_* metadata on each chunk). The host keeps its own
   retriever and its ranking; `ledger.wrap(host)` passes the case date's
   filter to Chroma as `where` (the host declares `recensio_translate =
   "chroma"`), so only chunks in force come back, each checked again.
   `with_ledger=True` would also fuse the ledger's exact and BM25 channels.
4. Graph: a query naming a clause reaches the setting it references, with
   no word in common, through a versioned reference edge.

Without chromadb installed, step 3 is skipped and the rest still runs.
"""

import asyncio
from datetime import date

from recensio import (
    HashingEmbedder,
    Ledger,
    Lines,
    MemoryStore,
    Pattern,
    RegexExtractor,
    to_chroma,
)
from recensio.retrieval import to_hit

POLICY_2025 = """\
# Returns policy
C1: Customers may return goods within refund_window_days of delivery.
C2: Refunds are paid to the original payment method.
refund_window_days: 30
restocking_fee_pct: 0
"""

POLICY_2026 = """\
# Returns policy
C1: Customers may return goods within refund_window_days of delivery.
C2: Refunds are paid to the original payment method.
refund_window_days: 14
restocking_fee_pct: 0
"""

EXTRACTOR = RegexExtractor(
    [
        Pattern("clause", r"\b(C\d+)\b"),
        # "key: value" lines define a setting; snake_case words mention one
        Pattern("setting", r"^([a-z]+(?:_[a-z]+)+):", relation="defines"),
        Pattern("setting", r"\b([a-z]+(?:_[a-z]+)+)\b"),
        # a clause line defines its clause
        Pattern("clause", r"^(C\d+):", relation="defines"),
    ]
)


class HostRAG:
    """Stands in for the host's retriever: plain vector search, no versions.
    Its search takes a Chroma `where`, and it says so, so `wrap` can push the
    point-in-time filter into the collection."""

    recensio_translate = "chroma"

    def __init__(self, collection, embedder):
        self.collection, self.embedder = collection, embedder

    async def search(self, query: str, k: int, where=None):
        vector = (await self.embedder.embed([query]))[0]
        n = min(k, self.collection.count())
        res = self.collection.query(query_embeddings=[vector], n_results=n, where=where)
        return [
            {"id": i, "text": t, "score": 1 - d, "metadata": m}
            for i, t, m, d in zip(
                res["ids"][0],
                res["documents"][0],
                res["metadatas"][0],
                res["distances"][0],
            )
        ]


def show(title, hits):
    print(f"\n{title}")
    for h in hits:
        where = (
            f"v{h.version_number} from {h.valid_from}"
            if h.version_number
            else "unversioned"
        )
        print(f"  {h.text!r:60} why={h.why} [{where}]")
        for path in h.paths:
            print(f"      path: {' -'.join(path[:2])}-> {path[2]}")


async def main() -> None:
    embedder = HashingEmbedder()
    sinks = []
    collection = None
    try:
        import chromadb

        from recensio.adapters.chroma import ChromaSink

        client = chromadb.EphemeralClient()
        collection = client.get_or_create_collection(
            "host_kb", embedding_function=None, metadata={"hnsw:space": "cosine"}
        )
        sinks.append(ChromaSink(collection, embedder))
    except ImportError:
        print("chromadb is not installed: skipping the Chroma overlay (step 3).")

    ledger = Ledger(MemoryStore(), segmenter=Lines(), extractor=EXTRACTOR, sinks=sinks)

    # 1. ingest, revise, re-upload
    doc, v1 = await ledger.create_document(
        "returns-policy", "Returns policy", POLICY_2025, effective_from=date(2025, 1, 1)
    )
    v2 = await ledger.ingest(doc.id, POLICY_2026, effective_from=date(2026, 3, 1))
    again = await ledger.ingest(doc.id, POLICY_2026)
    print(
        f"v1: {v1.added} lines; v2 stored +{v2.added} -{v2.removed}; re-upload: {again}"
    )

    # 2. point in time
    for case_date in (date(2026, 2, 28), date(2026, 3, 2)):
        res = await ledger.resolve(doc.id, as_of=case_date)
        window = next(
            s.text for s in res.segments if s.text.startswith("refund_window")
        )
        print(f"case dated {case_date}: v{res.version.number} -> {window}")

    # 3. overlay on the host's RAG
    if collection is not None:
        host = HostRAG(collection, embedder)
        wrapped = ledger.wrap(host)
        print(f"\nwrap filter: {wrapped.describe()['filter']}")
        print(f"\nhost collection holds {collection.count()} chunks (both versions)")
        show(
            "host retriever alone, 'refund window days':",
            [
                to_hit(x, i)
                for i, x in enumerate(await host.search("refund window days", 4))
            ],
        )
        show(
            "wrapped, case dated 2026-02-28:",
            await wrapped.search("refund window days", k=2, as_of=date(2026, 2, 28)),
        )
        show(
            "wrapped, case dated 2026-03-02:",
            await wrapped.search("refund window days", k=2, as_of=date(2026, 3, 2)),
        )
        where = await ledger.filter_for(date(2026, 3, 2))
        print("\nor push the filter into Chroma yourself: where =", to_chroma(where))

    # 4. graph: "C1" shares no words with "refund_window_days: 14"
    show(
        "graph, 'C1' as of 2026-03-02:",
        await ledger.search("C1", k=4, as_of=date(2026, 3, 2)),
    )


if __name__ == "__main__":
    asyncio.run(main())
