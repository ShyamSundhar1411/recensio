"""Recensio: versioned, point-in-time knowledge for agents.

Revisions are stored as differences, every answer is pinned to the version in
force on its date, and it runs on top of any RAG.
"""

import logging as _logging

# A library adds no handlers of its own: records go nowhere until the
# application configures logging (or `recensio.logging.attach`es a sink).
_logging.getLogger("recensio").addHandler(_logging.NullHandler())

from recensio.archive import ArchiveError, ArchiveSink, read_archive
from recensio.changes import CallbackSink, ChangeSet, ChangeSink, IndexSink
from recensio.dag import (
    InvalidOps,
    LedgerError,
    Materialiser,
    MergeConflict,
    apply_ops,
    lowest_common_ancestor,
    three_way,
)
from recensio.diff import set_difference
from recensio.extract import (
    CompositeExtractor,
    EntityExtractor,
    Extraction,
    Link,
    Mention,
    Pattern,
    RegexExtractor,
    prefix_hierarchy,
)
from recensio.filters import (
    And,
    AsOf,
    Cmp,
    Filter,
    Or,
    matches,
    point_in_time,
    to_chroma,
    to_elasticsearch,
    to_qdrant,
    to_sql,
)
from recensio.graph import Edge, KnowledgeGraph
from recensio.keys import key_between, spread
from recensio.ledger import (
    DocumentExists,
    Edit,
    HeadConflict,
    Ledger,
    NotFound,
    WrappedRetriever,
)
from recensio.lifecycle import ExpiryFallback
from recensio.links import Backlink, StaleLink
from recensio.model import (
    Diff,
    Document,
    Link,
    LinkRelation,
    Op,
    Pin,
    Placed,
    Resolution,
    SegmentRecord,
    SegmentView,
    Slot,
    SlotChange,
    SlotType,
    Tombstone,
    Version,
)
from recensio.records import GLOBAL_TAG, OPEN_END, Record
from recensio.resolve import choose, visible
from recensio.retention import (
    CompactionPlan,
    LedgerStats,
    RetentionPolicy,
    StorageAlert,
    StorageThresholds,
)
from recensio.retrieval import (
    BM25,
    RRF,
    BruteForceIndex,
    CachedEmbedder,
    Channel,
    Citation,
    Context,
    Corpus,
    Dedupe,
    Dense,
    Embedder,
    Exact,
    External,
    Graph,
    HashingEmbedder,
    Hit,
    HybridRetriever,
    Pipeline,
    PointInTime,
    Tokenizer,
    VectorIndex,
    hybrid_graph,
    linear,
)
from recensio.segment import (
    ExternalChunks,
    Lines,
    Normaliser,
    Paragraphs,
    Piece,
    Segment,
    Segmenter,
)
from recensio.slots import (
    RegexSlotExtractor,
    SlotExtractor,
    SlotLexicon,
    SlotPattern,
    SlotSchema,
    SlotSpec,
)
from recensio.store import LedgerStore, MemoryStore

__version__ = "0.5.0"

__all__ = [name for name in dir() if not name.startswith("_")]
