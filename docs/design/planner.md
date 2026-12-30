# Design: a query planner with EXPLAIN and selectable optimizers

> The design behind planned searches and EXPLAIN: what was proposed, what was built, and the decisions taken.
>
> [← Home](../index.md)

Status: built (P0 to P5), with the owner's decisions below. User docs:
[Optimizers, presets and EXPLAIN](../optimizers.md). Roadmap item: "a
cost-based planner with `EXPLAIN`, filter pushdown, validity-aware indexes,
epoch caches, learned fusion weights".

## As built: where it differs from the proposal

- There is no separate executor. An optimizer edits a `Draft` of the base
  pipeline, and the plan compiles to an ordinary `Pipeline`: channels wrapped
  in `Depth`, `RRF(k, weights, tiebreak)`, `filter_stage`, `query_rewrite`,
  dedupe and depth settings. That pipeline runs it. `optimizer=None` skips
  planning entirely, so the default path is the code that ran before.
  Tests check that `"none"` (planned, identity) returns exactly the hits of
  no optimizer.
- **Yield** statistics, and dropping channels by yield per ms, are not
  built. Budgets are soft (decision 7), so nothing needs yield.
- The rule optimizer skips exact when the query names no entity. Graph is
  not skipped: it is seeded by the other channels' hits, not only by
  entities. The "exact-first weights for code lookups" rule is not built.
- Mask scan against an interval index: only the mask exists. Masks are
  cached per revision boundary, which makes the scan cheap enough at
  current sizes.
- `audit-exact` does not force `analyze=True`. Callers store the plan with
  `attest(..., plan=ledger.explain(...))`.

## Decisions (owner)

1. Per-channel filtering before fusion stays the default. `legacy` restores
   the post-fusion filter, BM25 and exact over every version, and ties by
   id.
2. The default optimizer stays `None`.
3. One global tuned profile. `ProfileSettings.by_intent` is the reserved
   extension point for per-intent settings.
4. Tuning objective: nDCG@k, with MRR reported.
5. Profiles are JSON files carrying split ids, a golden hash and a corpus
   fingerprint.
6. `audit-exact` collapses duplicates and lists every copy in
   `Hit.duplicates`. Evidence bundles store the plan.
7. Latency budgets are soft: depth comes down first, a channel is never
   dropped, and every reduction (or an unmet budget) is a decision in
   EXPLAIN and the trace.
8. The hashing embedder's default weight is unchanged. `rule`, `cost` and
   `balanced` halve it when the dense channel uses the built-in hashing
   embedder, and record that. `audit-exact` does not.
9. Question words and list markers are query-layer stop words
   (`QuestionWords`), applied by the rule optimizer and every preset, and
   opt-in on `None` through `Pipeline(query_rewrite=...)`.

## Goals and constraints

- One search call can choose how it is planned: `rule`, `cost`, `tuned`, or a
  named preset (`fast`, `balanced`, `audit-exact`).
- **Backward compatible.** `optimizer=None` (the default) runs the pipeline
  exactly as it does today. That is enforced by a test comparing hits and
  traces.
- **No optimizer may trade temporal correctness.** The point-in-time filter,
  scope and overlay rules are never planned away. A plan can only change
  depth, channel choice, weights, caching and where the filter runs.
- Plans are deterministic for the same inputs and statistics, and every
  plan is explainable.

## Plan representation

A `Plan` is a small frozen tree, built per query and run by the executor
(today's `Pipeline.search` loop becomes `Pipeline.execute(plan)`):

```text
Plan(optimizer, preset, fingerprint, epoch, query features,
     scans:   [Scan(channel, depth, filter="pushdown"|"post", index="mask"|"where"|"full",
                    weight, est_rows, est_ms)],
     expand:  Expand(graph, hops, decay, seed_hits) | None,
     filter:  PointInTime(stage="per-channel"),
     fuse:    RRF(k, weights, tiebreak="evidence"),
     dedupe:  Dedupe(near) | None,  rerank: name | None,
     deepen:  Deepen(oversample, max_rounds),
     caches:  [CacheUse(kind, key, hit)],
     decisions: [Decision(rule, action, reason)])
```

`fingerprint` hashes every setting that can change results (not the
estimates), so two runs can be compared plan for plan.

## EXPLAIN

`await ledger.explain(query, k, as_of=..., optimizer=..., analyze=False)`
returns the `Plan`. `str(plan)` is text, `plan.to_dict()` is JSON (Studio
renders it next to the trace). With `analyze=True` it runs the search and
attaches actuals from `SearchTrace` (rows, ms, dropped, collapsed, rounds)
next to each estimate.

```text
Search k=5 as_of=2019-06-01 optimizer=cost fingerprint=3f9a1c  epoch=412
  records 121, in force 52 (mask: boundary 2016-12-30, cached)
-> Dedupe near=0.9                                   actual collapsed 1
  -> Fuse RRF k=60 {exact 2.0, lexical 1.0, dense 1.0} tiebreak=evidence
    -> Filter point-in-time, per channel             actual dropped 0
      -> Scan exact    skipped: query names no entity
      -> Scan lexical  depth 20  pushdown mask, snapshot stats  est 0.3 ms  actual 0.2 ms
      -> Scan dense    depth 20  pushdown where               est 2.0 ms  actual 2.4 ms
      -> Expand graph  hops 2, seeds 5, edges valid at as_of   est 0.4 ms
Deepen oversample 4, rounds est 1 / actual 1
Decisions: [rule] skip exact (no entities); [cost] depth 20 covers k/selectivity
```

## The optimizers

**`None` (default)** builds the identity plan from the pipeline as given:
today's behaviour.

**`rule`** applies deterministic rewrites without statistics, each recorded
as a `Decision`:
- skip `Exact` and `Graph` when the query names no entity and there are no
  seeds;
- push the filter down into every channel that supports it (BM25 and exact
  through the validity mask, dense through `where` when the index takes
  filters), and keep the per-channel post-filter for the rest;
- turn on `Dedupe`;
- start at `depth = k * oversample`;
- use `exact-first` weights when `QueryParser` sees a code or id lookup.

**`cost`** is rule plus estimates from cheap statistics, cached per epoch:
- N, and in-force selectivity *s* from the mask's popcount;
- per-channel latency, an EWMA taken from traces;
- per-channel yield, the share of credited hits in recent eval reports.

It chooses:
- **depth** `ceil(k * oversample / s)`, capped, so a selective date does
  not cost extra rounds (each round re-runs every channel);
- **pushdown or post-filter** for external indexes (pushdown when *s* is
  low and the translator exists);
- **mask scan or interval index**;
- under `latency_budget_ms`, dropping the channel with the lowest
  yield-per-ms first. A channel is never dropped when it is the only one
  that can find the query's entities.

**`tuned`** is `cost` plus a `Profile` learned offline: RRF weights per
channel (optionally per query intent), `rrf_k`, `oversample` and
`dedupe.near`.

## Presets

| Preset | Optimizer | Settings |
|---|---|---|
| `fast` | rule | exact + lexical (+ dense only with a filtering ANN index), no graph, oversample 2, max_rounds 2, exact-only dedupe |
| `balanced` | cost (tuned if a profile is configured) | `hybrid_graph` channels, oversample 4, dedupe 0.9 |
| `audit-exact` | rule, exhaustive | every channel; lexical depth = all records in force (no truncation); deepen until no channel saturates; default weights, never learned ones; dedupe keeps every copy in `duplicates`; `analyze=True` always, with the plan and epoch stored in evidence bundles |

A preset is a named `PlanSettings` and can be overridden field by field:
`optimizer=Preset("balanced", oversample=6)`.

## Public API (additive)

```python
await ledger.search(q, k, as_of=d, optimizer="balanced")    # preset name
await ledger.search(q, k, optimizer=CostOptimizer(latency_budget_ms=50))
await ledger.search(q, k, optimizer=Tuned.load("profiles/policies.json"))
Ledger(store, optimizer="balanced")     # default for this ledger
Pipeline.search(..., optimizer=...); HybridRetriever(..., optimizer=...)
```

`pipeline=` and `optimizer=` compose: the optimizer rewrites the plan of the
pipeline given, or of the default one. The `Optimizer` protocol is
`plan(query, k, ctx: PlanContext) -> Plan`, so hosts can bring their own.

## Validity-aware indexes and epoch caches

- **Epoch.** Expose `ledger.epoch`, today's `_generation`. Every cache is
  keyed by `(epoch, scope, known_at)`: the corpus (as
  `LedgerRetriever(cache_corpus=True)` does now), masks, BM25 snapshot
  statistics, dense indexes and plans.
- **Validity masks by boundary.** Phase 1 caches masks by filter, so every
  date gets its own mask. Instead, sort the distinct validity boundaries
  and key the mask by the latest boundary at or before `as_of`. Every date
  between two revisions then shares one mask and one set of BM25
  statistics. Per-basis `as_of` mappings key by the tuple of boundaries.

## Tuned profiles: train on dev only

- **Split.** `split(golden, dev=0.7, by="document")` assigns each query by
  hashing its group key: the first expected document, so probes about one
  document never straddle the split. Tags are stratified. The split is
  deterministic and is stored with the profile: the dev and test ids, plus a
  hash of the golden file.
- **Training.** `python -m recensio.eval tune --golden g.jsonl --pipeline
  m:f --out profile.json` runs coordinate ascent over weights, `rrf_k` and
  `oversample` on the dev split only. It maximises nDCG@k subject to
  `temporal_violation_rate == 0` and a duplicate rate no worse than the
  default plan's, and reports test-split metrics once at the end. A test
  guards against leakage by instrumenting the search function and asserting
  that no test id is queried while tuning.
- **Storage.** The profile is JSON: settings, objective, dev and test
  metrics against the default, the split ids, the golden hash, the Recensio
  version and the corpus fingerprint. `Tuned.load` warns when the corpus
  fingerprint differs, and refuses when the golden it is evaluated on
  overlaps its dev ids.

## Tracing and eval reports

- A `recensio.plan` span (a child of `recensio.search`) carries the
  optimizer, preset, fingerprint, profile hash, decision count and
  estimated cost. Scan, fuse, filter and dedupe spans gain `est_rows` and
  `est_ms` next to the actuals they already record.
- `evaluate(..., optimizer=...)` and `--optimizer` on the CLI. The report
  config records the optimizer, preset, plan fingerprint and profile hash,
  and each `QueryResult` records its plan fingerprint, so `Report.diff`
  can attribute a change to a plan change. `assert_no_regression` gates a
  tuned profile against the default on the test split in CI.

## Test plan

1. **Identity.** `optimizer=None` gives the same hits, scores and trace as
   `Pipeline.search` across the suite and both fixtures.
2. **Invariants for every optimizer and preset.** No temporal violations;
   every hit has a citation; `audit-exact` rankings equal those of the
   snapshot index (the Phase 1 property test).
3. **Rules.** One unit test per rule, checking its `Decision`; plan
   fingerprints are deterministic.
4. **Cost.** On fixtures, estimates fall within a tolerance of actuals; the
   chosen depth avoids extra rounds (rounds counted); budgets are respected
   under a fake clock.
5. **Tuned.** The split is deterministic, profiles round-trip, no test ids
   are queried while training, loading checks fingerprints, and the tuned
   profile shows no regression on the test split.
6. **Output shapes.** EXPLAIN text snapshots and a stable JSON shape; the
   plan span's attributes; the report config.

## Build order (rough sizes)

| Phase | What | Size |
|---|---|---|
| P0 | `Plan`, `Decision`, identity planner, `Pipeline.execute`, `optimizer=` plumbing, EXPLAIN (text/JSON), plan span, identity tests | S-M |
| P1 | `ledger.epoch`, epoch-keyed caches, boundary-keyed masks | S |
| P2 | `rule` optimizer; `fast` and `audit-exact` presets; `balanced` on rule at first | M |
| P3 | statistics (latency EWMA, selectivity, yield), `cost` optimizer, EXPLAIN ANALYZE estimates against actuals | M |
| P4 | split, `tune` CLI, profiles, `tuned`, eval and CI integration | M |
| P5 | pushdown decisions for external indexes through the filter translators; docs; roadmap | S-M |

## Open questions for the owner

Answered: see [Decisions](#decisions-owner).
