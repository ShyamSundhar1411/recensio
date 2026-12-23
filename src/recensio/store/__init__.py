"""Storage adapters. `SqlAlchemyStore` and `SqlEdgeSink` need the `sqlalchemy` extra."""

from recensio.store.base import LedgerStore, Usage
from recensio.store.memory import MemoryStore

__all__ = ["LedgerStore", "MemoryStore", "SqlAlchemyStore", "SqlEdgeSink", "Usage"]


def __getattr__(name: str):
    if name == "SqlAlchemyStore":
        from recensio.store.sqlalchemy import SqlAlchemyStore

        return SqlAlchemyStore
    if name == "SqlEdgeSink":
        from recensio.store.edges import SqlEdgeSink

        return SqlEdgeSink
    raise AttributeError(name)
