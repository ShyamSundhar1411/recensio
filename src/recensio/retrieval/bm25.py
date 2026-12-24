"""BM25 over records, with a tokenizer that keeps codes intact.

"8518.30", "R7", "ISO-9001", "CIF" and `snake_case_keys` stay single tokens
(snake_case keys also yield their parts), thousands separators are dropped
("10,000" == "10000"), and everything is lower-cased.

`search(..., valid=mask)` scores only the records the mask keeps, with the
collection statistics (document count, frequencies, mean length) of those
records alone: a point-in-time search scores exactly as an index holding
only the snapshot in force would, instead of letting other versions' copies
of a term lower its weight.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Sequence

_TOKEN = re.compile(
    r"[a-z]+\d+[a-z\d]*"  # alphanumeric codes: r7, iso9001, v2
    r"|\d+(?:[.,:/-]\d+)*[a-z]*"  # numbers, dotted codes, dates: 8518.30, 10,000
    r"|[a-z]+(?:[_-][a-z0-9]+)*"  # words and snake_case / kebab-case keys
)

STOP = frozenset(
    {
        *("a", "an", "and", "or", "of", "the", "for", "with", "in", "on", "to"),
        *("by", "as", "at", "from", "is", "are", "be", "was", "were", "it", "its"),
        *("this", "that", "these", "those", "not", "no", "than", "then", "if"),
        *("any", "all"),
    }
)


@dataclass(frozen=True)
class Tokenizer:
    stop: frozenset[str] = STOP
    split_compounds: bool = True

    def __call__(self, text: str) -> list[str]:
        out: list[str] = []
        for raw in _TOKEN.findall(text.lower()):
            token = raw.replace(",", "") if raw[0].isdigit() else raw
            if token in self.stop:
                continue
            out.append(token)
            if self.split_compounds and ("_" in token or "-" in token):
                out.extend(
                    p for p in re.split(r"[_-]", token) if p and p not in self.stop
                )
        return out


@dataclass
class BM25:
    k1: float = 1.5
    b: float = 0.75
    tokenizer: Tokenizer = field(default_factory=Tokenizer)
    ids: list[str] = field(default_factory=list)
    _tf: list[Counter] = field(default_factory=list)
    _len: list[int] = field(default_factory=list)
    _df: Counter = field(default_factory=Counter)
    _postings: dict[str, list[int]] = field(default_factory=dict)

    @classmethod
    def build(
        cls, docs: Iterable[tuple[str, str]], tokenizer: Tokenizer | None = None
    ) -> "BM25":
        index = cls(tokenizer=tokenizer or Tokenizer())
        for doc_id, text in docs:
            tf = Counter(index.tokenizer(text))
            n = len(index.ids)
            index.ids.append(doc_id)
            index._tf.append(tf)
            index._len.append(sum(tf.values()))
            for term in tf:
                index._df[term] += 1
                index._postings.setdefault(term, []).append(n)
        return index

    def search(
        self, query: str, limit: int, valid: Sequence[bool] | None = None
    ) -> list[tuple[str, float]]:
        return self.search_tokens(self.tokenizer(query), limit, valid)

    def search_tokens(
        self, tokens: Sequence[str], limit: int, valid: Sequence[bool] | None = None
    ) -> list[tuple[str, float]]:
        """Top `limit` (id, score); with `valid` (one flag per id, in `ids`
        order), only kept records, scored with their own statistics."""
        if valid is None:
            n = len(self.ids)
            total = sum(self._len)
        else:
            n = sum(1 for keep in valid if keep)
            total = sum(length for length, keep in zip(self._len, valid) if keep)
        if not n:
            return []
        avg = total / n or 1.0
        scores: dict[int, float] = {}
        for term in set(tokens):
            postings = self._postings.get(term)
            if not postings:
                continue
            if valid is not None:
                postings = [i for i in postings if valid[i]]
                if not postings:
                    continue
            df = len(postings)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i in postings:
                tf = self._tf[i][term]
                norm = (
                    tf
                    * (self.k1 + 1)
                    / (tf + self.k1 * (1 - self.b + self.b * self._len[i] / avg))
                )
                scores[i] = scores.get(i, 0.0) + idf * norm
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], self.ids[kv[0]]))
        return [(self.ids[i], s) for i, s in ranked[:limit]]
