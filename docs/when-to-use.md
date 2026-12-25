# When do you need Recensio?

> What two benchmarks show (VersionQA and StreamingQA): when your vector store's own date filter is enough, and when you need a bitemporal ledger such as Recensio.
>
> [← Home](index.md)

Recensio is not the only way to make a RAG pipeline respect dates. If you
store a validity interval on every chunk and filter on it, you already answer
many date questions correctly. This page says where that stops working, using
measured numbers rather than claims.

## The benchmarks

- **VersionQA** (public): questions over legal and software documents that
  changed over time. Retrieval used bge-small embeddings and the top 10
  passages (k=10). Answers were written by three small models (Gemini 3.5
  Flash-Lite, Qwen 3.5 9B and Llama 3.1 8B) and judged by models of other
  families. "Answer accuracy" is pooled over the three answering models.
- **StreamingQA** (an outside public news benchmark by DeepMind): 600
  questions asked at dates in 2020 over 3,000 news articles. Retrieval only,
  with bge-small embeddings, k=10, Recensio 0.2.4.

The setups compared:

- **Plain RAG**: vector search with no date handling.
- **Date filter**: the vector store's own metadata filter on a validity
  interval, the do-it-yourself approach.
- **Recensio, filter mode**: Recensio's point-in-time filter on the same
  retriever.
- **Recensio, keyword fusion**: the filter plus Recensio's exact and BM25
  channels, fused with the dense results.
- **Recensio with tools**: an agent that can also call Recensio's history,
  diff and what-changed tools.
- **Filtered hybrid** (StreamingQA only): a standard BM25 plus vector hybrid
  with the same date filter.

## Some date handling is not optional

On VersionQA, plain RAG with no date handling returned a version that was not
in force in **23%** of software questions when documents had one version, and
in **about 50%** when they had three or more. On StreamingQA, plain RAG put an
article published *after* the question date in the top 10 for **84%** of
questions; **39%** of all results came from the future. Every date-aware
setup, a store date filter or Recensio, returned **0%** on both.

If your documents are revised and your questions are about a date, you need
date handling of some kind. That part does not require Recensio.

## A date filter is enough when...

...your questions are simple "as of a date" lookups: what did this say on a
given day. Here a store's own date filter does about as well as Recensio's
filter mode.

| Rank-1 right document (and version) | Date filter | Recensio, filter mode | Recensio, keyword fusion | Filtered hybrid |
|---|---:|---:|---:|---:|
| VersionQA, legal | 0.78 | 0.80 | 0.71 | not reported |
| VersionQA, software | 0.52 | 0.53 | 0.57 | not reported |
| StreamingQA, news | 0.79 | 0.79 | 0.73 | 0.87 |

Recensio's keyword fusion helped on one of the three datasets (software
documentation) and hurt on two: legal text, where many versions are nearly
identical, and news. On news, a standard filtered BM25 plus vector hybrid did
best of all. For simple date lookups, Recensio's filter mode ranks about the
same as a date filter; both make the results date-correct.

So if every question is "as of date X", your corrections never need to be
told apart from what you knew at the time, and you already keep validity
dates on your chunks, a date filter in your store is a reasonable choice.

If you use Recensio for these lookups, **use filter mode by default**
(`ledger.wrap(retriever, with_ledger=False)`, or a push-down filter with
`filter_for`). Turn on keyword fusion only after measuring it on your own
questions, for example with [Evaluating retrieval](evaluation.md).

## You need Recensio when...

**...you ask what was known at a past time.** A correction recorded later
changes the answer for a date in the past. "What did we know on 1 March about
the rule in force on 1 February?" needs two time axes: when a version is in
force (valid time, `as_of`) and when it was recorded (knowledge time,
`known_at`). A date filter on validity cannot express the second one. On these
questions the date filter returned the not-yet-known correction at rank 1 in
**11 to 18%** of cases; Recensio returned it in **0%**. This matters for
audits, incident reviews and any "was the agent's answer right given what it
had?" question.

**...questions span several versions.** What changed between two dates, how
long a provision was in force, how many times it was amended, when a passage
first or last appeared. A date filter returns one snapshot per query, so the
model has to reconstruct history from separate snapshots. Answer accuracy
(pooled over the three models):

| Multi-version questions | Answer accuracy |
|---|---:|
| Date filter, run once per date | 0.11 |
| Plain RAG | 0.12 |
| Recensio with its tools | 0.38 |

These figures are preliminary: a fairer comparison, giving the other setups
equivalent tools, is being run.

**...you need to show which version an answer relied on.** This is not a
benchmark number but a capability: every Recensio hit carries its version and
validity dates, versions can be pinned, and `attest()` exports a signed
evidence bundle that can be verified later (see [For agents](agents.md)).

## Overall answer accuracy

Over all VersionQA questions, pooled over the three answering models:

| Answer accuracy | Date filter | Recensio | Recensio with tools |
|---|---:|---:|---:|
| Legal | 0.25 | 0.26 | 0.40 |
| Software | 0.48 | 0.54 | 0.57 |

Absolute accuracy is low for small models on this benchmark, on legal text
especially. On legal questions, Recensio's gain over a date filter comes from
the tools (0.26 to 0.40), not from retrieval alone (0.25 to 0.26).

## In short

| Your situation | What to use |
|---|---|
| Documents change, questions ignore dates | Plain RAG may be fine; check how often it returns superseded text |
| Questions ask "as of a date", no late corrections | A date filter in your store, or Recensio's filter mode; about the same |
| Ranking quality for date lookups | Filter mode first; keyword fusion only if it measures better on your data (it helped on 1 of 3 datasets) |
| Corrections arrive late and you must answer "as known at" a time | Recensio (`known_at`) |
| Questions about what changed, when, how often, for how long | Recensio with its history, diff and what-changed tools |
| Answers must be auditable later | Recensio (versions on every hit, pins, evidence bundles) |

Not sure? The [Quickstart](quickstart.md) takes five minutes and puts
Recensio on top of the retriever you already have, so you can compare on your
own questions. [Evaluating retrieval](evaluation.md) measures temporal
correctness on a golden set of your own.
