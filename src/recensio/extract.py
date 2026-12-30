"""Entity extraction: what a segment mentions, defines and cites.

The ledger derives its knowledge graph from these: segment -mentions-> entity,
segment -defines-> entity, entity -references-> entity (a segment defining A
mentions B), entity -parent_of-> entity (hierarchies such as a code's
chapter and heading), entity -cites-> source. Plug in any extractor with the
same `extract` method (an LLM-based one, say); the default is regex patterns.
"""

import re
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Iterable,
    Mapping,
    Protocol,
    Sequence,
    runtime_checkable,
)


@dataclass(frozen=True)
class Mention:
    entity: str
    relation: str = "mentions"  # "mentions" | "defines" | "cites" | any


@dataclass(frozen=True)
class Link:
    """An entity-to-entity relation asserted by the segment (e.g. parent_of)."""

    src: str
    relation: str
    dst: str


@dataclass
class Extraction:
    mentions: list[Mention] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)

    def entities(self) -> set[str]:
        return {m.entity for m in self.mentions}

    def extend(self, other: "Extraction") -> "Extraction":
        for m in other.mentions:
            if m not in self.mentions:
                self.mentions.append(m)
        for link in other.links:
            if link not in self.links:
                self.links.append(link)
        return self


@runtime_checkable
class EntityExtractor(Protocol):
    def extract(self, text: str, metadata: Mapping[str, Any]) -> Extraction:
        ...


QUERY = {"__query__": True}


@dataclass(frozen=True)
class Pattern:
    """A regex that yields entities `"{kind}:{value}"`.

    `value` is the first matching group (or the whole match), passed through
    `normalise`. `hierarchy(value)` may return ancestor values, most specific
    first, to add `parent_of` links. `when(metadata)` limits the pattern to
    some segments (it is ignored for queries, which may name anything).
    """

    kind: str
    regex: str
    relation: str = "mentions"
    flags: int = 0
    normalise: Callable[[str], str] | None = None
    hierarchy: Callable[[str], Sequence[str]] | None = None
    when: Callable[[Mapping[str, Any]], bool] | None = None

    def compiled(self) -> re.Pattern:
        return re.compile(self.regex, self.flags)


class RegexExtractor:
    """Entities from configurable patterns, plus the document's own entity.

    A segment whose metadata names an `entity` (say, the document is the
    definition of rule R7) `defines` it.
    """

    def __init__(
        self, patterns: Iterable[Pattern] = (), entity_field: str = "entity"
    ) -> None:
        self.patterns = [(p, p.compiled()) for p in patterns]
        self.entity_field = entity_field

    def extract(self, text: str, metadata: Mapping[str, Any]) -> Extraction:
        query = bool(metadata.get("__query__"))
        out = Extraction()
        own = metadata.get(self.entity_field)
        if own and not query:
            out.mentions.append(Mention(own, "defines"))
        for pattern, regex in self.patterns:
            if pattern.when and not query and not pattern.when(metadata):
                continue
            for match in regex.finditer(text):
                groups = [g for g in match.groups() if g]
                value = groups[0] if groups else match.group(0)
                if pattern.normalise:
                    value = pattern.normalise(value)
                if not value:
                    continue
                entity = f"{pattern.kind}:{value}"
                mention = Mention(entity, "mentions" if query else pattern.relation)
                if mention not in out.mentions:
                    out.mentions.append(mention)
                if pattern.hierarchy:
                    chain = [value, *pattern.hierarchy(value)]
                    for child, parent in zip(chain, chain[1:]):
                        link = Link(
                            f"{pattern.kind}:{parent}",
                            "parent_of",
                            f"{pattern.kind}:{child}",
                        )
                        if link not in out.links:
                            out.links.append(link)
        return out


class CompositeExtractor:
    """Several extractors, results merged (a regex one plus the host's own)."""

    def __init__(self, *extractors: EntityExtractor) -> None:
        self.extractors = extractors

    def extract(self, text: str, metadata: Mapping[str, Any]) -> Extraction:
        out = Extraction()
        for extractor in self.extractors:
            out.extend(extractor.extract(text, metadata))
        return out


def prefix_hierarchy(*lengths: int) -> Callable[[str], list[str]]:
    """Ancestors by prefix: `prefix_hierarchy(4, 2)("851830")` -> ["8518", "85"]."""

    def chain(value: str) -> list[str]:
        return [value[:n] for n in lengths if len(value) > n]

    return chain
