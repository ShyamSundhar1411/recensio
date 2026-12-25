"""A LlamaIndex retriever over the ledger (extra `[llamaindex]`)."""

from datetime import datetime
from typing import Any

from llama_index.core.base.base_retriever import BaseRetriever
from llama_index.core.schema import NodeWithScore, QueryBundle, TextNode

from recensio.adapters._base import coerce_as_of, coerce_known_at, provenance, run_sync
from recensio.filters import AsOf
from recensio.retrieval.hit import Hit

_KEEP: Any = object()


def to_node(
    hit: Hit, as_of: AsOf = None, known_at: datetime | None = None
) -> NodeWithScore:
    """A NodeWithScore with the hit's provenance in the node's metadata. The
    LLM sees only the citation; nothing in the metadata is embedded."""
    metadata = provenance(hit, as_of, known_at)
    node = TextNode(
        id_=hit.id,
        text=hit.text,
        metadata=metadata,
        start_char_idx=hit.start,
        end_char_idx=hit.end,
        excluded_embed_metadata_keys=list(metadata),
        excluded_llm_metadata_keys=[k for k in metadata if k != "citation"],
    )
    return NodeWithScore(node=node, score=hit.score)


class RecensioRetriever(BaseRetriever):
    """`ledger.search` (or a wrapped retriever) as a LlamaIndex retriever.

    Give `ledger` (searches the ledger's own pipeline) or `wrapped` (a
    `ledger.wrap(your_retriever)`). LlamaIndex's `retrieve` takes only the
    query, so set the point in time on the retriever, or per call with
    `retriever.at(as_of=...)`, which returns a copy:

        nodes = await retriever.at(as_of=date(2025, 6, 1)).aretrieve("refund")
    """

    def __init__(
        self,
        ledger: Any = None,
        *,
        wrapped: Any = None,
        k: int = 6,
        as_of: AsOf | str = None,
        known_at: datetime | str | None = None,
        scope: str | None = None,
        pipeline: Any = None,
        **kwargs: Any,
    ) -> None:
        if ledger is None and wrapped is None:
            raise ValueError("RecensioRetriever needs `ledger` or `wrapped`")
        super().__init__(**kwargs)
        self.ledger = ledger
        self.wrapped = wrapped
        self.k = k
        self.as_of = coerce_as_of(as_of)
        self.known_at = coerce_known_at(known_at)
        self.scope = scope
        self.pipeline = pipeline
        self._kwargs = kwargs

    def at(
        self,
        *,
        as_of: Any = _KEEP,
        known_at: Any = _KEEP,
        scope: Any = _KEEP,
        k: Any = _KEEP,
    ) -> "RecensioRetriever":
        """A copy of this retriever answering for another point in time."""
        return RecensioRetriever(
            self.ledger,
            wrapped=self.wrapped,
            k=self.k if k is _KEEP else k,
            as_of=self.as_of if as_of is _KEEP else as_of,
            known_at=self.known_at if known_at is _KEEP else known_at,
            scope=self.scope if scope is _KEEP else scope,
            pipeline=self.pipeline,
            **self._kwargs,
        )

    async def _aretrieve(self, query_bundle: QueryBundle) -> list[NodeWithScore]:
        when = {"as_of": self.as_of, "scope": self.scope, "known_at": self.known_at}
        query = query_bundle.query_str
        if self.wrapped is not None:
            hits = await self.wrapped.search(query, self.k, **when)
        else:
            hits = await self.ledger.search(
                query, self.k, pipeline=self.pipeline, **when
            )
        return [to_node(h, self.as_of, self.known_at) for h in hits]

    def _retrieve(self, query_bundle: QueryBundle) -> list[NodeWithScore]:
        return run_sync(self._aretrieve(query_bundle))
