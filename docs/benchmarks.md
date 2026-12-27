# Benchmarks

> How often retrieval hands a model a passage that was no longer in force, and how often the answer is right, across seven temporal datasets and three answering models.
>
> [← Home](index.md)

Recensio v0.2.4 was measured against plain dense retrieval and hand-written date filters on
seven datasets. Two results stand out:

- **No stale passage reaches the model.** With the Recensio filter, 0% of first hits and 0% of
  top-10 lists contain a version that was not in force at the question's date, on every dataset.
  Plain RAG puts an out-of-force version first on 10.6% (VersionQA-Legal) to 30.0% (multi-doc)
  of questions.
- **An agent with Recensio tools answers best on most sets.** Pooled over three answerers it
  scores 39.5% on VersionQA-Legal against 17.3% for plain RAG, and 59.9% on VersionQA-Software
  against 40.0%. It beats the agent with a date-filter tool significantly (p < 0.05) on
  VersionQA-Software, temporal-complex and multi-doc.

Used as a plain filter, Recensio matches a hand-written date filter given the true end dates: the
differences in answer accuracy are not significant on any dataset. The gain over that baseline
comes from letting the model ask questions about time.

## Answer accuracy

Accuracy pooled over Llama 3.1 8B, Qwen 3.5 9B and Gemini 3.5 Flash-Lite, with 95% bootstrap
intervals. Known-at-probe has no gold answers, so it is measured on retrieval only.

<!-- benchmark:answers -->

\* differs from the hand-written date filter at p < 0.05; † differs from the agent with a
date-filter tool at p < 0.05 (paired permutation tests). Cells: accuracy in percent [95% interval].

<!-- bench:pooled -->

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 17.3\* [13.0, 21.7] | 40.0\* [34.7, 45.3] | 73.0 [68.0, 78.0] | 11.7 [8.0, 15.3] | 13.7 [10.0, 17.7] | 15.3 [12.0, 19.0] |
| Latest-version filter | 26.6 [21.6, 31.6] | 53.3\* [47.7, 59.0] | 76.3 [71.3, 81.0] | 12.7 [9.0, 16.3] | 12.3 [8.7, 16.0] | 16.3 [13.0, 19.8] |
| Hand-written date filter | 24.2 [19.5, 29.0] | 47.3 [41.7, 52.7] | 76.0 [71.0, 80.7] | 11.3 [8.0, 15.0] | 13.0 [9.3, 17.0] | 15.2 [12.1, 18.7] |
| Recensio filter | 24.7 [20.0, 29.7] | 47.2 [41.5, 52.5] | 74.9 [69.9, 79.6] | 10.3 [7.0, 13.7] | 11.3 [8.0, 15.0] | 16.6 [13.3, 20.3] |
| Agent + date-filter tool | 42.6\* [36.9, 48.3] | 52.3\* [46.6, 58.1] | 85.6\* [81.5, 89.3] | 25.7\* [20.3, 30.7] | 35.0\* [29.7, 40.3] | 27.7\* [24.1, 31.6] |
| Agent + Recensio tools | 39.5\* [34.1, 45.1] | 59.9\*† [54.2, 65.2] | 88.3\* [84.3, 91.7] | 34.0\*† [28.7, 39.3] | 32.3\* [27.3, 38.0] | 33.5\*† [29.3, 37.5] |

<!-- /bench:pooled -->

## Retrieval

The share of top-10 lists that contain at least one version not in force at the question's date.
Lower is better; 0 means the model never sees a stale passage.

<!-- benchmark:retrieval -->

Each cell: rank-1 correct version / rank-1 not in force / any top-10 hit not in force, in percent.
The hand-written date filter has no end dates to use on known-at-probe.

<!-- bench:retrieval -->

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Known-at-probe | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|---:|
| Plain RAG | 76.3 / 10.6 / 50.6 | 51.7 / 27.8 / 73.3 | 75.2 / 11.5 / 84.0 | 68.0 / 16.0 / 60.7 | 67.5 / 15.3 / 58.8 | 51.9 / 17.1 / 59.9 | 25.0 / 30.0 / 66.5 |
| Latest-version filter | 69.3 / 0.7 / 14.3 | 59.5 / 0.0 / 12.4 | 80.3 / 0.0 / 0.0 | 85.0 / 0.0 / 3.9 | 70.6 / 1.3 / 12.2 | 10.6 / 0.6 / 15.5 | 23.5 / 3.0 / 20.5 |
| Hand-written date filter | 79.3 / 0.0 / 0.0 | 67.7 / 0.0 / 0.0 | 79.0 / 0.0 / 0.0 | – | 71.9 / 0.0 / 0.0 | 51.5 / 0.0 / 0.0 | 22.5 / 0.0 / 0.0 |
| Recensio filter | 80.8 / 0.0 / 0.0 | 62.7 / 0.0 / 0.0 | 78.7 / 0.0 / 0.0 | 79.6 / 0.0 / 0.0 | 72.2 / 0.0 / 0.0 | 51.5 / 0.0 / 0.0 | 22.5 / 0.0 / 0.0 |
| Hybrid RAG | 73.8 / 9.9 / 54.0 | 59.4 / 35.6 / 93.1 | 81.8 / 8.2 / 84.0 | 62.1 / 17.0 / 68.5 | 74.7 / 17.8 / 66.3 | 62.7 / 26.4 / 78.3 | 37.5 / 29.5 / 80.0 |
| Hybrid + latest-version filter | 70.5 / 0.0 / 19.4 | 63.0 / 1.1 / 18.0 | 87.0 / 0.0 / 0.0 | 85.0 / 0.0 / 5.3 | 76.6 / 0.9 / 17.8 | 10.3 / 0.0 / 11.8 | 47.5 / 7.0 / 29.5 |
| Hybrid + hand-written date filter | 70.3 / 0.0 / 0.0 | 63.4 / 0.0 / 0.0 | 87.0 / 0.0 / 0.0 | 88.3 / 0.0 / 0.0 | 80.0 / 0.0 / 0.0 | 10.3 / 0.0 / 0.0 | 38.0 / 0.0 / 0.0 |
| Hybrid + Recensio filter | 80.0 / 0.0 / 0.0 | 69.7 / 0.0 / 0.0 | 86.0 / 0.0 / 0.0 | 77.7 / 0.0 / 0.0 | 79.7 / 0.0 / 0.0 | 56.2 / 0.0 / 0.0 | 31.5 / 0.0 / 0.0 |
| Hybrid + Recensio fusion | 79.3 / 0.0 / 0.0 | 67.6 / 0.0 / 0.0 | 74.0 / 0.0 / 0.0 | 73.8 / 0.0 / 0.0 | 76.6 / 0.0 / 0.0 | 58.1 / 0.0 / 0.0 | 52.5 / 0.0 / 0.0 |

<!-- /bench:retrieval -->

## Per model

Accuracy in percent. A number in brackets is the count of scored answers, when fewer than 100.

<!-- bench:models -->

### Llama 3.1 8B

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 11.0 | 37.0 | 52.0 | 9.0 | 3.0 | 28.7 |
| Latest-version filter | 20.2 (99) | 52.0 | 53.0 | 11.0 | 8.0 | 27.1 |
| Hand-written date filter | 19.0 | 45.0 | 54.0 | 10.0 | 9.0 | 26.6 |
| Recensio filter | 20.0 | 42.0 | 55.0 | 8.0 | 8.0 | 30.2 |
| Agent + date-filter tool | 33.3 (99) | 47.0 | 79.6 (98) | 19.0 | 36.0 | 39.3 |
| Agent + Recensio tools | 29.0 | 50.5 (99) | 77.0 | 21.0 | 32.0 | 42.6 |

### Qwen 3.5 9B

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 22.0 | 48.0 | 86.0 | 15.0 | 24.0 | 15.8 |
| Latest-version filter | 31.6 (98) | 61.0 | 90.0 | 18.0 | 23.0 | 19.7 |
| Hand-written date filter | 27.8 (97) | 54.0 | 89.0 | 16.0 | 22.0 | 17.3 |
| Recensio filter | 29.0 | 55.6 (99) | 86.9 (99) | 15.0 | 20.0 | 17.5 |
| Agent + date-filter tool | 50.5 (99) | 56.1 (98) | 90.0 | 28.0 | 35.0 | 25.0 |
| Agent + Recensio tools | 41.4 (99) | 61.0 | 94.0 | 37.0 | 35.0 | 30.5 |

### Gemini 3.5 Flash-Lite

| System | VersionQA-Legal | VersionQA-Software | StreamingQA | Temporal-complex | Vague time | Multi-doc |
|---|---:|---:|---:|---:|---:|---:|
| Plain RAG | 19.0 | 35.0 | 81.0 | 11.0 | 14.0 | 1.5 |
| Latest-version filter | 28.0 | 47.0 | 86.0 | 9.0 | 6.0 | 2.2 |
| Hand-written date filter | 26.0 | 43.0 | 85.0 | 8.0 | 8.0 | 1.7 |
| Recensio filter | 25.0 | 44.0 | 83.0 | 8.0 | 6.0 | 2.2 |
| Agent + date-filter tool | 44.0 | 54.0 | 87.0 | 30.0 | 34.0 | 18.9 |
| Agent + Recensio tools | 48.0 | 68.0 | 94.0 | 44.0 | 30.0 | 27.3 |

<!-- /bench:models -->

## Method

- **Retrieval.** Recensio v0.2.4, embeddings `BAAI/bge-small-en-v1.5`, k = 10, the same index for
  every system.
- **Systems.** *Plain RAG* has no notion of time. *Latest-version filter* keeps the newest
  published version of each document. *Hand-written date filter* filters the store with the true
  end dates of every version (an oracle). *Recensio filter* resolves each question as of its date.
  The two agents answer with tools and choose their own calls: one gets a date-filtered store, the
  other Recensio's tools. The *Hybrid* rows repeat the retrieval systems over BM25 plus dense
  search.
- **Datasets.** VersionQA-Legal (UK legislation versions), VersionQA-Software (versioned software
  docs), StreamingQA (news over time), known-at-probe (what was known at an earlier moment;
  retrieval only), temporal-complex, vague time (vague and relative time phrases) and multi-doc
  (questions across several documents).
- **Answerers.** Llama 3.1 8B, Qwen 3.5 9B and Gemini 3.5 Flash-Lite, each given the same seeded
  100 questions per dataset.
- **Grading.** Free-text answers are graded by two judges from other model families; no model
  judges its own family. They agree on 89.7% of 10,545 pairs (Cohen's kappa 0.771).
  Temporal-complex, vague time and multi-doc are graded by programs.
- **Statistics.** 95% confidence intervals by bootstrap; paired permutation tests between systems
  on the same questions. Only differences with p < 0.05 are called significant.
- **Failures count.** A malformed tool call that the provider rejects is scored as wrong. 16 of
  the 10,800 answers could not be scored and are left out.

## Limitations

- **Known-at-probe.** A hand-written hybrid filter puts the right version first more often:
  88.3% against 77.7% for hybrid search with the Recensio filter and 79.6% for the dense Recensio
  filter.
- **Vague time.** Recensio's date parser trails a standard one: the date it reads from a vague
  phrase falls inside the right version 29.8% of the time against 37.3% (p = 0.001, 322
  questions). A fix is coming.
- **Agents on Legal and vague time.** The agent with Recensio tools trails the agent with a
  date-filter tool on VersionQA-Legal (39.5% against 42.6%) and vague time (32.3% against 35.0%).
  Neither gap is significant.
- **Multi-doc is hard for everyone.** The best system answers 33.5% of multi-doc questions; plain
  RAG answers 15.3%.
- **Scope.** One embedding model, k = 10 and small open answerers plus one hosted model. Larger
  models and other retrievers may move the numbers.
