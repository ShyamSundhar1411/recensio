# Benchmarks

> Does Recensio keep superseded text away from the model, and do answers get better? Seven temporal datasets, three answering models, two judges, every number with its interval and test.
>
> [← Home](index.md)

**Disclosure.** Recensio's authors built both Recensio and this benchmark harness, chose the
datasets and systems, and ran every experiment. Treat the results as a vendor benchmark: the
method, sample sizes and limitations are below so you can judge them, and
[Evaluating retrieval](evaluation.md) measures the same things on your own data.

<!-- benchmark:summary -->

<!-- bench:summary -->

- **0.0% stale passages with the Recensio filter**, at rank 1 and in the top 10, on all 7 datasets; plain RAG ranks one first on 10.6% to 30.0% of questions.
- **+15.3 to +22.3 points** of answer accuracy for Agent + Recensio tools over plain RAG, on all 6 answer datasets (paired permutation test, each p < 0.001).
- **Against an agent with a date-filter tool:** significantly better on VersionQA-Software (+7.1), Temporal-complex (+8.3), Multi-doc (+5.7); no significant difference on VersionQA-Legal (−3.4), StreamingQA (+2.7), Vague time (−2.7).
- **The filter alone** is within 1.7 points of a store date filter given true end dates on every answer dataset; no difference is significant.

<!-- /bench:summary -->

## Explore the results

Choose a metric, compare by dataset, by answering model or head-to-head, switch between a line
chart, grouped bars, a dot plot with 95% intervals and a heatmap, and click a system in the legend
to hide it. Hover or tab to any mark for its value, interval and sample size; the table button
shows the same numbers as a table. The sections below open the explorer at each claim.

<!-- benchmark:explorer -->

**Setup.** Recensio v0.2.4 (commit 369ac7c) for the main matrix, run on 25 and 26 December 2026;
the 0.3.1 query parser for the held-out date-parsing figure, run on 27 December 2026. Embeddings
`BAAI/bge-small-en-v1.5`, top k = 10. Answers by Llama 3.1 8B, Qwen 3.5 9B and Gemini 3.5
Flash-Lite, the same seeded 100 questions per dataset and model. Details under
[Method](#method).

## Stale passages disappear

With the Recensio filter, no question on any of the seven datasets gets a passage that was not in
force at its date, at rank 1 or anywhere in the top 10; plain dense retrieval puts one first on
10.6% to 30.0% of questions.

<!-- benchmark:stale -->

## Recensio tools lift answers well above plain RAG

An agent with Recensio's tools answers 15.3 to 22.3 points more questions correctly than plain RAG
on every answer dataset, with the same retriever, questions and models.

<!-- benchmark:lift -->

## Head-to-head with an agent that has a date-filter tool

The strongest baseline is an agent that can filter the store by date and choose its own calls.
Against it, the agent with Recensio tools is significantly better on three datasets, not
significantly different on StreamingQA, and behind on VersionQA-Legal and vague time by margins
that are not significant.

<!-- benchmark:head-to-head -->

## The filter alone matches a store date filter

Used as a plain filter, Recensio answers as well as the vector store's own date filter given every
version's true end date: the paired differences are within 1.7 points on all six answer datasets
and none is significant (smallest p = 0.14). The gain over that baseline comes from the tools, not the
filter.

<!-- benchmark:filter -->

## Consistent across model families

Every answering model does better with Recensio tools than with plain RAG, on all six datasets.
Against the agent with a date-filter tool the picture depends on the model: the Recensio agent
is ahead on 3 of 6 datasets with Llama 3.1 8B, on 4 with Qwen 3.5 9B (level on one) and on 5
with Gemini 3.5 Flash-Lite.

<!-- benchmark:models -->

### Accuracy across datasets, per model

One line per answering model for the system you choose. The lines run nearly parallel: the models
agree on which datasets are hard, and the Recensio agent's lead over plain RAG holds for each.

<!-- benchmark:profile -->

## The date-parser fixes generalise

Recensio 0.3.1 reads more vague time phrases ("ten years ago", "before the last amendment") as
the right date. On 322 held-out phrasings, written before the fixes and run once, it places the
date inside the right version for 42.5% of questions, against 32.9% for a standard date parser
(p = 0.001) and 25.2% for 0.2.4. Most held-out phrasings are still missed. The development set,
which the fixes were written against, reaches 100% and is shown for reference only. By question
type, the significant gains are on vague calendar phrases, "before the last change" and phrases
relative to an event; on "years ago" 0.3.1 trails the standard parser (6.5% against 43.5%), and
"first version" and "n-th previous" are still missed.

<!-- benchmark:parser -->

## The judges agree

Two judges from other model families label every free-text answer. They agree on 89.7% of 10,545
labelled answers (Cohen's kappa 0.819), and most of their disagreements are between partial and
one of the other two labels.

<!-- benchmark:judges -->

## Stale context as versions accumulate

A separate sweep keeps only the first N versions of every document and asks the same questions
again, so superseded versions pile up while the questions stay fixed. On VersionQA-Software, plain
RAG puts a not-in-force passage first on 20.6% of those questions with one version per document
and on 25.4% with eight, and its top 10 holds one for 77.8% of them with one version and 86.5%
from two on; the store date filter and
the Recensio filter stay at 0% at every N. This sweep ran at Recensio 0.2.3, before the main
matrix.

<!-- benchmark:density -->

## Latency as the corpus grows

From the [performance benchmark](performance.md): with pushdown, a search costs what the store's
own filtered query costs, plus 2 to 4 ms; post-filtering stays near 3 ms at every size but can
let near-identical superseded copies crowd out the version in force.

<!-- benchmark:latency -->

## All systems, as tables

Every retrieval cell, and the accuracy of every system on every answer dataset, pooled over the
three models, with 95% bootstrap intervals. Known-at-probe has no gold answers, so it is measured
on retrieval only.

<!-- benchmark:answers -->

## Method

- **Systems.** All systems use the same embedding model and k.
  - *Plain RAG*: dense search over a Chroma collection that holds every version's chunks, with no
    notion of time.
  - *Hybrid RAG*: BM25 plus the same dense search, fused by reciprocal rank (k = 60).
  - *Latest-version filter*: each chunk carries only the date its version was published; the
    filter keeps chunks published on or before the question's date, then each document keeps only
    its newest version among the candidates. A common do-it-yourself approach.
  - *Store date filter*: the vector store's own metadata filter (a Chroma `where` clause) on each
    chunk's validity interval, given every version's true end date. An oracle: a real pipeline has
    to work out and maintain those end dates.
  - *Recensio filter*: the same retriever wrapped by Recensio, dropping hits not in force at the
    question's date (`with_ledger=False`).
  - *Agent + date-filter tool*: the store date filter's retrieval, then a tool-calling loop in
    which the model chooses its own calls to date-filtered search over the store and its version
    records.
  - *Agent + Recensio tools*: Recensio's default retrieval (the filter plus its exact and BM25
    channels, fused), then the same loop with Recensio's tools (search as of a date, history,
    diff, what changed). Both agents get the same system prompt and call limit.
  - The latest-version filter and the filtered hybrid baselines use a separate index with a copy
    of every version's chunks; the other systems share one collection.
- **Answer prompts.** Each hit is expanded to a window of neighbouring text from one version, with
  the same token budget per question for every system.
- **Grading.** VersionQA-Legal, VersionQA-Software and StreamingQA are graded by an LLM judge,
  strictly: correct scores 1, partial and wrong score 0. Temporal-complex, vague time and multi-doc have gold answers
  computed from the corpus and are graded by programs. A second judge labels every answer to
  measure agreement; no model judges answers from its own family (table below). The two judges agree on 89.7% of 10,545 labelled answers (Cohen's kappa 0.819; 0.771 averaged
  over the 18 dataset and answerer cells), and on 92.9% of the 5,218 answers in the three
  judge-scored datasets (kappa 0.875).
- **Statistics.** One run per cell. 95% intervals by seeded bootstrap (2,000 draws). Differences
  between systems are paired on the same questions and tested with a seeded sign-flip permutation
  test (10,000 draws, two-sided); only p < 0.05 is called significant. No correction for multiple
  comparisons. Date-parsing shares use Wilson intervals and McNemar's test.
- **Failures count.** A malformed tool call that the provider rejects is scored as wrong. 16 of
  the 10,800 answers could not be scored and are left out. One answer whose judge returned no
  label is scored as wrong.
- **Compute.** Retrieval and embedding ran locally on one Apple M5 machine (10 cores, 16 GB).
  Answers and judgements were served by hosted APIs through OpenRouter; answering cost about
  $4.67 in API fees (judging not included).

### Judges

<!-- benchmark:judge-table -->

<!-- bench:judge-table -->

| Answers by | Judge 1 (scores) | Judge 2 (agreement check) |
|---|---|---|
| Llama 3.1 8B | Gemini 3.5 Flash-Lite | Qwen 3.5 9B |
| Qwen 3.5 9B | Gemini 3.5 Flash-Lite | Llama 3.3 70B |
| Gemini 3.5 Flash-Lite | Llama 3.3 70B | Qwen 3.5 9B |

<!-- /bench:judge-table -->

### Datasets

<!-- benchmark:datasets -->

<!-- bench:datasets -->

| Dataset | What it tests | Questions (retrieval) | Answers graded by |
|---|---|---:|---|
| VersionQA-Legal | UK legislation, point-in-time versions with real dates (public VersionQA release) | 435 | an LLM judge; a second checks it |
| VersionQA-Software | versioned software documentation; versions in release order on surrogate dates (public VersionQA release) | 694 | an LLM judge; a second checks it |
| StreamingQA | news articles, questions asked at dates in 2020 (DeepMind StreamingQA, a seeded subset) | 600 | an LLM judge; a second checks it |
| Known-at-probe | retroactive amendments where the record changed after the date it is about; built from VersionQA-Legal | 206 | retrieval only |
| Temporal-complex | questions a single date filter cannot answer (spans over versions, durations, changes); built from VersionQA-Legal | 320 | program |
| Vague time | vague and relative time phrases resolved from a stated today; built from VersionQA-Legal | 322 | program |
| Multi-doc | questions about 2 to 16 documents at once; built from VersionQA-Legal | 200 | program, partial credit |

<!-- /bench:datasets -->

The derived datasets are generated by seeded programs from the stored legal versions; nothing in
them is written by hand. Answers use the same seeded 100 questions per dataset.

## Limitations

- **Built and run by the authors.** See the disclosure above. The harness is not public yet, so
  the runs cannot be repeated outside the project today.
- **One run per cell.** Intervals cover question sampling, not run-to-run variation of the models.
- **Known-at-probe.** A store date filter over hybrid search puts the right version first more
  often: 88.3% against 77.7% for hybrid search with the Recensio filter and 79.6% for the dense
  Recensio filter.
- **Vague time.** In v0.2.4, used for every answer figure here, Recensio's date parser trails a
  standard one: the date it reads from a vague phrase falls inside the right version 29.8% of the
  time against 37.3% (p = 0.001, 322 questions). The 0.3.1 parser was developed on those phrasings
  and resolves all of them; on 322 held-out phrasings, written before the fixes and run once, it
  reaches 42.5% against 32.9% for the standard parser (p = 0.001) and 25.2% for v0.2.4. The
  answer figures have not been re-run with 0.3.1.
- **Agents on Legal and vague time.** The agent with Recensio tools trails the agent with a
  date-filter tool on VersionQA-Legal (39.5% against 42.6%) and vague time (32.3% against 35.0%).
  Neither gap is significant.
- **Multi-doc is hard for everyone.** The best system answers 33.5% of multi-doc questions; plain
  RAG answers 15.3%.
- **Software dates are surrogates.** VersionQA-Software has version labels, not dates; versions
  are placed in release order one week apart, so only their order means anything.
- **Scope.** One embedding model, k = 10, small open answerers plus one hosted model. Larger
  models, other retrievers and other corpora may move the numbers.

## Reproduce

The site's numbers are generated, not typed: `website/scripts/benchmarks.mjs` reads the
benchmark's result tables and writes `website/lib/benchmarks.json`, which every chart and tile
reads, and the full tables at the end of this page's
[Markdown source](https://github.com/ShyamSundhar1411/recensio/blob/master/docs/benchmarks.md#full-tables). A verification script in the benchmark recomputes every
number shown here from the stored per-question rows and fails on any mismatch. To measure
temporal correctness on your own corpus and questions, use [Evaluating retrieval](evaluation.md).

<!-- bench:full -->

## Full tables

Accuracy in percent [95% interval], pooled over the three models. \* differs from the store date
filter at p < 0.05; † differs from the agent with a date-filter tool at p < 0.05.

<!-- bench:pooled -->

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 17.3\* [13.0, 21.7] | 40.0\* [34.7, 45.3] | 73.0 [68.0, 78.0] | 11.7 [8.0, 15.3] | 13.7 [10.0, 17.7] | 15.3 [12.1, 19.0] |
| Latest-version filter | 26.6 [21.5, 31.6] | 53.3\* [47.7, 59.0] | 76.3 [71.3, 81.0] | 12.7 [9.0, 16.3] | 12.3 [8.7, 16.0] | 16.3 [13.0, 19.8] |
| Store date filter | 24.2 [19.5, 29.0] | 47.3 [41.7, 52.7] | 76.0 [71.0, 80.7] | 11.3 [8.0, 15.0] | 13.0 [9.3, 17.0] | 15.2 [12.1, 18.7] |
| Recensio filter | 24.7 [20.0, 29.7] | 47.2 [41.5, 52.5] | 74.9 [69.9, 79.6] | 10.3 [7.0, 13.7] | 11.3 [8.0, 15.0] | 16.6 [13.3, 20.3] |
| Agent + date-filter tool | 42.6\* [36.9, 48.3] | 52.3\* [46.6, 58.1] | 85.6\* [81.5, 89.3] | 25.7\* [20.3, 30.7] | 35.0\* [29.7, 40.3] | 27.7\* [24.1, 31.6] |
| Agent + Recensio tools | 39.5\* [34.1, 45.2] | 59.9\*† [54.2, 65.2] | 88.3\* [84.3, 91.7] | 34.0\*† [28.7, 39.3] | 32.3\* [27.3, 38.0] | 33.5\*† [29.3, 37.4] |

<!-- /bench:pooled -->

Retrieval: rank-1 right version / rank-1 not in force / any top-10 hit not in force, in percent.
The store date filter was not run on known-at-probe.

<!-- bench:retrieval -->

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Known-at-probe | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|---:|
| Plain RAG | 76.3 / 10.6 / 50.6 | 51.7 / 27.8 / 73.3 | 75.2 / 11.5 / 84.0 | 68.0 / 16.0 / 60.7 | 67.5 / 15.3 / 58.8 | 51.9 / 17.1 / 59.9 | 25.0 / 30.0 / 66.5 |
| Latest-version filter | 69.3 / 0.7 / 14.3 | 59.5 / 0.0 / 12.4 | 80.3 / 0.0 / 0.0 | 85.0 / 0.0 / 3.9 | 70.6 / 1.3 / 12.2 | 10.6 / 0.6 / 15.5 | 23.5 / 3.0 / 20.5 |
| Store date filter | 79.3 / 0.0 / 0.0 | 67.7 / 0.0 / 0.0 | 79.0 / 0.0 / 0.0 | – | 71.9 / 0.0 / 0.0 | 51.6 / 0.0 / 0.0 | 22.5 / 0.0 / 0.0 |
| Recensio filter | 80.8 / 0.0 / 0.0 | 62.7 / 0.0 / 0.0 | 78.7 / 0.0 / 0.0 | 79.6 / 0.0 / 0.0 | 72.2 / 0.0 / 0.0 | 51.6 / 0.0 / 0.0 | 22.5 / 0.0 / 0.0 |
| Hybrid RAG | 73.8 / 9.9 / 54.0 | 59.4 / 35.6 / 93.1 | 81.8 / 8.2 / 84.0 | 62.1 / 17.0 / 68.4 | 74.7 / 17.8 / 66.3 | 62.7 / 26.4 / 78.3 | 37.5 / 29.5 / 80.0 |
| Hybrid + latest-version filter | 70.5 / 0.0 / 19.4 | 63.0 / 1.2 / 18.0 | 87.0 / 0.0 / 0.0 | 85.0 / 0.0 / 5.3 | 76.6 / 0.9 / 17.8 | 10.2 / 0.0 / 11.8 | 47.5 / 7.0 / 29.5 |
| Hybrid + store date filter | 70.3 / 0.0 / 0.0 | 63.4 / 0.0 / 0.0 | 87.0 / 0.0 / 0.0 | 88.3 / 0.0 / 0.0 | 80.0 / 0.0 / 0.0 | 10.2 / 0.0 / 0.0 | 38.0 / 0.0 / 0.0 |
| Hybrid + Recensio filter | 80.0 / 0.0 / 0.0 | 69.7 / 0.0 / 0.0 | 86.0 / 0.0 / 0.0 | 77.7 / 0.0 / 0.0 | 79.7 / 0.0 / 0.0 | 56.2 / 0.0 / 0.0 | 31.5 / 0.0 / 0.0 |
| Hybrid + Recensio fusion | 79.3 / 0.0 / 0.0 | 67.6 / 0.0 / 0.0 | 74.0 / 0.0 / 0.0 | 73.8 / 0.0 / 0.0 | 76.6 / 0.0 / 0.0 | 58.1 / 0.0 / 0.0 | 52.5 / 0.0 / 0.0 |

<!-- /bench:retrieval -->

### Per model

Accuracy in percent. A number in brackets is the count of scored answers, when fewer than 100.

<!-- bench:models -->

### Llama 3.1 8B

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 11.0 | 37.0 | 52.0 | 9.0 | 3.0 | 28.7 |
| Latest-version filter | 20.2 (99) | 52.0 | 53.0 | 11.0 | 8.0 | 27.1 |
| Store date filter | 19.0 | 45.0 | 54.0 | 10.0 | 9.0 | 26.6 |
| Recensio filter | 20.0 | 42.0 | 55.0 | 8.0 | 8.0 | 30.2 |
| Agent + date-filter tool | 33.3 (99) | 47.0 | 79.6 (98) | 19.0 | 36.0 | 39.3 |
| Agent + Recensio tools | 29.0 | 50.5 (99) | 77.0 | 21.0 | 32.0 | 42.6 |

### Qwen 3.5 9B

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 22.0 | 48.0 | 86.0 | 15.0 | 24.0 | 15.8 |
| Latest-version filter | 31.6 (98) | 61.0 | 90.0 | 18.0 | 23.0 | 19.7 |
| Store date filter | 27.8 (97) | 54.0 | 89.0 | 16.0 | 22.0 | 17.3 |
| Recensio filter | 29.0 | 55.6 (99) | 86.9 (99) | 15.0 | 20.0 | 17.5 |
| Agent + date-filter tool | 50.5 (99) | 56.1 (98) | 90.0 | 28.0 | 35.0 | 25.0 |
| Agent + Recensio tools | 41.4 (99) | 61.0 | 94.0 | 37.0 | 35.0 | 30.5 |

### Gemini 3.5 Flash-Lite

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 19.0 | 35.0 | 81.0 | 11.0 | 14.0 | 1.5 |
| Latest-version filter | 28.0 | 47.0 | 86.0 | 9.0 | 6.0 | 2.2 |
| Store date filter | 26.0 | 43.0 | 85.0 | 8.0 | 8.0 | 1.7 |
| Recensio filter | 25.0 | 44.0 | 83.0 | 8.0 | 6.0 | 2.2 |
| Agent + date-filter tool | 44.0 | 54.0 | 87.0 | 30.0 | 34.0 | 18.9 |
| Agent + Recensio tools | 48.0 | 68.0 | 94.0 | 44.0 | 30.0 | 27.3 |

<!-- /bench:models -->

<!-- /bench:full -->
