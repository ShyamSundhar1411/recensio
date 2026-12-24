"""A LangChain retriever over the ledger (extra `[langchain]`)."""

import asyncio
from datetime import date, datetime
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document as LCDocument
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

from recensio.retrieval.hit import Hit


def to_document(hit: Hit) -> LCDocument:
    return LCDocument(
        id=hit.id,
        page_content=hit.text,
        metadata={
            **hit.metadata,
            "score": hit.score,
            "why": hit.why,
            "paths": [list(p) for p in hit.paths],
            "document_key": hit.document_key,
            "document_id": hit.document_id,
            "version_number": hit.version_number,
            "version_id": hit.version_id,
            "segment_id": hit.segment_id,
            "valid_from": hit.valid_from.isoformat() if hit.valid_from else None,
            "valid_to": hit.valid_to.isoformat() if hit.valid_to else None,
            "start": hit.start,
            "end": hit.end,
            "window_of": hit.window_of,
            "scope": hit.scope,
        },
    )


class RecensioRetriever(BaseRetriever):
    """`ledger.search` (or a wrapped retriever) as a LangChain retriever.

    Set `as_of` (a date or a basis -> date mapping) and `scope` per call
    with `retriever.with_config(...)` or by constructing one per case.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    ledger: Any
    k: int = 6
    as_of: date | dict[str, date] | None = None
    scope: str | None = None
    known_at: datetime | None = None
    pipeline: Any = None
    wrapped: Any = None

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
    ) -> list[LCDocument]:
        if self.wrapped is not None:
            hits = await self.wrapped.search(
                query,
                self.k,
                as_of=self.as_of,
                scope=self.scope,
                known_at=self.known_at,
            )
        else:
            hits = await self.ledger.search(
                query,
                self.k,
                as_of=self.as_of,
                scope=self.scope,
                known_at=self.known_at,
                pipeline=self.pipeline,
            )
        return [to_document(h) for h in hits]

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[LCDocument]:
        return asyncio.run(
            self._aget_relevant_documents(query, run_manager=run_manager)  # type: ignore[arg-type]
        )
