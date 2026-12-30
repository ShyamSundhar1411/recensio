"""Time expressions in a query, resolved to as_of dates and ranges.

    "on 31 Jan 2026", "2026-01-31", "31/01/2026"   point        as_of = that day
    "in March 2025", "Q1 2025", "in 2025"          range        as_of = its last day
    "early 2011", "the spring of 2015", "the late 2000s"
                                                   range        as_of = its last day
    "before 1 March 2026"                          before       as_of = the day before
    "after 1 March 2026", "since 2025"             after        start = the date
    "between Jan 2025 and Mar 2026", "from X to Y" range
    "latest", "current", "now", "today"            latest       as_of = today
    "yesterday", "last month", "last year"         point/range  relative to today
    "13 years ago", "five years back"              point        calendar years back
    "before D31 changed", "before the last change to the refund policy",
    "just before it was last amended", "two amendments ago",
    "a year after its first amendment", "the original version"
                                                   before_change / after_change
                                                   needs the ledger
                                                   (see `resolve_relative`)

Numeric dates are day-first by default (31/01/2026); pass `day_first=False`
for month-first. A bare year counts only after a preposition ("in 2025",
"since 2024") or before "version", so codes such as 2009 or 4100 are never
read as years. For one date that stands for a range, use `TimeExpr.middle`.
"""

import calendar
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Literal

from recensio.clock import SYSTEM_CLOCK

Kind = Literal[
    "point", "range", "before", "after", "latest", "before_change", "after_change"
]

MONTHS = {
    name: i
    for i in range(1, 13)
    for name in (
        calendar.month_name[i].lower(),
        calendar.month_abbr[i].lower(),
    )
}
MONTHS["sept"] = 9
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"((?:19|20)\d{2})"


@dataclass
class TimeExpr:
    text: str
    kind: Kind
    span: tuple[int, int]
    start: date | None = None
    end: date | None = None  # inclusive
    as_of: date | None = None
    document: str | None = None  # for before_change / after_change
    resolved: bool = True
    modifier: str | None = None  # the preposition that shaped it
    # before_change / after_change: which change of the document's history.
    # None or -1: the last change on or before today; -n: n changes back
    # from it ("two amendments ago" = -2); k > 0: the k-th change ("its
    # first amendment" = 1); 0: the document's first version ("when it first
    # came into force").
    change: int | None = None
    year: int | None = None  # the change made in this year ("its 2018 amendment")
    shift: tuple[int, int] | None = None  # (months, days) from that change

    def shifted(self, **kw) -> "TimeExpr":
        return replace(self, **kw)

    @property
    def middle(self) -> date | None:
        """The middle day of start..end for a range (the one date that best
        stands for "in early 2011" or "the late 2000s"); as_of otherwise."""
        if self.kind == "range" and self.start and self.end:
            return self.start + timedelta(days=(self.end - self.start).days // 2)
        return self.as_of


@dataclass
class _Raw:
    start: int
    end: int
    first: date
    last: date
    point: bool


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


# Parts of a year as (first month, last month). Early / mid / late are
# thirds; seasons are northern-hemisphere meteorological (winter: see _raw).
PERIODS = {
    "early": (1, 4),
    "mid": (5, 8),
    "middle": (5, 8),
    "late": (9, 12),
    "start": (1, 1),
    "beginning": (1, 1),
    "end": (12, 12),
    "spring": (3, 5),
    "summer": (6, 8),
    "autumn": (9, 11),
    "fall": (9, 11),
}
# Parts of a decade as (first year, last year) after its start.
DECADE_PARTS = {"all": (0, 9), "early": (0, 3), "mid": (4, 6), "late": (7, 9)}

_SMALL = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
NUMBER_WORDS = {w: i for i, w in enumerate(_SMALL)} | {
    w: 20 + 10 * i for i, w in enumerate(_TENS)
}
# A count in words or digits: "3", "three", "twenty-one", "a", "a couple of",
# "a dozen".
NUMBER = (
    r"\d{1,3}|a\s+couple\s+of|a\s+dozen|"
    rf"(?:{'|'.join(_TENS)})(?:[\s-](?:{'|'.join(_SMALL[1:10])}))?|"
    rf"{'|'.join(sorted(_SMALL, key=len, reverse=True))}|an?"
)


def number(text: str) -> int | None:
    """A count written in digits or words ("13", "thirteen", "twenty-one",
    "a", "a couple of", "a dozen"), or None."""
    t = " ".join(text.lower().replace("-", " ").split())
    if t.isdigit():
        return int(t)
    if t in ("a", "an"):
        return 1
    if t == "a couple of":
        return 2
    if t == "a dozen":
        return 12
    parts = t.split()
    if not parts or any(p not in NUMBER_WORDS for p in parts):
        return None
    if len(parts) == 2 and parts[0] in _TENS and NUMBER_WORDS[parts[1]] < 10:
        return NUMBER_WORDS[parts[0]] + NUMBER_WORDS[parts[1]]
    return NUMBER_WORDS[parts[0]] if len(parts) == 1 else None


def add_months(d: date, months: int) -> date:
    """`d` moved by whole calendar months; a day the target month lacks
    becomes its last day (31 August + 6 months = 28 or 29 February)."""
    idx = d.year * 12 + d.month - 1 + months
    y, m = divmod(idx, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def shift(d: date, n: int, unit: str) -> date:
    """`d` moved by `n` days, weeks, months, years or decades, in calendar
    terms: "3 years ago" from 29 Feb 2016 is 28 Feb 2013, not 1095 days."""
    unit = unit.lower().rstrip("s")
    if unit == "day":
        return d + timedelta(days=n)
    if unit == "week":
        return d + timedelta(weeks=n)
    months = {"month": 1, "year": 12, "decade": 120}[unit]
    return add_months(d, n * months)


@dataclass
class TimeParser:
    today: date | None = None
    day_first: bool = True
    _patterns: list[tuple[re.Pattern, str]] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        f = re.I
        self._patterns = [
            (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "iso"),
            (re.compile(rf"\b{_DAY}\s+{_MON},?\s+{_YEAR}\b", f), "dmy"),
            (re.compile(rf"\b{_MON}\s+{_DAY},?\s+{_YEAR}\b", f), "mdy"),
            (re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.]((?:19|20)\d{2})\b"), "numeric"),
            (re.compile(rf"\b{_MON},?\s+{_YEAR}\b", f), "month"),
            (
                re.compile(rf"\bq([1-4])\s+{_YEAR}\b|\b{_YEAR}\s+q([1-4])\b", f),
                "quarter",
            ),
            (re.compile(rf"\b(early|mid|late)(?:\s+|-){_YEAR}\b", f), "part"),
            (
                re.compile(
                    rf"\b(?:the\s+)?(start|beginning|middle|end)\s+of\s+{_YEAR}\b", f
                ),
                "edge",
            ),
            (
                re.compile(
                    rf"\b(?:the\s+)?(spring|summer|autumn|fall|winter)\s+(?:of\s+)?{_YEAR}\b",
                    f,
                ),
                "season",
            ),
            (
                re.compile(
                    r"\b(?:the\s+)?(?:(early|mid|late)(?:\s+|-))?((?:19|20)\d0)s\b", f
                ),
                "decade",
            ),
            (
                re.compile(
                    rf"\b(?:in|during|for|of|since|before|after|until|by|from|to|and|between)\s+{_YEAR}\b"
                    rf"|\b{_YEAR}(?=\s+(?:version|edition|rules?|text|wording)\b)",
                    f,
                ),
                "year",
            ),
        ]

    # -- absolute dates -----------------------------------------------------------

    def _absolute(self, text: str) -> list[_Raw]:
        found: list[_Raw] = []
        taken: list[tuple[int, int]] = []
        for regex, kind in self._patterns:
            for m in regex.finditer(text):
                raw = self._raw(kind, m)
                if raw is None or any(
                    raw.start < te and ts < raw.end for ts, te in taken
                ):
                    continue
                taken.append((raw.start, raw.end))
                found.append(raw)
        found.sort(key=lambda r: r.start)
        return found

    def _raw(self, kind: str, m: re.Match) -> _Raw | None:
        s, e = m.span()
        g = m.groups()
        if kind == "iso":
            d = _safe(int(g[0]), int(g[1]), int(g[2]))
            return _Raw(s, e, d, d, True) if d else None
        if kind == "dmy":
            d = _safe(int(g[2]), _mon(g[1]), int(g[0]))
            return _Raw(s, e, d, d, True) if d else None
        if kind == "mdy":
            d = _safe(int(g[2]), _mon(g[0]), int(g[1]))
            return _Raw(s, e, d, d, True) if d else None
        if kind == "numeric":
            a, b, y = int(g[0]), int(g[1]), int(g[2])
            day, month = (a, b) if self.day_first else (b, a)
            d = _safe(y, month, day)
            return _Raw(s, e, d, d, True) if d else None
        if kind == "month":
            y, mo = int(g[1]), _mon(g[0])
            return _Raw(s, e, date(y, mo, 1), _month_end(y, mo), False)
        if kind == "quarter":
            q, y = (g[0], g[1]) if g[0] else (g[3], g[2])
            first = 3 * (int(q) - 1) + 1
            return _Raw(
                s, e, date(int(y), first, 1), _month_end(int(y), first + 2), False
            )
        if kind in ("part", "edge", "season"):
            name, y = g[0].lower(), int(g[1])
            if name == "winter":  # December of y to February of y + 1
                return _Raw(s, e, date(y, 12, 1), _month_end(y + 1, 2), False)
            first, last = PERIODS[name]
            return _Raw(s, e, date(y, first, 1), _month_end(y, last), False)
        if kind == "decade":
            y = int(g[1])
            lo, hi = DECADE_PARTS[g[0].lower() if g[0] else "all"]
            return _Raw(s, e, date(y + lo, 1, 1), date(y + hi, 12, 31), False)
        if kind == "year":
            n = 1 if g[0] else 2
            y = int(m.group(n))
            s, e = m.span(n)
            return _Raw(s, e, date(y, 1, 1), date(y, 12, 31), False)
        return None

    # -- relative -----------------------------------------------------------------

    _LATEST = re.compile(
        r"\b(latest|current(?:ly)?|right now|now|at present|presently|as it stands|"
        r"in force today|today'?s?)\b",
        re.I,
    )
    _RELATIVE = re.compile(
        r"\b(yesterday|tomorrow|(?:last|this|next) (?:month|year|week)|"
        rf"({NUMBER})\s+(day|week|month|year|decade)s?\s+(?:ago|back))\b",
        re.I,
    )

    def _relative(self, text: str, today: date) -> list[tuple[int, int, TimeExpr]]:
        out = []
        for m in self._RELATIVE.finditer(text):
            word = m.group(1).lower()
            s, e = m.span()
            if word == "yesterday":
                d = today - timedelta(days=1)
                out.append((s, e, TimeExpr(m.group(0), "point", (s, e), d, d, d)))
            elif word == "tomorrow":
                d = today + timedelta(days=1)
                out.append((s, e, TimeExpr(m.group(0), "point", (s, e), d, d, d)))
            elif m.group(2):
                n, unit = number(m.group(2)), m.group(3).lower()
                if n is None:
                    continue
                d = shift(today, -n, unit)
                out.append((s, e, TimeExpr(m.group(0), "point", (s, e), d, d, d)))
            else:
                which, unit = word.split()
                first, last = _period(
                    today, unit, {"last": -1, "this": 0, "next": 1}[which]
                )
                out.append(
                    (s, e, TimeExpr(m.group(0), "range", (s, e), first, last, last))
                )
        return out

    # -- the document's own history ------------------------------------------------

    def _history(self, text: str) -> list[TimeExpr]:
        """Times named by the document's history ("before it was last
        amended", "two amendments ago", "a year after its first amendment",
        "shortly before the 2018 amendment", "the original version"), left
        unresolved for `resolve_relative` (or the `change_dates` hook). The
        document is the one named in the phrase, or None for a pronoun or
        no name at all ("before the last change"): then the single document
        named elsewhere in the question."""
        found: list[tuple[int, int, TimeExpr]] = []
        for regex, fixed in _HISTORY:
            for m in regex.finditer(text):
                g = m.groupdict()
                s, e = m.span()
                doc = g.get("doc")
                if doc is not None:
                    trimmed = _trim_doc(doc)
                    if g.get("doc_last") is not None:  # the name ends the phrase
                        e = m.start("doc") + len(trimmed)
                    doc = trimmed
                    if not self._doc_ok(doc) or _COUNTED_END.search(doc):
                        continue
                    doc = _doc_name(doc)
                kind, change, year, shift_ = fixed(g)
                if kind is None:
                    continue
                found.append(
                    (
                        s,
                        e,
                        TimeExpr(
                            text[s:e],
                            kind,
                            (s, e),
                            document=doc,
                            resolved=False,
                            modifier=_relation(g),
                            change=change,
                            year=year,
                            shift=shift_,
                        ),
                    )
                )
        found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
        out: list[TimeExpr] = []
        for s, e, t in found:
            if all(e <= o.span[0] or s >= o.span[1] for o in out):
                out.append(t)
        return out

    def _doc_ok(self, doc: str) -> bool:
        """Whether a captured name can be a document: not empty, not a date,
        not a question."""
        d = doc.strip()
        if not d or len(d.split()) > 16 or re.match(r"(?:\d|" + _MON + r"\b)", d, re.I):
            return False
        return not self._absolute(d) and not _NOT_A_DOC.search(d)

    # -- all ----------------------------------------------------------------------

    def parse(self, text: str) -> list[TimeExpr]:
        today = self.today or SYSTEM_CLOCK.today()
        exprs: list[TimeExpr] = []
        used: list[tuple[int, int]] = []

        def free(s: int, e: int) -> bool:
            return not any(s < ue and us < e for us, ue in used)

        for t in self._history(text):
            exprs.append(t)
            used.append(t.span)
        raws = [r for r in self._absolute(text) if free(r.start, r.end)]
        between = re.compile(r"\b(between|from)\s+$", re.I)
        joiner = re.compile(r"^\s+(and|to|until|till|-|–)\s+$", re.I)
        i = 0
        while i < len(raws):
            r = raws[i]
            pre = text[: r.start]
            if (
                i + 1 < len(raws)
                and between.search(pre)
                and joiner.match(text[r.end : raws[i + 1].start])
            ):
                nxt = raws[i + 1]
                s = between.search(pre).start()
                exprs.append(
                    TimeExpr(
                        text[s : nxt.end],
                        "range",
                        (s, nxt.end),
                        r.first,
                        nxt.last,
                        nxt.last,
                        modifier="between",
                    )
                )
                used.append((s, nxt.end))
                i += 2
                continue
            exprs.append(self._modified(text, r))
            used.append(exprs[-1].span)
            i += 1
        for s, e, expr in self._relative(text, today):
            if free(s, e):
                exprs.append(expr)
                used.append((s, e))
        for m in self._LATEST.finditer(text):
            s, e = m.span()
            if free(s, e):
                exprs.append(TimeExpr(m.group(0), "latest", (s, e), as_of=today))
                used.append((s, e))
        exprs.sort(key=lambda x: x.span[0])
        return exprs

    _PREP = re.compile(
        r"\b(on|as of|as at|at|in|during|for|before|prior to|until|till|by|after|since|from)\s+(?:the\s+)?$",
        re.I,
    )

    def _modified(self, text: str, r: _Raw) -> TimeExpr:
        m = self._PREP.search(text[: r.start])
        prep = m.group(1).lower() if m else None
        s = m.start() if m else r.start
        span = (s, r.end)
        words = text[s : r.end]
        if prep in ("before", "prior to"):
            d = r.first - timedelta(days=1)
            return TimeExpr(words, "before", span, None, d, d, modifier=prep)
        if prep in ("until", "till", "by"):
            return TimeExpr(words, "before", span, None, r.last, r.last, modifier=prep)
        if prep in ("after",):
            d = r.last + timedelta(days=1)
            return TimeExpr(words, "after", span, d, None, None, modifier=prep)
        if prep in ("since", "from"):
            return TimeExpr(words, "after", span, r.first, None, None, modifier=prep)
        if r.point:
            return TimeExpr(
                words, "point", span, r.first, r.last, r.first, modifier=prep
            )
        return TimeExpr(words, "range", span, r.first, r.last, r.last, modifier=prep)


# A captured document name that holds one of these is a question, not a name.
# (Years are allowed: "Finance Act 2003 - Part 9".)
_NOT_A_DOC = re.compile(r"\b(?:what|which|how|when|where|who|why)\b", re.I)
_PRONOUN = re.compile(r"^(?:it|its|they|them|their|this|that|these|those)$", re.I)
# Words that end a document name captured up to punctuation ("before the
# last change to R7 and now"), unless inside brackets ("(Earnings and
# Pensions)").
_DOC_STOP = re.compile(
    r"\s+(?:and|or|but|vs\.?|versus|compared|what|which|how|when|who|did|does|do|"
    r"is|are|was|were|say|says|said|provide[sd]?|read|reads|came|come|had|has|"
    r"have|took|in force)\b",
    re.I,
)


def _trim_doc(doc: str) -> str:
    depth = 0
    for i, ch in enumerate(doc):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif depth == 0 and ch.isspace():
            m = _DOC_STOP.match(doc, i)
            if m:
                return doc[:i].rstrip()
    return doc.rstrip()


def _doc_name(doc: str) -> str | None:
    """The name with a leading article removed; None for a pronoun."""
    doc = re.sub(r"^(?:the|a|an)\s+", "", doc.strip(), flags=re.I)
    return None if _PRONOUN.match(doc) else doc


_EV_NOUN = r"(?:amendment|change|revision|update)s?"
_EV_VERB = r"(?:amended|changed|revised|updated)"
_RECENT = r"(?:last|latest|most\s+recent)"
_ORDINALS = {
    w: i + 1
    for i, w in enumerate(
        [
            "first",
            "second",
            "third",
            "fourth",
            "fifth",
            "sixth",
            "seventh",
            "eighth",
            "ninth",
            "tenth",
        ]
    )
}
_ORD = rf"(?:{'|'.join(_ORDINALS)}|\d{{1,2}}(?:st|nd|rd|th))"
_DET = r"(?:the|its|their|this|that)"
_BEFORE = r"(?:(?:just|shortly|immediately|right)\s+)?(?:before|prior\s+to)"
_AFTER = r"(?:(?:just|shortly|immediately|right)\s+)?after|since|once"
_REL = rf"(?:(?P<span_n>{NUMBER})\s+(?P<span_unit>day|week|month|year)s?\s+(?P<span_rel>before|after)|(?P<rel>{_BEFORE}|{_AFTER}))"
_IN_FORCE = r"(?:\s+(?:had\s+|has\s+|have\s+)?(?:came|come)\s+into\s+(?:force|effect))?"
# A name up to punctuation or a quote, trimmed by _trim_doc.
_DOC_TAIL = r"(?P<doc>[^\"“”?!;,.]{1,160})(?P<doc_last>)"
# A name bounded by what follows it.
_DOC_MID = r"(?P<doc>[^\"“”?!;,]{1,160}?)"
_COUNT_NOUN = r"(?:versions?|amendments?|changes?|revisions?|updates?)"
# A name that ends "two versions" belongs to "two versions before the current one".
_COUNTED_END = re.compile(rf"(?:^|\s)(?:{NUMBER})\s+{_COUNT_NOUN}$", re.I)


def _ordinal(word: str) -> int:
    w = word.lower()
    return _ORDINALS[w] if w in _ORDINALS else int(re.sub(r"\D", "", w))


def _relation(g: dict) -> str | None:
    rel = g.get("rel") or g.get("span_rel") or g.get("lead")
    return " ".join(rel.lower().split()) if rel else None


def _event(change: int | None = None, year_key: str | None = None):
    """For "<relation> <event>": the kind from the relation word, the shift
    from a leading span ("a year after ..."), the change or year as given."""

    def fixed(g: dict):
        ch = change
        if g.get("ord"):
            ch = _ordinal(g["ord"])
        elif (g.get("q") or "").lower() == "first":
            ch = 1
        year = int(g[year_key]) if year_key and g.get(year_key) else None
        if g.get("span_rel"):
            n = number(g["span_n"])
            if n is None:
                return None, None, None, None
            unit = g["span_unit"].lower()
            sign = -1 if g["span_rel"].lower() == "before" else 1
            months = {"month": 1, "year": 12}.get(unit, 0) * n * sign
            days = {"day": 1, "week": 7}.get(unit, 0) * n * sign
            kind = "before_change" if sign < 0 else "after_change"
            return kind, ch, year, (months, days)
        rel = " ".join(g["rel"].lower().split())
        kind = "before_change" if re.search(r"before|prior", rel) else "after_change"
        return kind, ch, year, None

    return fixed


def _fixed(kind: str, change: int | None):
    def fixed(g: dict):
        n = number(g["n"]) if g.get("n") else 1
        if n is None or n < 1:
            return None, None, None, None
        return kind, (change * n if change is not None else None), None, None

    return fixed


_HISTORY: list = [
    # <relation> the last / latest / most recent amendment (to <doc>)
    (
        re.compile(
            rf"\b{_REL}\s+{_DET}\s+{_RECENT}\s+{_EV_NOUN}"
            rf"(?:(?:\s+(?:to|of|in)\s+{_DOC_TAIL})|{_IN_FORCE})",
            re.I,
        ),
        _event(-1),
    ),
    # <relation> its first / second amendment (to <doc>)
    (
        re.compile(
            rf"\b{_REL}\s+{_DET}\s+(?P<ord>{_ORD})\s+{_EV_NOUN}"
            rf"(?:(?:\s+(?:to|of)\s+{_DOC_TAIL})|{_IN_FORCE})",
            re.I,
        ),
        _event(None),
    ),
    # <relation> the 2018 amendment (to <doc>)
    (
        re.compile(
            rf"\b{_REL}\s+{_DET}\s+(?P<y>{_YEAR})\s+{_EV_NOUN}"
            rf"(?:(?:\s+(?:to|of)\s+{_DOC_TAIL})|{_IN_FORCE})",
            re.I,
        ),
        _event(None, "y"),
    ),
    # <relation> <doc | it> was (last | first | most recently) amended
    #   (in 2018 | for the first time | last)
    (
        re.compile(
            rf"\b{_REL}\s+{_DOC_MID}\s+"
            r"(?:(?:was|were|got|had\s+been|has\s+been|have\s+been)\s+)?"
            r"(?:(?P<q>last|first|most\s+recently)\s+)?"
            rf"{_EV_VERB}"
            rf"(?:\s+in\s+(?P<y>{_YEAR})\b|\s+for\s+the\s+(?P<ord>{_ORD})\s+time"
            r"|\s+(?:last|most\s+recently)\b)?",
            re.I,
        ),
        _event(None, "y"),
    ),
    # the version (of <doc>) before the current / latest one
    (
        re.compile(
            rf"\bversion(?:\s+of\s+{_DOC_MID})?\s+before\s+(?:the|its)\s+"
            r"(?:current|latest)\s+(?:one|version)\b",
            re.I,
        ),
        _fixed("before_change", -1),
    ),
    # the version (of <doc>) before the previous one
    (
        re.compile(
            rf"\bversion(?:\s+of\s+{_DOC_MID})?\s+before\s+(?:the|its)\s+"
            r"previous\s+(?:one|version)\b",
            re.I,
        ),
        lambda g: ("before_change", -2, None, None),
    ),
    # the previous version
    (
        re.compile(r"\b(?:the|its|a)\s+previous\s+version\b", re.I),
        _fixed("before_change", -1),
    ),
    # two versions before the current one
    (
        re.compile(
            rf"\b(?P<n>{NUMBER})\s+{_COUNT_NOUN}\s+before\s+(?:the|its)\s+"
            r"(?:current|latest)\s+(?:one|version)\b",
            re.I,
        ),
        _fixed("before_change", -1),
    ),
    # one / two amendments ago
    (
        re.compile(rf"\b(?P<n>{NUMBER})\s+{_COUNT_NOUN}\s+ago\b", re.I),
        _fixed("before_change", -1),
    ),
    # going back two versions
    (
        re.compile(rf"\bgoing\s+back\s+(?P<n>{NUMBER})\s+{_COUNT_NOUN}\b", re.I),
        _fixed("before_change", -1),
    ),
    # the original / earliest / first version
    (
        re.compile(r"\b(?:the|its)\s+(?:original|earliest|first)\s+version\b", re.I),
        lambda g: ("after_change", 0, None, None),
    ),
    # (when <doc | it>) first came into force
    (
        re.compile(
            rf"\b(?:(?P<lead>when)\s+{_DOC_MID}\s+)?first\s+came\s+into\s+(?:force|effect)\b",
            re.I,
        ),
        lambda g: ("after_change", 0, None, None),
    ),
]


def _mon(token: str) -> int:
    t = token.lower().rstrip(".")
    if t in MONTHS:
        return MONTHS[t]
    return MONTHS[t[:3]]


def _period(today: date, unit: str, offset: int) -> tuple[date, date]:
    if unit == "year":
        y = today.year + offset
        return date(y, 1, 1), date(y, 12, 31)
    if unit == "month":
        idx = today.year * 12 + today.month - 1 + offset
        y, m = divmod(idx, 12)
        return date(y, m + 1, 1), _month_end(y, m + 1)
    start = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    return start, start + timedelta(days=6)
