"""Mirror Recensio's graph into Neo4j with a CallbackSink (example only).

Recensio has no Neo4j dependency. This file shows the shape of a sink: every
change set carries the edges it opened, closed and removed, with validity
dates as YYYYMMDD ints, so a graph store can answer "as of" questions with a
plain `WHERE e.valid_from <= $day < e.valid_to` filter.

    pip install neo4j
    sink = neo4j_sink(GraphDatabase.driver(url, auth=(user, password)))
    ledger = Ledger(store, sinks=[sink])
    await ledger.replay(sink)          # backfill an empty graph

Not run by the test suite.
"""

from recensio import CallbackSink, ChangeSet
from recensio.records import OPEN_END, date_int

UPSERT = """
UNWIND $edges AS e
MERGE (a:Node {id: e.src})
MERGE (b:Node {id: e.dst})
MERGE (a)-[r:REL {id: e.id}]->(b)
SET r += {relation: e.relation, record_id: e.record_id, scope: e.scope,
          valid_from: e.valid_from, valid_to: e.valid_to}
"""
CLOSE = "MATCH ()-[r:REL {id: $id}]->() SET r.valid_to = $valid_to"
DELETE = "MATCH ()-[r:REL {id: $id}]->() DELETE r"


def neo4j_sink(driver, database: str | None = None) -> CallbackSink:
    def apply(change: ChangeSet) -> None:
        with driver.session(database=database) as session:
            if change.edges_added:
                session.run(UPSERT, edges=[e.as_dict() for e in change.edges_added])
            for edge_id, end in change.edges_updated:
                session.run(CLOSE, id=edge_id, valid_to=date_int(end, OPEN_END))
            for edge_id in change.edges_removed:
                if change.kind in ("purge", "evict"):
                    session.run(DELETE, id=edge_id)
                else:
                    session.run(CLOSE, id=edge_id, valid_to=0)

    return CallbackSink(apply)
