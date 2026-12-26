"""A LangChain retriever over the ledger (extra `[langchain]`)."""

from datetime import date, datetime
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document as LCDocument
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict, model_validator

from recensio.adapters._base import coerce_as_of, coerce_known_at, provenance, run_sync
from recensio.filters import AsOf
from recensio.retrieval.hit import Hit

# per-call options: retriever.invoke(query, as_of=..., known_at=..., scope=..., k=...)
CALL_OPTIONS = ("as_of", "known_at", "scope", "k")


def to_document(
    hit: Hit, as_of: AsOf = None, known_at: datetime | None = None
) -> LCDocument:
    """A Document with the hit's provenance in its metadata: version, validity
    dates, citation, and the `as_of` / `known_at` the search answered for."""
    return LCDocument(
        id=hit.id, page_content=hit.text, metadata=provenance(hit, as_of, known_at)
    )


class RecensioRetriever(BaseRetriever):
    """`ledger.search` (or a wrapped retriever) as a LangChain retriever.

    Give `ledger` (searches the ledger's own pipeline) or `wrapped` (a
    `ledger.wrap(your_retriever)`). `as_of`, `known_at`, `scope` and `k` are
    fields, and each can be overridden per call:

        await retriever.ainvoke("refund window", as_of=date(2025, 6, 1))

    or made configurable with `retriever.configurable_fields(as_of=
    ConfigurableField(id="as_of"))` and set through `config={"configurable":
    {"as_of": "2025-06-01"}}`.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    ledger: Any = None
    k: int = 6
    as_of: date | dict[str, date] | None = None
    scope: str | None = None
    known_at: datetime | None = None
    pipeline: Any = None
    wrapped: Any = None

    @model_validator(mode="after")
    def _needs_a_source(self) -> "RecensioRetriever":
        if self.ledger is None and self.wrapped is None:
            raise ValueError("RecensioRetriever needs `ledger` or `wrapped`")
        return self

    def _options(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        kwargs.pop("verbose", None)  # LangChain passes it through
        unknown = set(kwargs) - set(CALL_OPTIONS)
        if unknown:
            raise TypeError(f"unexpected retriever options: {sorted(unknown)}")
        return {
            "as_of": coerce_as_of(kwargs.get("as_of", self.as_of)),
            "known_at": coerce_known_at(kwargs.get("known_at", self.known_at)),
            "scope": kwargs.get("scope", self.scope),
            "k": int(kwargs.get("k", self.k)),
        }

    async def _aget_relevant_documents(
        self,
        query: str,
        *,
        run_manager: AsyncCallbackManagerForRetrieverRun,
        **kwargs: Any,
    ) -> list[LCDocument]:
        o = self._options(kwargs)
        when = {"as_of": o["as_of"], "scope": o["scope"], "known_at": o["known_at"]}
        if self.wrapped is not None:
            hits = await self.wrapped.search(query, o["k"], **when)
        else:
            hits = await self.ledger.search(
                query, o["k"], pipeline=self.pipeline, **when
            )
        return [to_document(h, o["as_of"], o["known_at"]) for h in hits]

    def _get_relevant_documents(
        self,
        query: str,
        *,
        run_manager: CallbackManagerForRetrieverRun,
        **kwargs: Any,
    ) -> list[LCDocument]:
        return run_sync(
            self._aget_relevant_documents(
                query, run_manager=run_manager, **kwargs  # type: ignore[arg-type]
            )
        )
