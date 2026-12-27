# When do you need Recensio?

> What the benchmarks show: when your vector store's own date filter is enough, and when you need a bitemporal ledger such as Recensio.
>
> [← Home](index.md)

Recensio is not the only way to make a RAG pipeline respect dates. If you
store a validity interval on every chunk and filter on it, you already answer
many date questions correctly. This page says where that stops working, using
measured numbers rather than claims.

## The benchmarks

The numbers on this page come from the [benchmarks](benchmarks.md): Recensio v0.2.4 against
plain RAG, a store date filter and an agent with a date-filter tool, on seven temporal datasets,
with retrieval by `BAAI/bge-small-en-v1.5` at k = 10 and answers by Llama 3.1 8B, Qwen 3.5 9B and
Gemini 3.5 Flash-Lite. The benchmark was built and run by Recensio's authors; its page has the
method, intervals, tests and limitations.

The setups compared here:

- **Plain RAG**: vector search with no date handling.
- **Latest-version filter**: keep chunks published by the question's date, newest version per
  document.
- **Store date filter**: the vector store's own metadata filter on each chunk's validity
  interval, given every version's true end date. The do-it-yourself approach, at its best.
- **Recensio filter**: Recensio's point-in-time filter on the same retriever.
- **Agent + date-filter tool** and **Agent + Recensio tools**: a model that chooses its own tool
  calls, with date-filtered search or with Recensio's history, diff and what-changed tools.

## Some date handling is not optional

Plain RAG put a version that was not in force at the question's date at rank 1 for 10.6% to
30.0% of questions, depending on the dataset, and somewhere in the top 10 for 50.6% to 84.0%.
Keeping only the latest published version still left one in the top 10 on six of the seven
datasets (up to 20.5%). The store date filter and the Recensio filter returned 0% on every dataset
they ran on.

If your documents are revised and your questions are about a date, you need date handling of
some kind. That part does not require Recensio.

## A date filter is enough when...

...your questions are simple "as of a date" lookups: what did this say on a given day. Here a
store's own date filter does as well as Recensio's filter.

| Rank-1 right version | Store date filter | Recensio filter |
|---|---:|---:|
| VersionQA-Legal | 79.3% | 80.8% |
| VersionQA-Software | 67.7% | 62.7% |
| StreamingQA | 79.0% | 78.7% |

Answer accuracy tells the same story: on every answer dataset the two are within 1.7 points of each
other, and no difference is significant. Both make the results date-correct.

So if every question is "as of date X", your corrections never need to be told apart from what
you knew at the time, and you already keep correct validity dates on your chunks, a date filter
in your store is a reasonable choice. Keeping those end dates correct as versions arrive is the
part Recensio does for you.

If you use Recensio for these lookups, **use filter mode** (the default since 0.3.0, or a
push-down filter with `filter_for`). Turn on keyword fusion only after measuring it on your own
questions, for example with [Evaluating retrieval](evaluation.md).

## You need Recensio when...

**...you ask what was known at a past time.** A correction recorded later changes the answer for
a date in the past. "What did we know on 1 March about the rule in force on 1 February?" needs
two time axes: when a version is in force (valid time, `as_of`) and when it was recorded
(knowledge time, `known_at`). A filter on validity alone cannot express the second one. This is
a capability, not a ranking win: on the benchmark's known-at probe, a store date filter over
hybrid search ranked the right version first more often (88.3%) than Recensio's filter (79.6%).
This matters for audits, incident reviews and any "was the agent's answer right given what it
had?" question.

**...questions span several versions.** What changed between two dates, how long a provision was
in force, how many times it was amended, when a passage first or last appeared. A date filter
returns one snapshot per query, so the model has to reconstruct history from separate snapshots.
On the temporal-complex questions (answer accuracy, pooled over the three models):

| Multi-version questions | Answer accuracy |
|---|---:|
| Plain RAG | 11.7% |
| Store date filter | 11.3% |
| Agent + date-filter tool | 25.7% |
| Agent + Recensio tools | 34.0% |

The agent with Recensio tools is significantly ahead of the agent with a date-filter tool here
(p = 0.004), and on multi-document questions too (33.5% against 27.7%).

**...you need to show which version an answer relied on.** This is not a
benchmark number but a capability: every Recensio hit carries its version and
validity dates, versions can be pinned, and `attest()` exports a signed
evidence bundle that can be verified later (see [For agents](agents.md)).

## Overall answer accuracy

On VersionQA, pooled over the three answering models:

| Answer accuracy | Store date filter | Recensio filter | Agent + date-filter tool | Agent + Recensio tools |
|---|---:|---:|---:|---:|
| Legal | 24.2% | 24.7% | 42.6% | 39.5% |
| Software | 47.3% | 47.2% | 52.3% | 59.9% |

Absolute accuracy is low for small models on this benchmark, on legal text especially. The gain
over a date filter comes from tools, not retrieval alone. On software documentation the agent
with Recensio tools is significantly ahead of the agent with a date-filter tool; on legal text the
date-filter agent is ahead, but not significantly.

## In short

| Your situation | What to use |
|---|---|
| Documents change, questions ignore dates | Plain RAG may be fine; check how often it returns superseded text |
| Questions ask "as of a date", no late corrections | A date filter in your store, or Recensio's filter mode; about the same |
| Ranking quality for date lookups | Filter mode first; keyword fusion only if it measures better on your data |
| Corrections arrive late and you must answer "as known at" a time | Recensio (`known_at`) |
| Questions about what changed, when, how often, for how long | Recensio with its history, diff and what-changed tools |
| Answers must be auditable later | Recensio (versions on every hit, pins, evidence bundles) |

Not sure? The [Quickstart](quickstart.md) takes five minutes and puts
Recensio on top of the retriever you already have, so you can compare on your
own questions. [Evaluating retrieval](evaluation.md) measures temporal
correctness on a golden set of your own.
