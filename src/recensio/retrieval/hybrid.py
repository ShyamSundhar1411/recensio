"""HybridRetriever: a ready-made retriever over any records with validity.

Exact + BM25 + dense (and optionally graph) channels, fused by RRF, filtered
to a point in time. Built on the same seams as `Pipeline`; use it when you
have records (from the ledger or your own corpus) and want one call.
"""

from datetime import datetime
from typing import Any, Iterable, Mapping

from recensio.extract import EntityExtractor
from recensio.filters import AsOf
from recensio.records import Record
from recensio.retrieval.corpus import DEFAULT_WINDOWS, Corpus
from recensio.retrieval.dedupe import Dedupe
from recensio.retrieval.embed import Embedder
from recensio.retrieval.hit import Hit
from recensio.retrieval.pipeline import RRF, Pipeline, hybrid_graph, linear
from recensio.segment import Windows


class HybridRetriever:
    def __init__(
        self,
        embedder: Embedder | None = None,
        extractor: EntityExtractor | None = None,
        *,
        graph: bool = False,
        weights: Mapping[str, float] | None = None,
        rrf_k: int = 60,
        oversample: int = 4,
        basis_field: str = "basis",
        dedupe: Dedupe | None = Dedupe(),
        windows: Windows | None = DEFAULT_WINDOWS,
        optimizer: Any = None,
    ) -> None:
        self.windows = windows
        self.optimizer = optimizer
        fuse = RRF(k=rrf_k, weights=dict(weights) if weights else RRF().weights)
        preset = hybrid_graph if graph else linear
        self.pipeline: Pipeline = preset(
            embedder, fuse=fuse, oversample=oversample, dedupe=dedupe
        )
        self.extractor = extractor
        self.basis_field = basis_field
        self.corpus: Corpus | None = None

    def index(
        self,
        records: Iterable[Record] | Corpus,
        overlaid: Mapping[str, Iterable[str]] | None = None,
    ) -> Corpus:
        if isinstance(records, Corpus):
            self.corpus = records
        else:
            self.corpus = Corpus(
                records,
                extractor=self.extractor,
                overlaid=overlaid,
                basis_field=self.basis_field,
                windows=self.windows,
            )
        return self.corpus

    async def search(
        self,
        query: str,
        k: int = 8,
        *,
        as_of: AsOf = None,
        scope: str | None = None,
        known_at: datetime | None = None,
        corpus: Corpus | None = None,
    ) -> list[Hit]:
        corpus = corpus or self.corpus
        if corpus is None:
            raise ValueError("index() some records first, or pass a corpus")
        return await self.pipeline.search(
            query,
            k,
            corpus=corpus,
            as_of=as_of,
            scope=scope,
            known_at=known_at,
            optimizer=self.optimizer,
        )
