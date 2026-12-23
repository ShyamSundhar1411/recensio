"""Abbreviations, synonyms and hierarchies: weighted query expansions.

    lex = Lexicon()
    lex.abbreviation("SLA", "service level agreement")
    lex.synonyms("refund", "reimbursement", weight=0.5)
    lex.pattern(r"\\bArt\\.?\\s*(\\d+)", "Article {1}")
    lex.expand("SLA refund terms")
    # [Expansion("service level agreement", 0.8, "abbreviation", of="SLA"),
    #  Expansion("reimbursement", 0.5, "synonym", of="refund")]

The words of the query weigh 1.0; every expansion weighs less (the default
is 0.8 for an abbreviation's long form, 0.6 for a synonym, a decay per level
for a hierarchy), so an expansion never outranks what was asked. An
abbreviation expands both ways unless `bidirectional=False`. Short all-caps
abbreviations (up to four letters, "IT", "PO") match case-sensitively, so
"it" and "po" in running text do not trigger them; pass `case_sensitive` to
override. A `HierarchyExpander` turns an entity into its ancestors
("acct:410020" -> "acct:4100" -> "acct:41"); `PrefixHierarchy` is the
code-prefix one.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class Expansion:
    term: str
    weight: float
    source: str  # "abbreviation" | "synonym" | "pattern" | "hierarchy" | ...
    of: str  # what in the query triggered it
    entity: str | None = None


@dataclass
class _Entry:
    match: str
    expansions: list[tuple[str, float]]
    source: str
    case_sensitive: bool
    regex: re.Pattern = field(init=False)

    def __post_init__(self) -> None:
        flags = 0 if self.case_sensitive else re.I
        self.regex = re.compile(rf"(?<![\w/]){re.escape(self.match)}(?![\w/])", flags)


def _auto_case(term: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", term)
    return bool(letters) and len(letters) <= 4 and term.upper() == term


def _check(weight: float) -> float:
    if not 0.0 < weight < 1.0:
        raise ValueError("an expansion weighs more than 0 and less than 1")
    return weight


class Lexicon:
    def __init__(
        self,
        *,
        abbreviation_weight: float = 0.8,
        synonym_weight: float = 0.6,
        pattern_weight: float = 0.8,
    ) -> None:
        self.abbreviation_weight = _check(abbreviation_weight)
        self.synonym_weight = _check(synonym_weight)
        self.pattern_weight = _check(pattern_weight)
        self._entries: list[_Entry] = []
        self._patterns: list[tuple[re.Pattern, str, float, str]] = []

    def __len__(self) -> int:
        return len(self._entries) + len(self._patterns)

    def add(
        self,
        term: str,
        expansions: Iterable[str],
        *,
        source: str = "synonym",
        weight: float | None = None,
        case_sensitive: bool | None = None,
    ) -> "Lexicon":
        w = _check(weight if weight is not None else self.synonym_weight)
        cs = _auto_case(term) if case_sensitive is None else case_sensitive
        exp = [(e, w) for e in expansions if e != term]
        for entry in self._entries:
            if entry.match == term and entry.source == source:
                entry.expansions += [x for x in exp if x not in entry.expansions]
                return self
        self._entries.append(_Entry(term, exp, source, cs))
        return self

    def abbreviation(
        self,
        short: str,
        *longs: str,
        weight: float | None = None,
        bidirectional: bool = True,
        case_sensitive: bool | None = None,
    ) -> "Lexicon":
        w = weight if weight is not None else self.abbreviation_weight
        self.add(
            short, longs, source="abbreviation", weight=w, case_sensitive=case_sensitive
        )
        if bidirectional:
            for long in longs:
                self.add(
                    long, [short], source="abbreviation", weight=w, case_sensitive=False
                )
        return self

    def synonyms(self, *group: str, weight: float | None = None) -> "Lexicon":
        for term in group:
            self.add(
                term, [g for g in group if g != term], source="synonym", weight=weight
            )
        return self

    def pattern(
        self, regex: str, template: str, *, weight: float | None = None, flags: int = 0
    ) -> "Lexicon":
        """A regex whose match expands to `template` ({0} the match, {1}.. groups)."""
        w = _check(weight if weight is not None else self.pattern_weight)
        self._patterns.append((re.compile(regex, flags), template, w, "pattern"))
        return self

    def expand(self, text: str) -> list[Expansion]:
        """Expansions for the terms in `text`; longer terms win overlaps, and
        a term already in the text is never added."""
        found: list[Expansion] = []
        taken: list[tuple[int, int]] = []
        lowered = text.lower()
        seen: set[str] = set()

        def add(term: str, weight: float, source: str, of: str) -> None:
            key = term.lower()
            if key in seen or re.search(
                rf"(?<![\w/]){re.escape(key)}(?![\w/])", lowered
            ):
                return
            seen.add(key)
            found.append(Expansion(term, weight, source, of))

        for entry in sorted(self._entries, key=lambda e: -len(e.match)):
            for m in entry.regex.finditer(text):
                s, e = m.span()
                if any(s < te and ts < e for ts, te in taken):
                    continue
                taken.append((s, e))
                for term, weight in entry.expansions:
                    add(term, weight, entry.source, m.group(0))
        for regex, template, weight, source in self._patterns:
            for m in regex.finditer(text):
                term = template.format(m.group(0), *m.groups())
                add(term, weight, source, m.group(0))
        return found

    # -- loading -------------------------------------------------------------------

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], **kw: Any) -> "Lexicon":
        """{"abbreviations": {"SLA": ["service level agreement"]},
        "synonyms": [["refund", "reimbursement"]],
        "patterns": [{"regex": "...", "template": "...", "weight": 0.7}]}"""
        lex = cls(**kw)
        for short, longs in (data.get("abbreviations") or {}).items():
            lex.abbreviation(short, *([longs] if isinstance(longs, str) else longs))
        for group in data.get("synonyms") or ():
            if isinstance(group, Mapping):
                lex.synonyms(*group["terms"], weight=group.get("weight"))
            else:
                lex.synonyms(*group)
        for p in data.get("patterns") or ():
            lex.pattern(p["regex"], p["template"], weight=p.get("weight"))
        return lex

    @classmethod
    def load(cls, path: str | Path, **kw: Any) -> "Lexicon":
        return cls.from_mapping(json.loads(Path(path).read_text()), **kw)

    def terms(self) -> list[str]:
        return [e.match for e in self._entries]


class HierarchyExpander(Protocol):
    def expand(self, entity: str) -> Sequence[tuple[str, float]]:
        """Ancestors of the entity, nearest first, with weights below 1."""
        ...


@dataclass
class PrefixHierarchy:
    """Ancestors of `kind:<code>` by code prefix: 410020 -> 4100 -> 41.

    `lengths` are the prefix lengths of the levels above, longest first;
    each level up multiplies the weight by `decay`. `render` gives the text
    form of an ancestor to add to the query (default: the bare code).
    """

    kind: str
    lengths: Sequence[int]
    decay: float = 0.5
    render: Callable[[str], str] | None = None

    def expand(self, entity: str) -> list[tuple[str, float]]:
        prefix = f"{self.kind}:"
        if not entity.startswith(prefix):
            return []
        code = entity[len(prefix) :]
        out = []
        w = 1.0
        for n in self.lengths:
            if len(code) > n:
                w *= self.decay
                out.append((f"{prefix}{code[:n]}", w))
        return out

    def text(self, entity: str) -> str:
        code = entity.split(":", 1)[-1]
        return self.render(code) if self.render else code
