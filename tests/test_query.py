from datetime import date

import pytest

from recensio import Hit, Ledger, Lines, MemoryStore, Pattern, RegexExtractor, linear
from recensio.eval import LedgerRetriever
from recensio.query import (
    ExpandingRetriever,
    Lexicon,
    PrefixHierarchy,
    QueryParser,
    SubQuery,
    TimeParser,
    resolve_relative,
)

D = date
TODAY = D(2026, 12, 23)
EXTRACTOR = RegexExtractor(
    [
        Pattern("rule", r"\b(R\d+)\b"),
        Pattern(
            "code",
            r"\b(\d{4}\.\d{2}|\d{6})\b",
            normalise=lambda v: v.replace(".", ""),
        ),
    ]
)


def lexicon() -> Lexicon:
    return (
        Lexicon()
        .abbreviation("SLA", "service level agreement")
        .abbreviation("IT", "information technology")
        .abbreviation("PO", "purchase order")
        .synonyms("refund", "reimbursement", weight=0.5)
        .pattern(r"\bArt\.? ?(\d+)", "Article {1}")
    )


def parser(**kw) -> QueryParser:
    return QueryParser(
        extractor=EXTRACTOR,
        lexicon=lexicon(),
        hierarchy=[PrefixHierarchy("code", (4, 2))],
        today=TODAY,
        **kw,
    )


# -- time ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,kind,start,end,as_of",
    [
        (
            "limit on 31 Jan 2026",
            "point",
            D(2026, 1, 31),
            D(2026, 1, 31),
            D(2026, 1, 31),
        ),
        (
            "limit as of 2026-01-31",
            "point",
            D(2026, 1, 31),
            D(2026, 1, 31),
            D(2026, 1, 31),
        ),
        ("fee on 31/01/2026", "point", D(2026, 1, 31), D(2026, 1, 31), D(2026, 1, 31)),
        ("March 3, 2025 rule", "point", D(2025, 3, 3), D(2025, 3, 3), D(2025, 3, 3)),
        ("rates in March 2025", "range", D(2025, 3, 1), D(2025, 3, 31), D(2025, 3, 31)),
        ("Q1 2025 rates", "range", D(2025, 1, 1), D(2025, 3, 31), D(2025, 3, 31)),
        ("rules in 2025", "range", D(2025, 1, 1), D(2025, 12, 31), D(2025, 12, 31)),
        ("before 1 March 2026", "before", None, D(2026, 2, 28), D(2026, 2, 28)),
        ("before March 2026", "before", None, D(2026, 2, 28), D(2026, 2, 28)),
        ("after June 2025", "after", D(2025, 7, 1), None, None),
        ("since 2025", "after", D(2025, 1, 1), None, None),
        (
            "between Jan 2025 and Mar 2026",
            "range",
            D(2025, 1, 1),
            D(2026, 3, 31),
            D(2026, 3, 31),
        ),
        ("from 2024 to 2025", "range", D(2024, 1, 1), D(2025, 12, 31), D(2025, 12, 31)),
        ("latest settings", "latest", None, None, TODAY),
        (
            "in force yesterday",
            "point",
            D(2026, 12, 22),
            D(2026, 12, 22),
            D(2026, 12, 22),
        ),
        ("last month", "range", D(2026, 11, 1), D(2026, 11, 30), D(2026, 11, 30)),
    ],
)
def test_time_expressions(text, kind, start, end, as_of):
    (t,) = TimeParser(today=TODAY).parse(text)
    assert (t.kind, t.start, t.end, t.as_of) == (kind, start, end, as_of)


def test_codes_and_notice_numbers_are_not_dates():
    tp = TimeParser(today=TODAY)
    assert tp.parse("build 2009 failed, code 4100.20") == []
    assert [t.text for t in tp.parse("ticket 11/2022 on 31/01/2026")] == [
        "on 31/01/2026"
    ]


def test_month_first_numeric_dates():
    (t,) = TimeParser(today=TODAY, day_first=False).parse("on 01/31/2026")
    assert t.as_of == D(2026, 1, 31)


def test_relative_to_a_change_is_left_for_the_ledger():
    (t,) = TimeParser(today=TODAY).parse(
        "what did the refund policy say before the refund policy was changed"
    )
    assert (t.kind, t.document, t.resolved) == ("before_change", "refund policy", False)
    (t,) = TimeParser(today=TODAY).parse("before the last change to R7, the limit?")
    assert t.document == "R7"
    # a pronoun: the document is the one named elsewhere (resolve_relative)
    (t,) = TimeParser(today=TODAY).parse("what did it say before it changed")
    assert (t.kind, t.document, t.resolved) == ("before_change", None, False)


@pytest.mark.parametrize(
    "text,as_of",
    [
        ("3 years ago", D(2013, 2, 28)),  # calendar years: 29 Feb -> 28 Feb
        ("13 years ago", D(2003, 2, 28)),
        ("thirteen years ago", D(2003, 2, 28)),
        ("five years ago", D(2011, 2, 28)),
        ("twenty-one days ago", D(2016, 2, 8)),
        ("7 years back", D(2009, 2, 28)),
        ("a year ago", D(2015, 2, 28)),
        ("a decade ago", D(2006, 2, 28)),
        ("a couple of years ago", D(2014, 2, 28)),
        ("2 months ago", D(2015, 12, 29)),
        ("6 months ago", D(2015, 8, 29)),
        ("two weeks ago", D(2016, 2, 15)),
    ],
)
def test_ago_uses_calendar_arithmetic_and_number_words(text, as_of):
    (t,) = TimeParser(today=D(2016, 2, 29)).parse(f"what did it say {text}?")
    assert (t.kind, t.as_of) == ("point", as_of)


def test_months_ago_lands_on_the_last_day_of_a_shorter_month():
    (t,) = TimeParser(today=D(2016, 8, 31)).parse("six months ago")
    assert t.as_of == D(2016, 2, 29)
    assert TimeParser(today=TODAY).parse("a few years ago") == []


@pytest.mark.parametrize(
    "text,start,end",
    [
        ("in early 2011", D(2011, 1, 1), D(2011, 4, 30)),
        ("in mid-2011", D(2011, 5, 1), D(2011, 8, 31)),
        ("mid 2011", D(2011, 5, 1), D(2011, 8, 31)),
        ("in late 2012", D(2012, 9, 1), D(2012, 12, 31)),
        ("in the spring of 2015", D(2015, 3, 1), D(2015, 5, 31)),
        ("summer 2015", D(2015, 6, 1), D(2015, 8, 31)),
        ("in the autumn of 2015", D(2015, 9, 1), D(2015, 11, 30)),
        ("in winter 2015", D(2015, 12, 1), D(2016, 2, 29)),
        ("at the start of 2011", D(2011, 1, 1), D(2011, 1, 31)),
        ("at the beginning of 2011", D(2011, 1, 1), D(2011, 1, 31)),
        ("by the middle of 2011", None, D(2011, 8, 31)),
        ("at the end of 2010", D(2010, 12, 1), D(2010, 12, 31)),
        ("in the late 2000s", D(2007, 1, 1), D(2009, 12, 31)),
        ("in the early 1990s", D(1990, 1, 1), D(1993, 12, 31)),
        ("in the mid-2010s", D(2014, 1, 1), D(2016, 12, 31)),
        ("in the 2010s", D(2010, 1, 1), D(2019, 12, 31)),
        ("between early 2011 and late 2012", D(2011, 1, 1), D(2012, 12, 31)),
    ],
)
def test_vague_periods_are_their_own_ranges(text, start, end):
    (t,) = TimeParser(today=TODAY).parse(f"what did the policy say {text}?")
    assert (t.start, t.end, t.as_of) == (start, end, end)


def test_middle_of_a_range_and_at_present():
    (t,) = TimeParser(today=TODAY).parse("in early 2011")
    assert t.kind == "range" and t.middle == D(2011, 3, 1)
    (t,) = TimeParser(today=TODAY).parse("on 31 Jan 2026")
    assert t.middle == t.as_of == D(2026, 1, 31)
    (t,) = TimeParser(today=TODAY).parse("what does it say at present")
    assert (t.kind, t.as_of) == ("latest", TODAY)
    assert TimeParser(today=TODAY).parse("in 2011")[0].middle == D(2011, 7, 2)


FA = "Finance Act 2003 - Part 9"


@pytest.mark.parametrize(
    "text,kind,change,year,document",
    [
        # a document named with a year in its title
        (f"before the last change to {FA}, the rate?", "before_change", -1, None, FA),
        (
            f"Before the most recent amendment to {FA}, what did it say?",
            "before_change",
            -1,
            None,
            FA,
        ),
        (f"before {FA} was amended, the rate?", "before_change", None, None, FA),
        # anything may follow "amended"; the year anchors the amendment
        (
            f"Just before {FA} was amended in 2015, how was it worded?",
            "before_change",
            None,
            2015,
            FA,
        ),
        (
            f"Right after {FA} was amended in 2015, how was it worded?",
            "after_change",
            None,
            2015,
            FA,
        ),
        # pronouns and no document: the one named elsewhere
        (
            "what did it say just before it was last amended?",
            "before_change",
            None,
            None,
            None,
        ),
        (
            "what did the rule say before the last change?",
            "before_change",
            -1,
            None,
            None,
        ),
        (
            "shortly before its 2018 amendment, what did it say?",
            "before_change",
            None,
            2018,
            None,
        ),
        (
            "what did it say once the 2018 amendment had come into force?",
            "after_change",
            None,
            2018,
            None,
        ),
        # "latest" and "current" inside a history phrase are not "now"
        (
            "how was it worded before its latest revision?",
            "before_change",
            -1,
            None,
            None,
        ),
        (
            f"what did the version of {FA} before the current one say?",
            "before_change",
            -1,
            None,
            FA,
        ),
    ],
)
def test_history_phrases(text, kind, change, year, document):
    (t,) = TimeParser(today=TODAY).parse(text)
    got = (t.kind, t.change, t.year, t.document, t.resolved)
    assert got == (kind, change, year, document, False)


def test_history_phrase_ends_where_the_document_name_ends():
    tp = TimeParser(today=TODAY)
    t, now = tp.parse(f"the rate before the last change to {FA} and now")
    assert t.text == f"before the last change to {FA}" and now.kind == "latest"
    text = "before the last change to Income Tax (Earnings and Pensions) Act 2003"
    assert tp.parse(text)[0].document == text.split(" to ", 1)[1]


async def _history_ledger():
    led = Ledger(MemoryStore(), segmenter=Lines())
    fa, _ = await led.create_document(
        "fa2003/part_9", FA, "v0", effective_from=D(2003, 7, 10)
    )
    for d in (D(2006, 4, 6), D(2008, 7, 21), D(2013, 1, 30)):
        await led.ingest(fa.id, f"text from {d}", effective_from=d)
    other, _ = await led.create_document(
        "fa2003/part_1",
        "Finance Act 2003 - Part 1",
        "v0",
        effective_from=D(2003, 7, 10),
    )
    await led.ingest(other.id, "v1", effective_from=D(2010, 1, 1))
    return led


async def _resolved(today, question):
    led = await _history_ledger()
    q = await resolve_relative(QueryParser(today=today).parse(question), led)
    (t,) = [t for t in q.time if t.kind != "latest"]
    return t


@pytest.mark.parametrize(
    "today,question,as_of",
    [
        (
            D(2016, 1, 1),
            f'What did {FA} say about "x" just before it was last amended?',
            D(2013, 1, 29),
        ),
        (
            D(2009, 1, 1),
            f'What did {FA} say about "x" just before it was last amended?',
            D(2008, 7, 20),
        ),
        (
            D(2016, 1, 1),
            f"Before the most recent amendment to {FA}, what did it say?",
            D(2013, 1, 29),
        ),
        (
            D(2016, 1, 1),
            f"How was it worded in {FA} before its latest revision?",
            D(2013, 1, 29),
        ),
        (
            D(2016, 1, 1),
            f"What did the version of {FA} before the current one say?",
            D(2013, 1, 29),
        ),
        (
            D(2016, 1, 1),
            f"What did {FA} say shortly before its 2008 amendment?",
            D(2008, 7, 20),
        ),
        (
            D(2016, 1, 1),
            f"Right after {FA} was amended in 2008, how was it worded?",
            D(2008, 7, 21),
        ),
        (
            D(2016, 1, 1),
            f"What did {FA} say before it was amended in 2013?",
            D(2013, 1, 29),
        ),
    ],
)
async def test_history_phrases_resolve_against_the_ledger(today, question, as_of):
    t = await _resolved(today, question)
    assert (t.resolved, t.as_of, t.document) == (True, as_of, "fa2003/part_9")


async def test_history_phrase_needs_one_document():
    led = await _history_ledger()
    p = QueryParser(today=D(2016, 1, 1))
    # no document named, or two: left unresolved
    q = await resolve_relative(p.parse("what did it say before the last change?"), led)
    assert not q.time[0].resolved
    both = f"did {FA} or Finance Act 2003 - Part 1 say it before the last change?"
    assert not (await resolve_relative(p.parse(both), led)).time[0].resolved
    # "Part 1" is not named by "Part 10"; a name only in a quotation does not count
    q = p.parse(
        f'what did {FA} say about "see Finance Act 2003 - Part 1" before the last change?'
    )
    assert (await resolve_relative(q, led)).time[0].as_of == D(2013, 1, 29)
    # a year without an amendment, or one after today
    q = p.parse(f"What did {FA} say shortly before its 2011 amendment?")
    assert not (await resolve_relative(q, led)).time[0].resolved
    q = QueryParser(today=D(2012, 1, 1)).parse(
        f"What did {FA} say before its 2013 amendment?"
    )
    assert not (await resolve_relative(q, led)).time[0].resolved


@pytest.mark.parametrize(
    "text,kind,change,shift,document",
    [
        ("in the previous version, what did it say?", "before_change", -1, None, None),
        ("what did it say one amendment ago?", "before_change", -1, None, None),
        ("what did it say two amendments ago?", "before_change", -2, None, None),
        (
            "going back two versions, how was it worded?",
            "before_change",
            -2,
            None,
            None,
        ),
        (
            "what did the version two versions before the current one say?",
            "before_change",
            -2,
            None,
            None,
        ),
        (
            f"in the version of {FA} before the previous one, what was the rule?",
            "before_change",
            -2,
            None,
            FA,
        ),
        ("what did the original version say?", "after_change", 0, None, None),
        ("in the earliest version, how was it worded?", "after_change", 0, None, None),
        (
            "what did it say when it first came into force?",
            "after_change",
            0,
            None,
            None,
        ),
        (
            f"When {FA} first came into force, what did it say?",
            "after_change",
            0,
            None,
            FA,
        ),
        (
            "what did it say six months after its first amendment?",
            "after_change",
            1,
            (6, 0),
            None,
        ),
        (
            f"A year after {FA} was amended for the second time, what did it say?",
            "after_change",
            2,
            (12, 0),
            FA,
        ),
        (
            "what did it say two years before its second amendment?",
            "before_change",
            2,
            (-24, 0),
            None,
        ),
    ],
)
def test_counted_ordinal_and_original_version_phrases(
    text, kind, change, shift, document
):
    (t,) = TimeParser(today=TODAY).parse(text)
    got = (t.kind, t.change, t.shift, t.document, t.resolved)
    assert got == (kind, change, shift, document, False)


@pytest.mark.parametrize(
    "today,question,as_of",
    [
        (D(2016, 1, 1), f"What did {FA} say two amendments ago?", D(2008, 7, 20)),
        (D(2010, 1, 1), f"What did {FA} say two amendments ago?", D(2006, 4, 5)),
        (D(2016, 1, 1), f"What did the previous version of {FA} say?", D(2013, 1, 29)),
        (D(2016, 1, 1), f"What did the original version of {FA} say?", D(2003, 7, 10)),
        (
            D(2016, 1, 1),
            f"What did {FA} say when it first came into force?",
            D(2003, 7, 10),
        ),
        (
            D(2016, 1, 1),
            f"What did {FA} say six months after its first amendment?",
            D(2006, 10, 6),
        ),
        (
            D(2016, 1, 1),
            f"What did {FA} say a year before its third amendment?",
            D(2012, 1, 30),
        ),
    ],
)
async def test_counted_and_ordinal_phrases_resolve_against_the_ledger(
    today, question, as_of
):
    t = await _resolved(today, question)
    assert (t.resolved, t.as_of, t.document) == (True, as_of, "fa2003/part_9")


async def test_counted_change_that_had_not_happened_stays_unresolved():
    led = await _history_ledger()
    q = QueryParser(today=D(2007, 1, 1)).parse(f"What did {FA} say two amendments ago?")
    assert not (await resolve_relative(q, led)).time[0].resolved
    q = QueryParser(today=D(2007, 1, 1)).parse(f"{FA} after its second amendment?")
    assert not (await resolve_relative(q, led)).time[0].resolved


# -- lexicon ---------------------------------------------------------------------


def test_abbreviations_expand_both_ways_below_the_original():
    lex = lexicon()
    (e,) = lex.expand("SLA breach")
    assert (e.term, e.source, e.of) == (
        "service level agreement",
        "abbreviation",
        "SLA",
    )
    assert 0 < e.weight < 1
    (e,) = lex.expand("the service level agreement says")
    assert e.term == "SLA"


def test_short_caps_abbreviations_are_case_sensitive():
    lex = lexicon()
    assert lex.expand("what is it for") == []
    assert [e.term for e in lex.expand("ask IT first")] == ["information technology"]


def test_synonyms_patterns_and_no_repeats():
    lex = lexicon()
    assert [(e.term, e.weight) for e in lex.expand("refund rules")] == [
        ("reimbursement", 0.5)
    ]
    assert [e.term for e in lex.expand("see Art 30")] == ["Article 30"]
    assert lex.expand("refund or reimbursement") == []


def test_lexicon_from_mapping_and_weight_bounds():
    lex = Lexicon.from_mapping(
        {
            "abbreviations": {"FX": "exchange rate"},
            "synonyms": [{"terms": ["fine", "penalty"], "weight": 0.4}],
            "patterns": [{"regex": r"\bCN (\d+/\d{4})", "template": "Notice {1}"}],
        }
    )
    assert {e.term for e in lex.expand("FX fine under CN 11/2022")} == {
        "exchange rate",
        "penalty",
        "Notice 11/2022",
    }
    with pytest.raises(ValueError):
        Lexicon().synonyms("a", "b", weight=1.0)


def test_prefix_hierarchy():
    h = PrefixHierarchy("code", (4, 2), decay=0.5)
    assert h.expand("code:410020") == [("code:4100", 0.5), ("code:41", 0.25)]
    assert h.expand("rule:R7") == []


# -- parser ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,intent",
    [
        ("R7", "lookup"),
        ("What is R7?", "lookup"),
        ("what changed in R7 between Jan 2025 and March 2026?", "compare_versions"),
        ("compare the 2024 version and the 2026 version of R7", "compare_versions"),
        ("how did the approval limit change since 2025", "compare_versions"),
        ("why was the SLA breached", "explain"),
        ("explain the refund rule", "explain"),
        ("refund window for annual plans", "search"),
        ("difference between list price and net price", "search"),
    ],
)
def test_intent_by_rules(text, intent):
    assert parser().parse(text).intent == intent


def test_parse_collects_everything():
    q = parser().parse("  Is a PO needed for 4100.20 spend in March 2025? ")
    assert q.text == "Is a PO needed for 4100.20 spend in March 2025?"
    assert q.normalised == q.text.casefold()
    assert "4100.20" in q.tokens
    assert q.entities == ["code:410020"]
    assert q.as_of == D(2025, 3, 31)
    assert q.residual == "Is a PO needed for 4100.20 spend?"
    terms = {e.term: e for e in q.expansions}
    assert terms["purchase order"].source == "abbreviation"
    assert terms["4100"].source == "hierarchy" and terms["4100"].entity == "code:4100"
    assert terms["41"].weight < terms["4100"].weight < 1
    weights = q.weighted_terms()
    assert weights["po"] == 1.0 and weights["purchase"] < 1.0
    assert "purchase order" in q.expanded_text()


def test_version_comparison_becomes_steps():
    q = parser().parse("what changed in R7 between Jan 2025 and March 2026?")
    a, b, compare = q.sub_queries
    assert (a.text, a.as_of) == ("R7", D(2025, 1, 1))
    assert (b.text, b.as_of) == ("R7", D(2026, 3, 31))
    assert compare.role == "compare" and compare.depends_on == ["q1", "q2"]


def test_comparison_of_two_things_and_multi_part_questions():
    q = parser().parse("R7 vs R9")
    assert [s.text for s in q.sub_queries] == ["R7", "R9", "R7 vs R9"]
    q = parser().parse(
        "what is the approval limit and which rule covers a missing SLA?"
    )
    assert [s.text for s in q.sub_queries] == [
        "what is the approval limit",
        "which rule covers a missing SLA",
    ]
    q = parser().parse("list the refund rule; then explain its exceptions")
    assert q.sub_queries[1].depends_on == ["q1"]
    # a noun phrase with "and" is not split
    assert parser().parse("gross and net weight on the packing list").sub_queries == []


def test_hooks_classifier_decomposer_change_dates():
    calls = []

    def classifier(text, parsed):
        calls.append(text)
        return ("explain", 0.95)

    q = parser(classifier=classifier).parse("refund window for annual plans")
    assert (q.intent, q.intent_source) == ("explain", "classifier") and calls
    q = parser(classifier=classifier).parse("R7")  # rules are sure: not asked
    assert q.intent == "lookup" and len(calls) == 1

    q = parser(decomposer=lambda text, p: [SubQuery("x", "custom")]).parse("a and b")
    assert [s.id for s in q.sub_queries] == ["x"]

    q = parser(change_dates=lambda doc: [D(2025, 1, 1), D(2026, 3, 1)]).parse(
        "limit before R7 changed"
    )
    assert q.as_of == D(2026, 2, 28) and q.time[0].resolved


async def test_resolve_relative_uses_the_ledger_history():
    led = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await led.create_document(
        "policy:refunds", "Refunds", "within 14 days", effective_from=D(2025, 1, 1)
    )
    await led.ingest(doc.id, "within 30 days", effective_from=D(2026, 3, 1))
    q = parser().parse("refund window before refunds changed, and now")
    assert q.intent == "compare_versions"
    q = await resolve_relative(q, led)
    assert q.time[0].as_of == D(2026, 2, 28) and q.time[0].document == "policy:refunds"
    assert q.sub_queries[0].as_of == D(2026, 2, 28)


async def test_resolve_relative_only_counts_changes_up_to_today():
    led = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await led.create_document(
        "act:fa2003", "Finance Act 2003", "v1", effective_from=D(2003, 7, 10)
    )
    for d in (D(2006, 4, 6), D(2013, 1, 30)):
        await led.ingest(doc.id, f"text from {d}", effective_from=d)
    asked = QueryParser(today=D(2009, 1, 1)).parse("the rate before fa2003 was amended")
    assert asked.today == D(2009, 1, 1)
    got = await resolve_relative(asked, led)
    assert got.time[0].as_of == D(2006, 4, 5)  # not the 2013 change
    # an explicit today wins; without any today every change counts (as before)
    q = QueryParser().parse("the rate before fa2003 was amended")
    assert (await resolve_relative(q, led)).time[0].as_of == D(2013, 1, 29)
    q = QueryParser().parse("the rate before fa2003 was amended")
    q = await resolve_relative(q, led, today=D(2009, 1, 1))
    assert q.time[0].as_of == D(2006, 4, 5)
    # no change yet on that day: left unresolved
    q = QueryParser(today=D(2005, 1, 1)).parse("the rate before fa2003 was amended")
    assert not (await resolve_relative(q, led)).time[0].resolved


def test_change_dates_hook_only_counts_changes_up_to_today():
    hook = lambda doc: [D(2025, 1, 1), D(2027, 3, 1)]  # noqa: E731
    q = parser(change_dates=hook).parse("limit before R7 changed")
    assert q.as_of == D(2024, 12, 31)


# -- expanding retriever -----------------------------------------------------------


class Recorder:
    def __init__(self, results):
        self.results = results
        self.calls = []

    async def search(self, query, k, **kw):
        self.calls.append((query, kw.get("as_of")))
        return self.results.get(query, [])


def h(i, why="lexical"):
    return Hit(id=i, text=i, why=[why])


async def test_fuse_ranks_expansion_finds_below_the_original():
    inner = Recorder(
        {
            "SLA breach": [h("a")],
            "SLA breach service level agreement": [h("b"), h("a")],
        }
    )
    out = await ExpandingRetriever(inner, parser()).search("SLA breach", k=5)
    assert [x.id for x in out.hits] == ["a", "b"]
    assert "parse" in out.stages


async def test_append_mode_and_time_from_the_query():
    inner = Recorder({})
    r = ExpandingRetriever(inner, parser(), mode="append")
    await r.search("SLA terms in March 2025", k=3)
    assert inner.calls[-1] == ("SLA terms service level agreement", D(2025, 3, 31))
    # an explicit as_of wins, and the text is left as asked
    await r.search("SLA terms in March 2025", k=3, as_of=D(2024, 1, 1))
    assert inner.calls[-1] == (
        "SLA terms in March 2025 service level agreement",
        D(2024, 1, 1),
    )


async def test_expanding_retriever_over_a_ledger():
    led = Ledger(MemoryStore(), segmenter=Lines())
    await led.create_document(
        "policy:sla",
        "SLA",
        "The service level agreement promises a reply within one day",
        effective_from=D(2025, 1, 1),
    )
    await led.create_document(
        "policy:misc",
        "Misc",
        "Office hours are nine to five",
        effective_from=D(2025, 1, 1),
    )
    r = ExpandingRetriever(LedgerRetriever(led, linear()), parser())
    out = await r.search("SLA reply", k=1, as_of=D(2026, 1, 1))
    assert out.hits[0].document_key == "policy:sla"
    with pytest.raises(ValueError):
        ExpandingRetriever(r, parser(), expansion_weight=1.0)


def test_light_inflections():
    from recensio.query import variants

    assert variants("refund") == ["refunds"]
    assert variants("Refunds") == ["refund"]
    assert variants("policies") == ["policy"]
    assert variants("charged") == ["charg", "charge"]
    assert variants("box") == [] and variants("glass") == ["glasses"]
    q = QueryParser(morphology=True).parse("refund window")
    assert {(e.term, e.source) for e in q.expansions} == {
        ("refunds", "morphology"),
        ("windows", "morphology"),
    }


async def test_morphological_variant_finds_what_bm25_misses():
    """ "refund window" against "Refunds are accepted within 30 days.": the
    lexical channel has no stemming, so only a weak dense match (or nothing)
    comes back. Query-side inflections recover the lexical match."""
    led = Ledger(MemoryStore())
    await led.create_document(
        "policy:refunds",
        "Refunds",
        "Refunds are accepted within 30 days.",
        effective_from=D(2025, 1, 1),
    )
    bare = await led.search("refund window", k=1, pipeline=linear())
    assert all("lexical" not in h.why for h in bare)
    r = ExpandingRetriever(LedgerRetriever(led, linear()), QueryParser(morphology=True))
    out = await r.search("refund window", k=1, as_of=D(2026, 1, 1))
    assert out.hits[0].document_key == "policy:refunds"
    assert "lexical" in out.hits[0].why
