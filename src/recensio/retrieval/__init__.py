"""Retrieval: channels, fusion, point-in-time filtering, presets."""

from recensio.retrieval.bm25 import BM25 as BM25Index
from recensio.retrieval.bm25 import Tokenizer
from recensio.retrieval.channels import (
    BM25,
    Channel,
    Context,
    Dense,
    Exact,
    External,
    Graph,
    Searchable,
    to_hit,
)
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.dedupe import Collapsed, Dedupe
from recensio.retrieval.embed import CachedEmbedder, Embedder, HashingEmbedder, cosine
from recensio.retrieval.hit import Citation, Hit
from recensio.retrieval.hybrid import HybridRetriever
from recensio.retrieval.index import BruteForceIndex, IndexHit, MirrorIndex, VectorIndex
from recensio.retrieval.pipeline import (
    DEFAULT_WEIGHTS,
    RRF,
    Pipeline,
    PointInTime,
    external,
    hybrid_graph,
    linear,
)
from recensio.retrieval.trace import SearchTrace, drop_reason

__all__ = [
    "BM25",
    "BM25Index",
    "BruteForceIndex",
    "CachedEmbedder",
    "Channel",
    "Citation",
    "Collapsed",
    "Context",
    "Corpus",
    "DEFAULT_WEIGHTS",
    "Dedupe",
    "Dense",
    "Embedder",
    "Exact",
    "External",
    "Graph",
    "HashingEmbedder",
    "Hit",
    "HybridRetriever",
    "IndexHit",
    "Pipeline",
    "PointInTime",
    "RRF",
    "SearchTrace",
    "Searchable",
    "Tokenizer",
    "MirrorIndex",
    "VectorIndex",
    "cosine",
    "drop_reason",
    "external",
    "hybrid_graph",
    "linear",
    "to_hit",
]
