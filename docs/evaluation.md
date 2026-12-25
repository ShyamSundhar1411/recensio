# Evaluating retrieval

> Measure any retriever against a golden set, check that answers come from the right version, compare runs and gate CI on regressions.
>
> [← Home](index.md)

`recensio.eval` measures any retriever against a golden set, compares two
runs, gates CI on regressions, and traces retrievals in production.

```python
from recensio import hybrid_graph
from recensio.eval import (LedgerRetriever, assert_no_regression, evaluate,
                           load_golden, load_report, render, temporal_probes)

golden = await temporal_probes(ledger) + load_golden("golden.jsonl")
report = await evaluate(golden, LedgerRetriever(ledger, hybrid_graph()), k=10)
print(render(report))                       # overall, then one row per tag
report.save("candidate.json")
assert_no_regression(report, load_report("baseline.json"))
```

## Golden sets

JSONL, one query per line:

```json
{"id": "refunds-1", "query": "refund window for annual plans",
 "as_of": "2026-03-01", "known_at": null, "scope": null,
 "expected": [{"document": "policy:refunds", "version": 3}],
 "must_not": [{"segment": "9f2c...", "document": "policy:refunds"}],
 "tags": ["lookup"], "k": null, "source": "how the probe was made"}
```

| Field | Meaning |
|---|---|
| `as_of` | a date, a mapping of basis to date (`{"signed": "2026-01-10", "*": "2026-02-01"}`), or null |
| `known_at`, `scope` | passed to the retriever as given |
| `expected` | targets a correct answer contains; they drive the quality metrics |
| `must_not` | targets that must not come back (a superseded segment, say) |
| `tags` | groups for the per-tag rows (query type, source, difficulty) |
| `k` | overrides the run's k for this query |

A **target** names any of `record`, `segment`, `document` (key or id),
`version` (number), `text` (a case-insensitive fragment) and `grade` (for
nDCG, default 1). A hit matches when every field given agrees. A bare
string in `expected` is a document key. A query without `expected` is not
scored for quality; its hits are still checked for violations.

`save_golden`, `load_golden` (the error names the bad line) and
`count_tags` read and write the files.

### Probes from version history

`temporal_probes(ledger, scope=None, documents=None, ...)` builds golden
queries from the ledger's own history, so nothing is invented. For every
published version, each changed segment becomes a query (its text, cut to
`query_words` words) asked twice:

- **on `effective_from`**: the new segment is expected from that version;
  the segment it replaced (same order key) or removed must not come back;
- **the day before**: the replaced segment is expected from the version in
  force then; the new one must not come back.

A first version's day-before probe only checks that nothing leaks in
early. Removals are probed with the removed text. Probes are tagged
`temporal`, `temporal:on` or `temporal:before`, and `temporal:initial`,
`temporal:revision` or `temporal:removal`. Limit the volume with
`include_initial`, `initial_segments` and `max_segments`.

When a version rewrites a document wholesale, the pairing by order key
can expect an unrelated old segment on the day before; treat a miss on
such a probe with care.

## What can be evaluated

- a retriever with `async search(query, k, *, as_of=, scope=, known_at=)`
  (`HybridRetriever`, `Ledger.wrap(...)`, `LedgerRetriever`,
  `PipelineRetriever`); keyword arguments it does not take are not passed,
  so a plain `search(query, k)` works;
- a `Pipeline` with `corpus=` or `ledger=`;
- a callable `fn(golden_query, k)`, sync or async.

It may return hits, anything `to_hit` understands (dicts, LangChain
documents, tuples), or `Retrieved(hits, stages)` with per-stage timings in
milliseconds. `LedgerRetriever(ledger, pipeline, cache_corpus=False)`
reports `corpus` and `pipeline` stages; with `cache_corpus=True` it reuses
the corpus while the ledger is unchanged (same results, less time).

Queries run one at a time, after `warmup` untimed queries. A query that
raises is recorded with its error and counted in `errors`.

## Metrics

Computed per query, then overall and per tag.

| Metric | Definition |
|---|---|
| `recall`, `recall_at` (1, 3, 5) | targets found in the top k (or cutoff) / targets expected |
| `precision` | hits matching any target / k |
| `mrr` | 1 / rank of the first relevant hit |
| `ndcg` | graded gains of credited hits against the ideal order; each target is credited once |
| `hit_rate` | queries with at least one target found |
| `temporal_violation_rate` | violating hits / hits returned; must be 0 |
| `temporal_violation_queries` | queries with any violation |
| `violations` | counts by kind: `not_yet_valid` (valid_from after as_of), `superseded` (valid_to at or before as_of), `wrong_scope`, `must_not` |
| `duplicate_rate` | hits repeating an earlier hit's text, exactly after normalising, or with token-set Jaccard >= 0.9 (`near_duplicate=`) / hits returned; the pipeline's `Dedupe` folds the same repeats |
| `empty_rate` | scored queries that returned nothing |
| `latency_p50_ms`, `latency_p95_ms`, `stages_p50_ms` | nearest-rank percentiles |
| `channels` | per channel: hits, relevant (credited hits it found), unique (credited hits only it found), share |

Violations use the hit's own validity interval and, for a per-basis
`as_of`, the hit's basis field (`basis_field="basis"`).

## Reports

`evaluate` returns a `Report`: name, k, config (the pipeline's channels,
weights, depth, and your `metadata`), wall time, `overall`, `by_tag` and
`queries` (each with its found ranks, missed targets, violations,
duplicates and top hits). `report.save(path, queries=False)` drops the
per-query detail. `render(report, tags=["set:*", "lookup"])` prints the
table for the tags named (a trailing `*` matches a prefix).

## Diff and CI gate

```python
d = diff(baseline, candidate, tolerances={"recall": 0.01})
print(render_diff(d))        # overall metric by metric, then deltas per tag
assert_no_regression(candidate, baseline, latency=False)   # raises RegressionError
```

A metric regresses when it gets worse by more than its tolerance:

- quality metrics: an absolute drop of 0.005 by default;
- violation, duplicate and empty rates: any increase;
- latency: more than 50% *and* more than 5 ms slower (timings are noisy);
  `latency=False` leaves latency out.

Pass a float per metric (absolute; relative for latency), a mapping, or a
`Tolerance`. Regressions print as `REGRESSION` and with `!` in the per-tag
grid, in red on a terminal (`NO_COLOR` turns colour off).

## Command line

```bash
python -m recensio.eval run --golden golden.jsonl --pipeline pkg.module:factory \
    --out report.json [--k 10] [--name candidate] [--tag lookup] [--summary-only] \
    [--optimizer rule|cost|fast|balanced|audit-exact|legacy|profile.json]
python -m recensio.eval tune --golden golden.jsonl --pipeline pkg.module:factory \
    --out profile.json [--k 5] [--dev 0.7] [--by document|query] [--seed 0]
python -m recensio.eval show report.json [--no-tags]
python -m recensio.eval diff baseline.json candidate.json [--tol recall=0.01] \
    [--fail-on-regression] [--no-latency] [--only-changed]
```

`--pipeline` names a factory (sync or async, no arguments) that returns
anything `evaluate` accepts. `diff --fail-on-regression` exits 1 on a
regression.

`evaluate(..., optimizer=...)` and `--optimizer` search under an optimizer
(a ledger, a `LedgerRetriever` or a pipeline with `ledger=`). The report's
config names the optimizer (and the profile's hash), and each query records
its plan's fingerprint. `tune` writes a profile tuned on a dev split only.
`evaluate` refuses to score a profile on its own dev queries. See
[Optimizers](optimizers.md#tuned-profiles).

## Online telemetry

```python
from recensio.eval import JsonlTraceSink, RetrievalTracer

tracer = RetrievalTracer(JsonlTraceSink("retrievals.jsonl"), sample_rate=1.0)
retriever = tracer.wrap(retriever)      # same search() signature
hits = await retriever.search("refund window", k=5, as_of=d,
                              trace_context={"run_id": run_id})
```

Each `TraceEvent` holds the query and its normalised form, as_of,
known_at, scope, k, the plan (channels, weights, depth), the hits (id,
document, segment, version, validity, score, `why`, per-channel scores),
latency and stages, an error if the call raised, your context, and two
flags: `empty`, and `weak` (no exact hit and no hit two channels agree
on; pass `weak=` to change it). Sinks: `MemoryTraceSink`,
`JsonlTraceSink`, `CallbackTraceSink(fn)` (sync or async, for a table or
a queue), or anything with `write(event)`. A failing sink is logged,
never raised into the retrieval. `read_traces(path)` loads a JSONL file.

## Reproducibility

Rankings break equal RRF scores on normalised channel evidence and then
by record id, and record ids start with the document id. Document ids are random UUIDs by default, so two ledgers
built from the same files can order tied hits differently. For baselines,
build the evaluation ledger with deterministic ids, or compare runs on
the same ledger instance. `examples/quality/fixture.py` (a small ledger with
repeated passages, a long one-line document and a revision, plus its golden
set) builds its ids from a counter for that reason.
