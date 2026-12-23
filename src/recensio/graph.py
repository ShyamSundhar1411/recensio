"""A versioned knowledge graph derived from records.

Nodes are entities ("rule:R7") and records ("rec:<record id>"). Edges are
typed and carry the validity interval and scope of the record that asserts
them, so traversal at a date never walks an edge that was not in force then:

    rec  -mentions->   entity      the segment names the entity
    rec  -defines->    entity      the segment is (part of) its definition
    rec  -cites->      entity      the segment cites a source
    A    -references-> B           a segment defining A mentions B
    A    -cites->      S           a segment defining A cites S
    A    -parent_of->  B           a hierarchy the segment asserts
    rec2 -supersedes-> rec1        rec2 replaced rec1 (an edit)

Edge schema for mirroring into a graph store (Neo4j, Neptune, a table):
`{id, src, relation, dst, record_id, scope, valid_from, valid_to}` with dates
as in the record metadata (int YYYYMMDD; 99991231 while open).
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Callable, Iterable, Mapping

from recensio.extract import EntityExtractor, Extraction
from recensio.records import OPEN_END, Record, date_int, scope_tag

INVERSE = {
    "mentions": "mentioned_by",
    "defines": "defined_by",
    "references": "referenced_by",
    "parent_of": "child_of",
    "cites": "cited_by",
    "supersedes": "superseded_by",
}


def rec_node(record_id: str) -> str:
    return f"rec:{record_id}"


@dataclass(frozen=True)
class Edge:
    src: str
    relation: str
    dst: str
    record_id: str
    scope: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None

    @property
    def id(self) -> str:
        return f"{self.src}|{self.relation}|{self.dst}|{self.record_id}"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "src": self.src,
            "relation": self.relation,
            "dst": self.dst,
            "record_id": self.record_id,
            "scope": scope_tag(self.scope),
            "valid_from": date_int(self.valid_from),
            "valid_to": date_int(self.valid_to, OPEN_END),
        }


def edges_for(record: Record, extraction: Extraction) -> list[Edge]:
    def edge(src: str, rel: str, dst: str) -> Edge:
        return Edge(
            src, rel, dst, record.id, record.scope, record.valid_from, record.valid_to
        )

    node = rec_node(record.id)
    out: list[Edge] = []
    defined = [m.entity for m in extraction.mentions if m.relation == "defines"]
    for m in extraction.mentions:
        out.append(edge(node, m.relation, m.entity))
        if m.relation == "defines":
            continue
        for a in defined:
            if a != m.entity:
                rel = "cites" if m.relation == "cites" else "references"
                out.append(edge(a, rel, m.entity))
    out.extend(edge(link.src, link.relation, link.dst) for link in extraction.links)
    return list({e.id: e for e in out}.values())


class KnowledgeGraph:
    def __init__(self, edges: Iterable[Edge]) -> None:
        self.edges = list(edges)
        self.out: dict[str, list[Edge]] = defaultdict(list)
        self.inc: dict[str, list[Edge]] = defaultdict(list)
        for e in self.edges:
            self.out[e.src].append(e)
            self.inc[e.dst].append(e)

    @classmethod
    def from_records(
        cls,
        records: Iterable[Record],
        extractor: EntityExtractor,
        cache: dict[str, Extraction] | None = None,
    ) -> "KnowledgeGraph":
        cache = cache if cache is not None else {}
        edges: list[Edge] = []
        for r in records:
            key = f"{r.document_id}:{r.segment_id}" if r.segment_id else r.id
            if r.window_of:
                key = f"{key}@{r.start}"
            if key not in cache:
                cache[key] = extractor.extract(r.text, dict(r.metadata))
            edges.extend(edges_for(r, cache[key]))
        return cls(edges)

    def neighbours(
        self, node: str, valid: Callable[[Edge], bool]
    ) -> list[tuple[str, str, Edge]]:
        """(next node, relation as read from `node`, edge) over valid edges."""
        out = [(e.dst, e.relation, e) for e in self.out.get(node, ()) if valid(e)]
        out += [
            (e.src, INVERSE.get(e.relation, f"{e.relation}_by"), e)
            for e in self.inc.get(node, ())
            if valid(e)
        ]
        return out

    def records_for(self, entity: str, relation: str) -> list[str]:
        return [
            e.src[4:]
            for e in self.inc.get(entity, ())
            if e.relation == relation and e.src.startswith("rec:")
        ]

    def ancestors(self, entity: str) -> list[str]:
        """Entities above `entity` in parent_of hierarchies, nearest first."""
        out: list[str] = []
        frontier = [entity]
        while frontier:
            nxt = []
            for node in frontier:
                for e in self.inc.get(node, ()):
                    if e.relation == "parent_of" and e.src not in out:
                        out.append(e.src)
                        nxt.append(e.src)
            frontier = nxt
        return out


def supersedes_edges(
    ended: Mapping[str, Record], started: Mapping[str, Record]
) -> list[Edge]:
    """rec2 -supersedes-> rec1 when rec2 starts where rec1 ended, at its order key."""
    by_key = {(r.document_id, r.order_key): r for r in ended.values() if r.order_key}
    out = []
    for r in started.values():
        old = by_key.get((r.document_id, r.order_key))
        if old is not None and old.segment_id != r.segment_id:
            out.append(
                Edge(
                    rec_node(r.id),
                    "supersedes",
                    rec_node(old.id),
                    r.id,
                    r.scope,
                    r.valid_from,
                    r.valid_to,
                )
            )
    return out
