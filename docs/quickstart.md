# Quickstart in 5 minutes

> Install Recensio, store two versions of a document, ask the same question as of two dates and as known at an earlier moment, then put it on top of an existing Chroma retriever.
>
> [← Home](index.md)

Every snippet on this page runs as written, in order, in one session. The
snippets use `await` at the top level, so paste them into `python -m asyncio`
or a Jupyter notebook, or put them inside an `async def main()` and call
`asyncio.run(main())`. The test suite runs this page
(`tests/test_docs_snippets.py`) and checks each output shown.

## 1. Install

```bash
pip install recensio
# only for step 6, the Chroma overlay
pip install chromadb
```

The core depends only on `pydantic`. Python 3.11 or newer.

## 2. Create a ledger

The ledger stores every version of every document. `MemoryStore` keeps it in
memory, for notebooks and tests.

```python
from datetime import date

from recensio import Ledger, MemoryStore

ledger = Ledger(MemoryStore())
```

For a ledger that persists, install `recensio[sqlalchemy]` and use
`SqlAlchemyStore("sqlite+aiosqlite:///kb.sqlite")` (or a Postgres URL), then
`await store.create_all()` once. See [Storage adapters](integration.md#storage-adapters).

## 3. Ingest two versions of a document

A document has a stable key. Each version records the date it comes into
force (`effective_from`, valid time) and, automatically, the moment it was
recorded (transaction time).

```python
doc, v1 = await ledger.create_document(
    "refund-policy",
    "Refund policy",
    "Refunds are accepted within 30 days of delivery.\n\n"
    "Receipts are required for every refund.",
    effective_from=date(2025, 1, 1),
)
# the revised text, in force from 1 March 2026
v2 = await ledger.ingest(
    doc.id,
    "Refunds are accepted within 14 days of delivery.\n\n"
    "Receipts are required for every refund.",
    effective_from=date(2026, 3, 1),
)
print(f"v{v1.number} stored {v1.added} segments; v{v2.number} added {v2.added}, removed {v2.removed}")
```

```text
v1 stored 2 segments; v2 added 1, removed 1
```

The second version stores only the changed paragraph. Ingesting the same text
again stores nothing and returns `None`.

## 4. Search as of two dates

`as_of` is the date of the case or event you are answering for, not today's
date. Each hit carries the version it came from and the dates it was in force.

```python
for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
    hits = await ledger.search("how many days do I have to return an item", k=1, as_of=as_of)
    h = hits[0]
    print(f"{as_of}  v{h.version_number}  {h.text}")
```

```text
2026-02-28  v1  Refunds are accepted within 30 days of delivery.
2026-03-02  v2  Refunds are accepted within 14 days of delivery.
```

## 5. Ask what was known at an earlier moment

Corrections arrive late. Suppose that after v2 was published you learn that
the March notice actually said 21 days, and you record a correction that is
also in force from 1 March. Searches now return the correction. With
`known_at`, a search answers as the ledger stood at that moment, before the
correction was recorded: useful for audits ("what did the agent have to go on
when it answered?").

```python
known_then = v2.published_at  # any datetime works; here, the moment v2 was recorded

v3 = await ledger.ingest(
    doc.id,
    "Refunds are accepted within 21 days of delivery.\n\n"
    "Receipts are required for every refund.",
    effective_from=date(2026, 3, 1),
    note="correction: the March notice said 21 days",
)

question = "how many days do I have to return an item"
now = await ledger.search(question, k=1, as_of=date(2026, 3, 2))
then = await ledger.search(question, k=1, as_of=date(2026, 3, 2), known_at=known_then)
print(f"known now   v{now[0].version_number}  {now[0].text}")
print(f"known then  v{then[0].version_number}  {then[0].text}")
```

```text
known now   v3  Refunds are accepted within 21 days of delivery.
known then  v2  Refunds are accepted within 14 days of delivery.
```

`resolve` returns the whole document the same way:
`await ledger.resolve(doc.id, as_of=date(2026, 3, 2), known_at=known_then)`.

## 6. Put it on top of an existing Chroma retriever

Keep your vector store and your retriever. A `ChromaSink` mirrors every
version into your collection with validity metadata (`rc_valid_from`,
`rc_valid_to`, `rc_version`, ...), and `ledger.wrap` makes your retriever
answer as of a date. Here `HashingEmbedder` stands in for your embedding
model, so nothing is downloaded.

```python
import chromadb

from recensio import HashingEmbedder
from recensio.adapters.chroma import ChromaSink

embedder = HashingEmbedder()
collection = chromadb.EphemeralClient().get_or_create_collection(
    "policies", embedding_function=None, metadata={"hnsw:space": "cosine"}
)


class ChromaRetriever:
    """Your retriever, unchanged: plain vector search over the collection."""

    async def search(self, query, k, where=None):
        [vector] = await embedder.embed([query])
        res = collection.query(
            query_embeddings=[vector], n_results=min(k, collection.count()), where=where
        )
        return [
            {"id": i, "text": t, "score": 1 - d, "metadata": m}
            for i, t, m, d in zip(
                res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0]
            )
        ]


sink = ChromaSink(collection, embedder)
ledger.add_sink(sink)  # every future version is mirrored as it is written
await ledger.replay(sink)  # backfill the versions written before the sink existed

# filter mode: your ranking, with only the versions in force on the date
pit = ledger.wrap(ChromaRetriever(), with_ledger=False)
for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
    hits = await pit.search("how many days do I have to return an item", k=1, as_of=as_of)
    print(f"{as_of}  v{hits[0].version_number}  {hits[0].text}")
```

```text
2026-02-28  v1  Refunds are accepted within 30 days of delivery.
2026-03-02  v3  Refunds are accepted within 21 days of delivery.
```

The collection holds every version; the wrapped retriever asks it for extra
candidates and drops those not in force on the date. If your retriever accepts
a metadata filter, as this one does, let the store rank only records in force:

```python
from recensio.filters import to_chroma

pit = ledger.wrap(ChromaRetriever(), with_ledger=False, pushdown=True, translate=to_chroma)
hits = await pit.search("how many days do I have to return an item", k=1, as_of=date(2025, 6, 1))
print(f"v{hits[0].version_number}  {hits[0].text}")
```

```text
v1  Refunds are accepted within 30 days of delivery.
```

`pit.search` takes `known_at` too. Leave out `with_ledger=False` and
Recensio also fuses its own exact and BM25 channels into the ranking; that
helped on one benchmark dataset and hurt on two, so measure it on your own
questions first ([When do you need Recensio?](when-to-use.md)).

## Next

- [When do you need Recensio?](when-to-use.md): when a date filter in your
  store is enough, and when it is not.
- [Integrating with your RAG](integration.md): push-down filters for Chroma,
  SQL, Elasticsearch and Qdrant, post-filtering, sinks and stores.
- [Use Recensio from an AI assistant (MCP)](mcp.md): give Claude, Cursor or VS
  Code tools that answer as of a date.
- [Concepts](concepts.md): versions, the DAG, resolution and the metadata
  schema.
