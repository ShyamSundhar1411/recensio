# Extending Recensio

> Where to plug things in: the clock and timer, the version lifecycle, the defaults every component falls back on, and the seams (stores, indexes, embedders, telemetry, logging).
>
> [← Home](index.md)

Every integration seam is an abstract base class or a runtime-checkable
Protocol, and every component takes its collaborators as arguments, so
swapping a piece happens in one place.

| Seam | Contract | Built in | Guide |
|---|---|---|---|
| Ledger storage | `LedgerStore` (Protocol) | `MemoryStore`, `SqlAlchemyStore` | [Storage](storage.md) |
| Vector store | `VectorStoreAdapter` (ABC), `VectorIndex` / `MirrorIndex` (Protocols) | Qdrant, LanceDB, pgvector, Chroma, `BruteForceIndex` | [Writing your own adapter](integrations.md#writing-your-own-adapter) |
| Embedder | `Embedder` (Protocol), or any function | `HashingEmbedder`, `CachedEmbedder` | [Retrieval](retrieval.md) |
| Segmenter, extractor | `Segmenter`, `EntityExtractor` (Protocols) | `Lines`, `Paragraphs`, `RegexExtractor` | [Concepts](concepts.md) |
| Change sinks | `ChangeSink` (Protocol) | `MirrorSink`, `ChromaSink`, `IndexSink`, `ArchiveSink` | [Integrating with your RAG](integration.md) |
| Tracing | `TelemetryBackend` (ABC) | OTel, generic, Langfuse, LangSmith, OpenInference | [Tracing](tracing.md#telemetry-backends) |
| Logging | `LogSink` (ABC) | `StdlibSink`, `SentrySink` | [Logging](logging.md) |
| Time | `Clock` (ABC), `Timer` | `SystemClock`, `FixedClock`, `ManualClock` | below |

## Clock and Timer

All time Recensio reads comes from `recensio.clock`: transaction times,
default effective dates, Studio's and the query parser's "today", report
timestamps, and every duration in spans, logs and evaluation reports.

```python
from datetime import datetime, timezone

from recensio import Ledger, MemoryStore
from recensio.clock import ManualClock, SystemClock, Timer

clock = ManualClock(datetime(2025, 1, 1, tzinfo=timezone.utc))
ledger = Ledger(MemoryStore(), clock=clock)   # a plain callable returning a datetime works too
clock.advance(days=30)                        # tests move time by hand

with Timer() as t:                            # monotonic
    ...
print(t.ms)
```

- `Clock`: `now()` (timezone-aware) and `today()`; subclass it and
  implement `now()`. `SystemClock` is UTC, the default everywhere.
  `FixedClock(at)` never moves; `ManualClock(at)` moves with `set()` and
  `advance()`. A clock is callable, and `as_clock(fn)` wraps any
  `Callable[[], datetime]`, so `Ledger(clock=...)` accepts either.
- `Timer(source=time.perf_counter)`: `start()`, `lap()`, `stop()`, `ms`,
  `seconds`, and `with Timer() as t:`. Pass your own `source` in tests.

The default effective date of a revision without a parent, and Studio's
and the query parser's "today", are the clock's date in UTC.

## The version lifecycle

```
draft ──publish──▶ published ──withdraw──▶ withdrawn
  └───────────────withdraw──────────────────▲
```

`recensio.lifecycle` holds the states (`VersionStatus`), the allowed moves
(`TRANSITIONS`), and `transition(version, target, **updates)`, which
returns a moved copy or raises `IllegalTransition` (an `InvalidOps`, so
existing handlers keep working). `Ledger.publish` and `Ledger.withdraw` go
through it, and status checks use its predicates: `is_live` (published, not
withdrawn), `is_draft`, `is_published`, `is_withdrawn`, also available as
`Version.is_live`, `Version.is_draft` and `Version.is_withdrawn`.
`OpType` and `ChangeType` name the kinds of ops and change sets. All three
enums are `str` subclasses, so `VersionStatus.PUBLISHED == "published"`.

## Defaults

`recensio.defaults.Defaults` is the one place Recensio's default
collaborators are built: `store`, `clock`, `timer`, `telemetry`,
`normaliser`, `segmenter`, `extractor`, `embedder`, `pipeline` and
`log_sinks`. `DEFAULTS` is the stock set. Anything you pass to a component
wins; anything you do not comes from its `Defaults`.

```python
from recensio import tracing
from recensio.defaults import DEFAULTS, Defaults
from recensio.segment import Paragraphs

defaults = DEFAULTS.replace(
    clock=clock,
    segmenter=Paragraphs,                              # a factory, called per ledger
    telemetry=tracing.Telemetry.create(provider),
)
ledger = defaults.ledger(store)                        # same as Ledger(store, defaults=defaults)
```

Other entry points take their collaborators directly: `Ledger(...,
telemetry=)`, `evaluate(..., clock=, timer=)`, `build_server(...,
embedder=, pipeline=, log_sinks=)`, `build_router(ledger, ...)` and the
Studio follow the ledger they are given.
