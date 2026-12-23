"""Query understanding: entities, time, intent, expansions and sub-queries.

from recensio.query import QueryParser, Lexicon, PrefixHierarchy

parser = QueryParser(extractor=ledger.extractor, lexicon=lexicon,
                     hierarchy=[PrefixHierarchy("code", (4, 2))])
parsed = parser.parse("refund window before the refund policy changed")
parsed = await resolve_relative(parsed, ledger)       # needs history
hits = await ExpandingRetriever(retriever, parser).search(parsed.raw, k=5)
"""

from recensio.query.expand import ExpandingRetriever
from recensio.query.lexicon import (
    Expansion,
    HierarchyExpander,
    Lexicon,
    PrefixHierarchy,
)
from recensio.query.parser import (
    INTENTS,
    ParsedQuery,
    QueryParser,
    SubQuery,
    normalise_text,
    resolve_change,
    resolve_relative,
    variants,
)
from recensio.query.timeparse import TimeExpr, TimeParser

__all__ = [name for name in dir() if not name.startswith("_")]
