"""Collapse repeated passages in a ranked list, keeping the copy in force.

The same text often comes back more than once: a boilerplate line repeated
inside a document or across documents, a segment that was removed and
restored (two validity intervals), or a paragraph that changed by a word
between versions when no date is asked. Each copy takes a slot in the top k
and tells the agent nothing new.

`Dedupe` groups hits whose text is the same after normalising case and
whitespace ("exact"), or whose token sets have a Jaccard similarity of at
least `near` ("near"). Each group becomes one hit at the position of its
best-ranked member:

- with a date asked (`as_of`), every candidate is already in force, so the
  best-ranked copy stands for the group;
- with no date, the copy still open (no `valid_to`) wins, then the one that
  started latest, then rank: the current wording, not a superseded one.

The winner keeps every channel that found any copy (`why`,
`channel_scores`, `paths`) and lists the ids it absorbed in `duplicates`,
so the other copies stay citable. The same rule backs the evaluation
harness's `duplicate_rate`.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Sequence

from recensio.retrieval.hit import Hit

_WORDS = re.compile(r"\w+")


def normalise(text: str) -> str:
    return " ".join(text.casefold().split())


def token_set(normalised: str) -> frozenset[str]:
    return frozenset(_WORDS.findall(normalised))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class Collapsed:
    """A hit folded into another one."""

    hit: Hit
    into: str
    reason: str  # "exact" | "near"


@dataclass
class _Group:
    norm: str
    tokens: frozenset[str]
    members: list[tuple[int, Hit, str]]  # (rank, hit, reason)


@dataclass(frozen=True)
class Dedupe:
    """`near=None` collapses exact repeats only."""

    near: float | None = 0.9

    def __call__(
        self, hits: Sequence[Hit], as_of_given: bool = True
    ) -> tuple[list[Hit], list[Collapsed]]:
        groups: list[_Group] = []
        by_norm: dict[str, _Group] = {}
        for rank, hit in enumerate(hits):
            norm = normalise(hit.text)
            group = by_norm.get(norm)
            if group is not None:
                group.members.append((rank, hit, "exact"))
                continue
            tokens = token_set(norm)
            group = self._near(groups, tokens)
            if group is not None:
                group.members.append((rank, hit, "near"))
                by_norm.setdefault(norm, group)
                continue
            group = _Group(norm, tokens, [(rank, hit, "")])
            groups.append(group)
            by_norm[norm] = group
        out: list[Hit] = []
        collapsed: list[Collapsed] = []
        for group in groups:
            if len(group.members) == 1:
                out.append(group.members[0][1])
                continue
            winner = max(group.members, key=lambda m: _preference(m, as_of_given))
            merged = _merge(winner[1], [m[1] for m in group.members])
            out.append(merged)
            for _, hit, reason in group.members:
                if hit is not winner[1]:
                    collapsed.append(Collapsed(hit, merged.id, reason or "near"))
        return out, collapsed

    def _near(self, groups: list[_Group], tokens: frozenset[str]) -> _Group | None:
        if self.near is None or not tokens:
            return None
        n = len(tokens)
        for group in groups:
            m = len(group.tokens)
            # |A & B| / |A | B| <= min / max, so skip sets too different in size.
            if not m or min(n, m) < self.near * max(n, m):
                continue
            if jaccard(tokens, group.tokens) >= self.near:
                return group
        return None


def _preference(member: tuple[int, Hit, str], as_of_given: bool) -> tuple:
    rank, hit, _ = member
    if as_of_given:
        return (-rank,)
    return (hit.valid_to is None, hit.valid_from or date.min, -rank)


def _merge(winner: Hit, members: list[Hit]) -> Hit:
    out = winner.model_copy(deep=True)
    out.score = max(h.score for h in members)
    for h in members:
        if h is winner:
            continue
        out.why.extend(w for w in h.why if w not in out.why)
        out.paths.extend(p for p in h.paths if p not in out.paths)
        for channel, score in h.channel_scores.items():
            if score > out.channel_scores.get(channel, float("-inf")):
                out.channel_scores[channel] = score
        for i in [h.id, *h.duplicates]:
            if i != out.id and i not in out.duplicates:
                out.duplicates.append(i)
    return out


__all__ = ["Collapsed", "Dedupe", "jaccard", "normalise", "token_set"]
