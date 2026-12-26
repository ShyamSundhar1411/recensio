# Query understanding

> Turn a question into dates, entities, intent and expansions: rule-based and deterministic, with hooks where a model can help.
>
> [← Home](index.md)

`recensio.query` turns a query into a typed `ParsedQuery`: what it names,
when it asks about, what it wants, how to widen it, and its parts. It is
rule-based and deterministic, with hooks where a model can help.

```python
from recensio.query import Lexicon, PrefixHierarchy, QueryParser, resolve_relative

parser = QueryParser(
    extractor=ledger.extractor,                  # any EntityExtractor
    lexicon=Lexicon().abbreviation("SLA", "service level agreement"),
    hierarchy=[PrefixHierarchy("code", (4, 2))],
)
q = parser.parse("What changed in R7 between Jan 2025 and March 2026?")
q.intent         # "compare_versions"
q.entities       # ["rule:R7"]
q.time[0]        # TimeExpr(kind="range", start=2025-01-01, end=2026-03-31)
q.sub_queries    # R7 as of 2025-01-01, R7 as of 2026-03-31, then a compare step
```

## ParsedQuery

| Field | Meaning |
|---|---|
| `raw`, `text`, `normalised` | as given; NFC with whitespace collapsed; also case-folded |
| `tokens` | the BM25 tokenizer's tokens (codes such as `4100.20` stay whole) |
| `entities` | from the extractor, in order |
| `time` | `TimeExpr`s; `as_of` is the first one that names a date; `latest` is true for "latest", "current", "now" |
| `residual` | the text with time expressions taken out |
| `intent`, `intent_confidence`, `intent_source` | `lookup`, `compare_versions`, `explain` or `search`; `"rules"` or `"classifier"` |
| `expansions` | `Expansion(term, weight, source, of, entity)`, all weighing less than 1 |
| `sub_queries` | `SubQuery(id, text, role, depends_on, as_of, time, entities)` |

`expanded_text(min_weight)` is the query plus each expansion once, for a
text retriever. `weighted_terms()` maps each token to 1.0 (the query's
own) or its best expansion weight, for a retriever that weights terms.

## Time expressions

| Query says | Kind | Resolved to |
|---|---|---|
| "on 31 Jan 2026", "2026-01-31", "31/01/2026", "March 3, 2025" | point | that day |
| "in March 2025", "Q1 2025", "in 2025", "the 2024 version" | range | as_of = the last day |
| "before 1 March 2026", "before March 2026" | before | the day before |
| "until", "by" a date | before | that date |
| "after June 2025", "since 2025", "from 2025" | after | start = the date; no as_of |
| "between Jan 2025 and Mar 2026", "from 2024 to 2025" | range | start and end |
| "latest", "current", "now", "today" | latest | today |
| "yesterday", "last month", "this year", "3 days ago" | point / range | relative to `today` |
| "before the refund policy changed", "before the last change to R7" | before_change | needs the history |

Numeric dates are day-first unless `day_first=False`. A bare year counts
only after a preposition or before "version", so codes such as 2009 are
not years. Pass `today=` for reproducible relative dates.

"Before X changed" resolves either through the `change_dates(document)`
hook, or against a ledger: `await resolve_relative(parsed, ledger,
scope)` finds the document (by id, key, or a unique key or title match)
and uses the effective dates of its published versions after the first:
the day before the latest change for "before", that day for "after".

## Intent

Rules, in order:

1. `compare_versions`: a change or comparison word ("changed",
   "difference", "vs", "amended") with two dates, a version word, an
   "after"/"since" date, or a "before X changed" next to "now";
2. `explain`: "why", "explain", "reason", "what does ... mean";
3. `lookup`: the query names an entity and has at most
   `lookup_max_terms` other content words ("R7", "What is R7?");
4. `search`: everything else.

`classifier(text, parsed) -> (intent, confidence) | None` is consulted
when the rules' confidence is below `classifier_threshold` (0.75).

## Expansions

A `Lexicon` holds abbreviations, synonyms and patterns:

```python
lex = (Lexicon()
       .abbreviation("SLA", "service level agreement")       # both ways, 0.8
       .synonyms("refund", "reimbursement", weight=0.5)
       .pattern(r"\bArt\.? ?(\d+)", "Article {1}"))
Lexicon.from_mapping({"abbreviations": {...}, "synonyms": [[...]], "patterns": [...]})
```

- The query's own words weigh 1.0; every expansion weighs less (0.8 for
  an abbreviation, 0.6 for a synonym, 0.8 for a pattern, by default).
  Weights of 1 or more are refused.
- An abbreviation expands both ways unless `bidirectional=False`.
- Short all-caps abbreviations (up to four letters) match
  case-sensitively, so "it" in running text does not trigger "IT".
- Longer terms win overlaps, and a term already in the query is not
  added.

A `HierarchyExpander` maps an entity to its ancestors with weights:
`PrefixHierarchy("code", (4, 2), decay=0.5)` gives `code:410020` ->
`code:4100` (0.5) -> `code:41` (0.25). Give it `render=` for the text
form added to the query.

## Sub-queries

- A version comparison becomes one step per date (the subject without the
  time and comparison words), then a `compare` step depending on them.
  "Since X" compares the day before X with today.
- "X vs Y", "compare X and Y", "difference between X and Y" become X, Y
  and a compare step.
- Several questions ("?", ";") and clauses joined by "and" or "then" are
  split when the right side asks something of its own (opens with a
  question word or verb, or names different entities). "Gross and net
  weight" stays whole. A clause that refers back ("it", "that rule",
  "then") depends on the one before.

`decomposer(text, parsed) -> list[SubQuery] | None` replaces the rules
when it returns something. No decomposer is shipped.

## Applying it in front of a retriever

```python
from recensio.query import ExpandingRetriever

retriever = ExpandingRetriever(inner, parser, mode="fuse", expansion_weight=0.5)
out = await retriever.search("SLA terms in March 2025", k=5)   # Retrieved(hits, stages)
```

- `mode="fuse"`: search with the query as asked and with the expanded
  query, then fuse the rankings by RRF, the expanded one weighted
  `expansion_weight` (below 1), so expansions never outrank what the
  original words found. Two searches per expanded query. Note what that
  implies: with RRF (k=60) and a weight of 0.5, a hit found only by the
  expanded search scores at most 0.5/61, below the original's 10th hit
  (1/70). When the original search fills k, fuse only reorders its hits;
  it adds new ones only when the original returns fewer than k (a query
  that found little or nothing). Raise the weight, or use `append`, to
  trade precision for recall.
- `mode="append"`: one search with the expansions appended.
- With `use_time=True`, a date in the query sets `as_of` when the caller
  passed none, and is taken out of the text. An explicit `as_of` wins and
  the text is left as asked.

The retriever is not changed; measure the effect with `recensio.eval`
by evaluating the wrapped and the bare retriever on the same golden set.
