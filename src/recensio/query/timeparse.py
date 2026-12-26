"""Time expressions in a query, resolved to as_of dates and ranges.

    "on 31 Jan 2026", "2026-01-31", "31/01/2026"   point        as_of = that day
    "in March 2025", "Q1 2025", "in 2025"          range        as_of = its last day
    "before 1 March 2026"                          before       as_of = the day before
    "after 1 March 2026", "since 2025"             after        start = the date
    "between Jan 2025 and Mar 2026", "from X to Y" range
    "latest", "current", "now", "today"            latest       as_of = today
    "yesterday", "last month", "last year"         point/range  relative to today
    "before D31 changed", "before the last change to the refund policy"
                                                   before_change  needs the ledger
                                                   (see `resolve_relative`)

Numeric dates are day-first by default (31/01/2026); pass `day_first=False`
for month-first. A bare year counts only after a preposition ("in 2025",
"since 2024") or before "version", so codes such as 2009 or 4100 are never
read as years.
"""

import calendar
import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Literal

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
    _CHANGE = re.compile(
        r"\b(before|after|since)\s+"
        r"(?:the\s+(?:last|latest|most recent)\s+(?:change|revision|amendment|update)\s+(?:to|of|in)\s+(?P<a>.+?)"
        r"|(?P<b>.+?)\s+(?:was\s+|were\s+|got\s+)?(?:changed|revised|amended|updated))"
        r"(?=$|[?.,;!]|\s+(?:and|or|but|vs|versus|compared)\b)",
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

    # -- all ----------------------------------------------------------------------

    def parse(self, text: str) -> list[TimeExpr]:
        today = self.today or date.today()
        exprs: list[TimeExpr] = []
        used: list[tuple[int, int]] = []

        def free(s: int, e: int) -> bool:
            return not any(s < ue and us < e for us, ue in used)

        for m in self._CHANGE.finditer(text):
            doc = (m.group("a") or m.group("b") or "").strip()
            doc = re.sub(r"^(?:the|a|an)\s+", "", doc, flags=re.I)
            if not doc or self._absolute(doc) or _NOT_A_DOC.search(doc):
                continue
            prep = m.group(1).lower()
            kind: Kind = "before_change" if prep == "before" else "after_change"
            s, e = m.span()
            exprs.append(
                TimeExpr(
                    m.group(0),
                    kind,
                    (s, e),
                    document=doc,
                    resolved=False,
                    modifier=prep,
                )
            )
            used.append((s, e))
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


_NOT_A_DOC = re.compile(
    r"\b(?:19|20)\d{2}\b|\b(?:what|which|how|when|where|who|why|it|they|this|that)\b",
    re.I,
)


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
