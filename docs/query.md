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
| `today` | the parser's `today`, if it was given one (`resolve_relative` uses it; new in 0.3.1) |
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
| "in early 2011", "mid-2011", "late 2012" | range | January-April, May-August, September-December |
| "in the spring of 2015", "summer 2015", "autumn 2015", "winter 2015" | range | March-May, June-August, September-November, December 2015-February 2016 |
| "at the start of 2011", "the beginning of 2011", "the middle of 2011", "the end of 2010" | range | January, May-August, December |
| "the 2010s", "the early 1990s", "the mid-2010s", "the late 2000s" | range | the decade; its years 0-3, 4-6, 7-9 |
| "before 1 March 2026", "before March 2026" | before | the day before |
| "until", "by" a date | before | that date |
| "after June 2025", "since 2025", "from 2025" | after | start = the date; no as_of |
| "between Jan 2025 and Mar 2026", "from 2024 to 2025", "between early 2011 and late 2012" | range | start and end |
| "latest", "current", "now", "today", "at present" | latest | today |
| "yesterday", "last month", "this year" | point / range | relative to `today` |
| "3 days ago", "thirteen years ago", "five years back", "a decade ago", "six months ago" | point | `today` moved back in calendar terms |
| "before the refund policy changed", "before the last change to R7", "just before it was last amended", "before its latest revision" | before_change | the day before the last change (needs the history) |
| "the version before the current one", "the previous version", "one amendment ago" | before_change | the same |
| "two amendments ago", "the version before the previous one", "going back two versions" | before_change | the day before the change before the last |
| "shortly before its 2018 amendment", "just before X was amended in 2018" | before_change | the day before the change made in 2018 |
| "right after the 2018 amendment", "once the 2018 amendment had come into force" | after_change | the day of that change |
| "six months after its first amendment", "a year after X was amended for the second time" | after_change | that change moved by the span |
| "the original version", "the earliest version", "when it first came into force" | after_change | the first version's date |

Numeric dates are day-first unless `day_first=False`. A bare year counts
only after a preposition or before "version", so codes such as 2009 are
not years. Pass `today=` for reproducible relative dates.

New in 0.3.1: vague periods (early / mid / late, seasons, the start or end
of a year, decades), "at present", "N years ago" in calendar terms with
counts in words, and the history phrases beyond "before / after X
changed" and "the last change to X" (pronouns, no name, counted, previous
and original versions, an amendment's year, spans from a change).

"N years ago" counts calendar years, months and decades, not days: three
years before 29 February 2016 is 28 February 2013 (a day the target month
lacks becomes its last day). Counts may be digits or words ("thirteen",
"twenty-one", "a", "a couple of", "a dozen"). Vague counts ("a few years
ago") are not read.

Seasons are northern-hemisphere meteorological seasons: spring is March
to May, summer June to August, autumn (or fall) September to November, and
winter Y runs from December of Y to February of Y + 1.

### Ranges: which date to use

A range keeps its first and last day in `start` and `end`. Its `as_of`
(and `ParsedQuery.as_of`) is the last day, as it always was: the text in
force at the end of the period, including any change made during it. When
one date has to stand for a vague period ("in early 2011", "the late
2000s"), use `t.middle`, the middle day of the range: it is the date
farthest from both ends, so a version that came into force near either end
of the period is least likely to be picked by mistake. For a point,
`t.middle` is its `as_of`. (`middle` is new in 0.3.1.)

### Times named by the document's history

"Before X changed" and the other history phrases above are parsed as
`before_change` or `after_change` with `resolved=False`. The fields say
which change (`change`, `year` and `shift` are new in 0.3.1):

| Field | Meaning |
|---|---|
| `document` | the name in the phrase; `None` for a pronoun ("before it was last amended") or no name ("before the last change") |
| `change` | `None` or `-1`: the last change on or before today; `-n`: n changes back from it ("two amendments ago" is `-2`); `k > 0`: the k-th change ("its first amendment" is `1`); `0`: the first version |
| `year` | the change made in that year ("its 2018 amendment"); the year is the change's, not the time asked about |
| `shift` | `(months, days)` from that change ("six months after" is `(6, 0)`, "a year before" `(-12, 0)`) |

They resolve either through the `change_dates(document)` hook (changes
only; not the first version, and not a phrase without a name), or against
a ledger:

```python
parsed = QueryParser(today=date(2016, 4, 6)).parse(
    "What did Finance Act 2003 - Part 9 say just before it was last amended?")
parsed = await resolve_relative(parsed, ledger, scope, today=None)
```

`resolve_relative` finds the document by id or key, then by a unique key
or title match, then by the one title or key the name holds. For a pronoun
or no name it uses the single document whose title or key the question
names elsewhere (quoted passages aside; "Part 1" inside a matched "Part 10"
does not count); with none or several, the expression stays unresolved.
That lists the scope's documents once per query.

The change dates are the effective dates of the document's published
versions after the first, and only those on or before `today` count: asked
on 1 January 2009, "before it was last amended" is the day before the last
change made by then, not one made in 2013. `today` defaults to the
parser's (`parsed.today`); with neither, every change counts, as before
0.3.1. "Before" a change is the day before it, "after" it that day; with a
`shift`, the change moved by the shift (in calendar months). A change that
cannot be found (none by today, no change in that year, fewer changes than
counted) leaves the expression unresolved.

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
