# Optimizers, presets and EXPLAIN

> Planned searches: how an optimizer chooses channels, depth and weights, and how to read the plan.
>
> [← Home](index.md)

A search can be *planned*: an optimizer looks at the query, the pipeline and
the corpus, decides how to run it (which channels, how deep, which weights,
what query text the text channels score), and records each choice. The
plan can be printed (`EXPLAIN`), run with actuals attached (`EXPLAIN
ANALYZE`), stored with evidence, and compared by fingerprint.

Planning is opt-in. With no optimizer (the default) a search runs the
pipeline exactly as given; nothing is planned.

```python
hits = await ledger.search("how long are logs kept", 5, as_of=date(2025, 10, 1),
                           optimizer="rule")
plan = await ledger.explain("how long are logs kept", 5, as_of=date(2025, 10, 1),
                            optimizer="rule", analyze=True)
print(plan)
```

```text
Search k=5 as_of=2025-10-01 optimizer=rule fingerprint=1bfec276e7b9 epoch=6
  records 19, in force 15
  query for text channels: 'long are logs kept'
-> Dedupe near=0.9   actual collapsed 0
  -> Fuse RRF k=60 {exact 2, lexical 1, dense 0.5, graph 0.7} tiebreak=evidence
    -> Filter point-in-time, per channel before fusion   actual dropped pushdown 2
      -> Scan   exact    skipped: query names no entity
      -> Scan   lexical  depth k * oversample, filter pushdown, mask, snapshot statistics, query rewritten, actual depth 20, 1 hits, 0.30 ms
      -> Scan   dense    depth k * oversample, filter pushdown, index where, query rewritten, actual depth 20, 4 hits, 5.57 ms
      -> Expand graph    depth k * oversample, filter post, edges valid at as_of, actual depth 20, 0 hits, 0.12 ms
Deepen oversample 4, max_rounds 4, actual rounds 1
Caches: corpus miss, mask miss
Total 8.35 ms
Decisions:
  [rule] skip: exact (the query names no entity)
  [rule] stopwords: text channels score 'long are logs kept' (question words and list markers carry no topic)
  [rule] hashing: dense weight 1 -> 0.5 (the built-in hashing embedder is not a semantic model)
```

(One run on the `examples/quality` ledger; times vary.)

## What a plan never changes

No optimizer changes which records are in force. The point-in-time filter,
scope and overlays are applied the same way under every plan; a plan only
changes depth, channel choice, weights, the query text the text channels
score, caching and *where* the filter runs (inside a channel, or on its
list). Every optimizer is tested for zero temporal violations on the
example golden set.

## Choosing an optimizer

`optimizer=` is accepted by `Ledger.search`, `Ledger.explain`,
`Pipeline.search`, `Pipeline.explain`, `HybridRetriever(...)` and
`evaluate(...)`; `Ledger(store, optimizer=...)` sets a default for one
ledger. It takes a name, an instance, or the path of a tuned profile
(`"profiles/policies.json"`).

| Name | What it does |
|---|---|
| `None` (default) | the pipeline as given; no planning, no plan span |
| `"none"` | the same pipeline, but planned: EXPLAIN, a fingerprint and spans, identical hits |
| `"rule"` | deterministic rewrites, no statistics (below) |
| `"cost"` | rule, plus depth from in-force selectivity, soft latency budgets and learned estimates |
| `"legacy"` | the ranking before 0.2, for comparison (below) |
| `"fast"`, `"balanced"`, `"audit-exact"` | presets (below) |
| `Tuned.load(path)` or `"path.json"` | cost, with settings tuned on a dev split |

A name gives one shared instance per process, so the cost optimizer's
statistics accumulate across searches. Pass your own instance
(`CostOptimizer()`) to keep them apart. Any object with
`plan(query, k, ctx) -> Plan` is an optimizer; build plans with
`recensio.plan.Draft`.

### rule

- The point-in-time filter runs inside every channel that can take it
  (BM25 and exact through the validity mask, dense through the index's
  `where`) and on each channel's list before fusion.
- The exact channel is skipped when the query names no entity.
- Question words and list markers are dropped from the query the text
  channels (lexical, dense) score; see [Question words](#question-words).
  Exact and graph still see the query as written.
- When the dense channel uses the built-in hashing embedder, its fusion
  weight is halved. The hashing embedder is a dependency-free stand-in, not
  a semantic model. Its default weight is unchanged everywhere else.
- Repeated passages are collapsed (`Dedupe`, near 0.9).

### cost

The rule rewrites, plus statistics kept per optimizer (`PlanStats`):

- **in-force selectivity** *s*: records in force / records, from the
  validity mask;
- **milliseconds per unit of depth** per channel, an exponentially weighted
  mean learned from the searches it plans.

Decisions:

- Channels that are filtered *after* they search (graph, or an external
  store that cannot take the filter) are asked `1/s` times deeper, at most
  8x, so a selective date does not cost extra rounds. Each round re-runs
  every channel.
- `CostOptimizer(latency_budget_ms=...)` is a **soft** budget. When the
  estimate is over it, depth comes down first (oversample, one step at a
  time, to 1). A channel is never dropped. A budget that still cannot be met
  is recorded in the plan, not enforced.
- An `External` store whose search takes `where=` gets the filter pushed
  down when *s* is below `pushdown_below` (0.5). Otherwise it is
  post-filtered and asked deeper.

Each scan carries `est_rows` and `est_ms` (once there are statistics). With
`analyze=True`, EXPLAIN prints them next to the actual depth, hits and time.

### legacy

Restores the ranking from before per-channel filtering, for before/after
comparisons:

- the filter runs on the fused list;
- BM25 and the exact channel score every version, using statistics over the
  whole corpus;
- RRF ties break by record id.

Collapsing repeats and windows are not affected.

## Presets

| Preset | Plan |
|---|---|
| `fast` | rule; exact and lexical only (dense only over an external index that filters); no graph; oversample 2, at most 2 rounds; exact repeats only |
| `balanced` | cost; oversample 4; near repeats (0.9) collapsed; with `profile=`, a tuned profile on top |
| `audit-exact` | every channel (exact never skipped); lexical depth = every record, no truncation; deepen until no channel saturates (up to 32 rounds); the pipeline's own weights, never re-weighted; repeats collapsed with every copy listed in `Hit.duplicates`; question words dropped |

Override any setting: `Preset("balanced", oversample=6, budget_ms=20)`,
`Preset("fast", dedupe=None)`, `Preset("balanced", weights={"graph": 0})`.
The settings are `oversample`, `max_rounds`, `rrf_k`, `weights`, `dedupe`
(a threshold, `"exact"` or `None`), `stopwords`, `budget_ms`, `profile` and
`stats`. Overrides are recorded as decisions.

For audits, store the plan with the evidence:

```python
opts = {"as_of": case_date, "optimizer": "audit-exact"}
hits = await ledger.search(q, 5, **opts)
plan = await ledger.explain(q, 5, **opts)
bundle = await attest(hits, ledger, query=q, as_of=case_date, plan=plan, key=key)
```

The bundle's digest covers the plan and each segment's `duplicates`.
Bundles made before these fields existed still verify.

## Question words

`recensio.query.stopwords.QuestionWords` removes question and pronoun words
("can", "how", "what", "I", "you", ...) and parenthesised list markers
("(a)", "(iv)", "(2)") from a query. It keeps everything else as written,
codes included, and leaves the query unchanged if nothing would be left.
"can I fly at night" becomes "fly at night". Without the rewrite, "i"
matches every "(i)" in a regulation.

The rule optimizer and every preset use it. Without a planner, opt in on
any pipeline:

```python
from recensio.query.stopwords import QuestionWords
pipe = hybrid_graph(query_rewrite=QuestionWords())
```

It also drops a standalone "I", so "Category I" loses the "I". Pass
`QuestionWords(words=...)` for another list, or `stopwords=False` to a
preset.

## The plan object

`Plan` is frozen:

- `scans`: one `Scan` per channel (depth, filter stage, index, weight,
  `skipped`, `est_rows`, `est_ms`);
- the fusion settings, dedupe, oversample and `max_rounds`;
- `rewritten` (the text channels' query);
- `as_of`, `scope`, `known_at`, `epoch`, `records` and `in_force`;
- `budget_ms`, `decisions`, `caches` and `analysis`.

`plan.fingerprint` is a hash of every setting that can change results,
leaving out estimates, timings and the query. Two runs with the same
fingerprint ran the same plan. `plan.to_dict()` is JSON, and `str(plan)` is
EXPLAIN. With `analyze=True`, `plan.analysis` holds rounds, per-channel
actuals, what was dropped and collapsed, total time, and the hits
(`plan.hits`). These are the same hits `search` returns.

## Caches

Planned searches reuse the ledger's corpus while nothing changes. The cache
is keyed by `ledger.epoch`, which advances on every write, plus scope and
`known_at`. Validity masks, and with them BM25's snapshot statistics, are
cached by *revision boundary* rather than by date. Every date between two
revisions shares one mask. EXPLAIN lists each cache it used and whether it
hit.

## Tuned profiles

```bash
python -m recensio.eval tune --golden golden.jsonl --pipeline mymod:build --out profile.json
python -m recensio.eval run  --golden test.jsonl   --pipeline mymod:build --optimizer profile.json
```

`tune` splits the golden set into dev and test (70/30, by document, so no
document straddles the split; deterministic). Starting from the cost
optimizer's settings, it runs coordinate ascent over the RRF weights,
`rrf_k`, `oversample` and the dedupe threshold, **on dev only**. The
objective is nDCG@k, with MRR reported alongside. Constraints: zero temporal
violations, and no more repeats than at the start. Dev and test are each
scored once at the end.

The profile is a JSON file holding:

- the settings and the dev/test metrics (default and tuned);
- the split's query ids and a hash of the golden set;
- a fingerprint of the corpus (document keys, segments and validity, not
  generated ids).

`Tuned` warns when used on a different corpus, and `evaluate` refuses to
score a profile on any query from its dev split.

A profile is one global setting. `ProfileSettings.by_intent` is reserved
for per-intent settings (keyed by `QueryParser` intent) and is not used yet.
Small golden sets give small, noisy splits. Check the test metrics in the
profile before trusting it.

## Tracing

`make_plan` runs in a `recensio.plan` span with these attributes:

- `recensio.optimizer`, `recensio.preset`, `recensio.fingerprint`;
- `recensio.profile`, `recensio.decisions` (a count), `recensio.est_ms`;
- the decisions as output.

A planned search's `recensio.search` span carries `recensio.plan.*`
attributes (optimizer, preset, fingerprint, profile, decisions, est_ms).
Each `recensio.channel.*` span carries the scan's depth (`recensio.limit`), `est_rows` and
`est_ms`. An unplanned search has none of these. See
[Tracing](tracing.md).
