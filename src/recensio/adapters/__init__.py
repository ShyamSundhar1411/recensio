"""Optional adapters, each behind its own extra.

Stores (sink, VectorIndex port, `search(query, k, where)` retriever, filter
translator): `chroma`, `qdrant` [qdrant], `lancedb` [lancedb], `pgvector`
[pgvector]. Frameworks: `langchain` [langchain], `llamaindex` [llamaindex].

Every store adapter is a `recensio.adapters.base.VectorStoreAdapter`
subclass (lifecycle, batching, tracing and logging in one place), mirrored
by a `MirrorSink` and searched through a `StoreRetriever`; subclass it to
add a backend.
"""
