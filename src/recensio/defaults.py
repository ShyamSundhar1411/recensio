"""`Defaults`: the one place Recensio's default collaborators are built.

Every component takes its collaborators as constructor arguments; whatever
is not passed comes from a `Defaults`. `DEFAULTS` is the stock one:

| Field | Default |
|---|---|
| `store` | `MemoryStore()` |
| `clock` | `SystemClock()` (UTC) |
| `timer` | `Timer` (monotonic) |
| `telemetry` | None: the process-wide `tracing` configuration |
| `normaliser` | `Normaliser()` |
| `segmenter` | `Lines(unwrap=True)` |
| `extractor` | `RegexExtractor()` |
| `embedder` | `HashingEmbedder()` |
| `pipeline` | `hybrid_graph()` |
| `log_sinks` | none |

Swap any piece for a whole application, or for tests:

    defaults = Defaults(clock=ManualClock(t0), telemetry=Telemetry.create(provider))
    ledger = defaults.ledger(SqlAlchemyStore(engine))   # or Ledger(store, defaults=defaults)

Factories (`store`, `normaliser`, `segmenter`, `extractor`, `embedder`,
`pipeline`, `timer`) are called once per component, so components never
share a mutable default by accident.
"""

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Sequence

from recensio.clock import SYSTEM_CLOCK, Clock, Timer
from recensio.extract import EntityExtractor, RegexExtractor
from recensio.logging import LogSink, SinkHandler, attach
from recensio.retrieval.embed import Embedder, HashingEmbedder
from recensio.segment import Lines, Normaliser, Segmenter
from recensio.store.base import LedgerStore
from recensio.store.memory import MemoryStore
from recensio.tracing import Telemetry

if TYPE_CHECKING:  # pragma: no cover
    from recensio.ledger import Ledger
    from recensio.retrieval.pipeline import Pipeline

__all__ = ["DEFAULTS", "Defaults"]


def _segmenter() -> Segmenter:
    return Lines(unwrap=True)


def _pipeline() -> "Pipeline":
    from recensio.retrieval.pipeline import hybrid_graph

    return hybrid_graph()


@dataclass(frozen=True)
class Defaults:
    """Factories and instances for every collaborator a component needs."""

    store: Callable[[], LedgerStore] = MemoryStore
    clock: Clock = SYSTEM_CLOCK
    timer: Callable[[], Timer] = Timer
    telemetry: Telemetry | None = None
    normaliser: Callable[[], Normaliser] = Normaliser
    segmenter: Callable[[], Segmenter] = _segmenter
    extractor: Callable[[], EntityExtractor] = RegexExtractor
    embedder: Callable[[], Embedder] = HashingEmbedder
    pipeline: Callable[[], "Pipeline"] = _pipeline
    log_sinks: Sequence[LogSink] = field(default_factory=tuple)

    def replace(self, **changes: Any) -> "Defaults":
        """A copy with some fields changed."""
        return replace(self, **changes)

    def ledger(self, store: LedgerStore | None = None, **kwargs: Any) -> "Ledger":
        """A `Ledger` built from these defaults (keyword arguments win)."""
        from recensio.ledger import Ledger

        return Ledger(
            store if store is not None else self.store(), defaults=self, **kwargs
        )

    def attach_log_sinks(self) -> list[SinkHandler]:
        """Attach `log_sinks` to the `recensio` logger; returns the handlers."""
        return [attach(sink) for sink in self.log_sinks]


DEFAULTS = Defaults()
