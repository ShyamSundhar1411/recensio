"""`TracedStore`: any `LedgerStore`, with a span around each call.

The ledger wraps its store in one, so every storage backend (MemoryStore,
SqlAlchemyStore, your own) is traced the same way without any code of its
own: a `recensio.store.<operation>` span (kind store) with
`db.system.name`, `db.operation.name` and, for calls returning a
collection, `db.response.returned_rows`. Nothing else is recorded: no ids,
no text. With tracing off a call costs one check.

`db.system.name` is the store's `db_system` attribute if it has one, the
SQLAlchemy dialect's name for an engine-backed store, else the class name
without "Store", lowercased ("memory").
"""

from typing import Any

from recensio import tracing
from recensio.telemetry import SpanKind


def db_system(store: Any) -> str:
    named = getattr(store, "db_system", None)
    if isinstance(named, str) and named:
        return named
    engine = getattr(store, "engine", None)
    dialect = getattr(getattr(engine, "dialect", None), "name", None)
    if isinstance(dialect, str) and dialect:
        return dialect
    name = type(store).__name__
    return (name[: -len("Store")] if name.endswith("Store") else name).lower()


class TracedStore:
    """A `LedgerStore` that forwards every call to `inner`, inside a span."""

    def __init__(self, inner: Any) -> None:
        if isinstance(inner, TracedStore):
            inner = inner.inner
        self.inner = inner
        self.system = db_system(inner)

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self.inner, name)
        if name.startswith("_") or not callable(attr):
            return attr
        import inspect

        if not inspect.iscoroutinefunction(attr):
            return attr
        system = self.system

        async def call(*args: Any, **kwargs: Any) -> Any:
            tel = tracing.active()
            if tel.tracer is None:
                return await attr(*args, **kwargs)
            attrs = {"db.system": system, "db.operation": name}
            with tel.span(f"recensio.store.{name}", SpanKind.STORE, attrs) as s:
                out = await attr(*args, **kwargs)
                if isinstance(out, (list, dict, set, frozenset, tuple)):
                    tel.set_attrs(s, {"rows": len(out)})
                return out

        call.__name__ = name
        call.__qualname__ = f"TracedStore.{name}"
        self.__dict__[name] = call  # built once per operation
        return call

    def __repr__(self) -> str:
        return f"TracedStore({self.inner!r})"
