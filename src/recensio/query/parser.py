"""QueryParser: what a query asks, when, about what, and in how many parts.

    parser = QueryParser(extractor=my_extractor, lexicon=my_lexicon,
                         hierarchy=[PrefixHierarchy("code", (4, 2))])
    q = parser.parse("What changed in R7 between Jan 2025 and March 2026?")
    q.intent        # "compare_versions"
    q.entities      # ["rule:R7"]
    q.time          # [TimeExpr(kind="range", start=2025-01-01, end=2026-03-31)]
    q.sub_queries   # R7 at the start, R7 at the end, then a compare step

Everything is rule-based and deterministic. Three hooks take a model when
there is one (none is shipped):

- `classifier(text, parsed) -> (intent, confidence) | None`: consulted when
  the rules are unsure (confidence below `classifier_threshold`);
- `decomposer(text, parsed) -> list[SubQuery] | None`: replaces the
  rule-based split when it returns something;
- `change_dates(document) -> list[date] | None`: resolves "before <doc>
  changed" synchronously; otherwise call `resolve_relative(parsed, ledger)`.

With `morphology=True`, each content word also expands to its light
inflections ("refund" -> "refunds", "refunds" -> "refund"), weighted
`morphology_weight` (0.7): a query-side stand-in for stemming, since the
index is not touched.
"""

import contextlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable, Iterable, Literal, Sequence

from recensio import tracing
from recensio.extract import QUERY, EntityExtractor
from recensio.lifecycle import is_published
from recensio.query.lexicon import Expansion, HierarchyExpander, Lexicon
from recensio.query.timeparse import TimeExpr, TimeParser, add_months
from recensio.retrieval.bm25 import STOP, Tokenizer

Intent = Literal["lookup", "compare_versions", "explain", "search"]
INTENTS: tuple[str, ...] = ("lookup", "compare_versions", "explain", "search")

QUESTION_WORDS = frozenset(
    {
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "when",
        "where",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "does",
        "do",
        "did",
        "can",
        "could",
        "should",
        "would",
        "will",
        "shall",
        "may",
        "might",
        "must",
        "show",
        "list",
        "give",
        "find",
        "tell",
        "me",
        "i",
        "we",
        "you",
        "please",
        "also",
    }
)


@dataclass
class SubQuery:
    id: str
    text: str
    role: str = "retrieve"  # "retrieve" | "compare" | "combine"
    depends_on: list[str] = field(default_factory=list)
    as_of: date | None = None
    time: TimeExpr | None = None
    entities: list[str] = field(default_factory=list)


@dataclass
class ParsedQuery:
    raw: str
    text: str  # NFC, whitespace collapsed, case kept
    normalised: str  # and case-folded
    tokens: list[str]
    entities: list[str] = field(default_factory=list)
    time: list[TimeExpr] = field(default_factory=list)
    intent: str = "search"
    intent_confidence: float = 0.5
    intent_source: str = "rules"
    expansions: list[Expansion] = field(default_factory=list)
    sub_queries: list[SubQuery] = field(default_factory=list)
    residual: str = ""  # the text with time expressions taken out
    today: date | None = None  # the parser's `today`, if it was given one

    @property
    def as_of(self) -> date | None:
        """The date to answer at: the first time expression that names one."""
        for t in self.time:
            if t.as_of is not None:
                return t.as_of
        return None

    @property
    def latest(self) -> bool:
        return any(t.kind == "latest" for t in self.time)

    @property
    def unresolved(self) -> list[TimeExpr]:
        return [t for t in self.time if not t.resolved]

    def expanded_text(self, min_weight: float = 0.0, *, residual: bool = False) -> str:
        """The query plus its expansions (each once), for a text retriever."""
        base = self.residual if residual and self.residual else self.text
        extra = [e.term for e in self.expansions if e.weight >= min_weight]
        return " ".join([base, *extra]).strip()

    def weighted_terms(self, tokenizer: Tokenizer | None = None) -> dict[str, float]:
        """token -> weight: 1.0 for the query's own, the best expansion weight
        otherwise. For a retriever that can weight terms."""
        tok = tokenizer or Tokenizer()
        out = dict.fromkeys(self.tokens, 1.0)
        for e in self.expansions:
            for t in tok(e.term):
                out[t] = max(out.get(t, 0.0), e.weight)
        return out


Classifier = Callable[[str, ParsedQuery], "tuple[str, float] | None"]
Decomposer = Callable[[str, ParsedQuery], "list[SubQuery] | None"]
ChangeDates = Callable[[str], "Sequence[date] | None"]

_COMPARE = re.compile(
    r"\b(compare[ds]?|comparison|differen(?:ce|ces|t)|differs?|diff|change|changed|changes|"
    r"what'?s new|versus|vs\.?|before and after|old and new|previous (?:version|text)|"
    r"amended|amendments?|revised|revisions?)\b",
    re.I,
)
_VERSIONISH = re.compile(
    r"\b(version|versions|changed|changes|amend\w*|revis\w*|update[ds]?|new|old|previous|"
    r"earlier|now|then|wording|text)\b",
    re.I,
)
_EXPLAIN = re.compile(
    r"^\s*(why|how come|explain|justify)\b|\b(why|explain|explanation|reason(?:ing)?|"
    r"rationale|what does .{1,60} mean|meaning of|how does .{1,60} work|purpose of)\b",
    re.I,
)
_LOOKUP_LEAD = re.compile(
    r"^\s*(what(?:'s| is| was| are| were)?|show(?: me)?|get|give(?: me)?|look ?up|find|"
    r"display|open|which)\b",
    re.I,
)
_SPLIT_HARD = re.compile(r"\?\s+(?=\S)|;\s*")
_SPLIT_AND = re.compile(r",?\s+(?:and|and also|also|then|and then|plus)\s+", re.I)
_ANAPHORA = re.compile(
    r"^\s*(?:then\b|and then\b)|\b(it|its|they|them|their|that one|this one|the same|"
    r"that rule|this rule|those|these|the former|the latter)\b",
    re.I,
)
_VS = re.compile(r"\s+(?:vs\.?|versus|compared (?:to|with)|against)\s+", re.I)
_BETWEEN = re.compile(
    r"\b(?:compare|difference between|differences between|diff between)\s+(.+?)\s+"
    r"(?:and|with|to)\s+(.+?)\s*\??$",
    re.I,
)


_CONNECTORS = frozenset(
    {
        "between",
        "from",
        "and",
        "to",
        "the",
        "a",
        "version",
        "versions",
        "of",
        "in",
        "vs",
        "versus",
        "with",
        "or",
    }
)


_TALK = frozenset(
    {
        "say",
        "says",
        "said",
        "state",
        "states",
        "stated",
        "read",
        "reads",
        "mean",
        "means",
    }
)


def _core(text: str) -> str:
    """The words that name the subject, case kept: what each version step
    retrieves once the time and comparison words are gone."""
    seen: set[str] = set()
    out = []
    for raw in text.split():
        w = raw.strip(" ,?.;:!")
        low = w.lower()
        if (
            not w
            or low in _CONNECTORS
            or low in QUESTION_WORDS
            or low in STOP
            or low in _TALK
            or low in seen
        ):
            continue
        seen.add(low)
        out.append(w)
    return " ".join(out)


def variants(word: str) -> list[str]:
    """Light, conservative English inflections of one word: plural and
    singular, and the base of -ed / -ing forms. No dictionary, no model."""
    w = word.lower()
    if not w.isalpha() or len(w) < 4:
        return []
    out: list[str] = []
    if w.endswith("ies") and len(w) > 4:
        out.append(w[:-3] + "y")
    elif w.endswith(("ches", "shes", "sses", "xes", "zes")):
        out.append(w[:-2])
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        out.append(w[:-1])
    elif w.endswith("ing") and len(w) > 5:
        out += [w[:-3], w[:-3] + "e"]
    elif w.endswith("ed") and len(w) > 4:
        out += [w[:-2], w[:-1]]
    else:
        out.append(w + ("es" if w.endswith(("ch", "sh", "x", "z", "s")) else "s"))
    return [v for v in out if v != w and len(v) >= 3]


def normalise_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


class QueryParser:
    def __init__(
        self,
        *,
        extractor: EntityExtractor | None = None,
        lexicon: Lexicon | None = None,
        hierarchy: Iterable[HierarchyExpander] = (),
        tokenizer: Tokenizer | None = None,
        classifier: Classifier | None = None,
        classifier_threshold: float = 0.75,
        decomposer: Decomposer | None = None,
        change_dates: ChangeDates | None = None,
        today: date | None = None,
        day_first: bool = True,
        lookup_max_terms: int = 3,
        morphology: bool = False,
        morphology_weight: float = 0.7,
    ) -> None:
        self.extractor = extractor
        self.lexicon = lexicon
        self.hierarchy = list(hierarchy)
        self.tokenizer = tokenizer or Tokenizer()
        self.classifier = classifier
        self.classifier_threshold = classifier_threshold
        self.decomposer = decomposer
        self.change_dates = change_dates
        self.today = today
        self.time_parser = TimeParser(today=today, day_first=day_first)
        self.lookup_max_terms = lookup_max_terms
        self.morphology = morphology
        self.morphology_weight = morphology_weight

    # -- pieces ---------------------------------------------------------------------

    def entities(self, text: str) -> list[str]:
        if self.extractor is None:
            return []
        seen: list[str] = []
        for m in self.extractor.extract(text, QUERY).mentions:
            if m.entity not in seen:
                seen.append(m.entity)
        return seen

    def _hierarchy(self, entities: Sequence[str]) -> list[Expansion]:
        out: list[Expansion] = []
        seen = set(entities)
        for expander in self.hierarchy:
            for entity in entities:
                for above, weight in expander.expand(entity):
                    if above in seen:
                        continue
                    seen.add(above)
                    text_of = getattr(expander, "text", None)
                    term = text_of(above) if text_of else above.split(":", 1)[-1]
                    out.append(
                        Expansion(term, min(weight, 0.99), "hierarchy", entity, above)
                    )
        return out

    def _inflections(self, tokens: Sequence[str], own: set[str]) -> list[Expansion]:
        out, seen = [], set(own)
        for t in tokens:
            if t in STOP or t in QUESTION_WORDS:
                continue
            for v in variants(t):
                if v not in seen:
                    seen.add(v)
                    out.append(Expansion(v, self.morphology_weight, "morphology", t))
        return out

    def _resolve_changes(self, exprs: list[TimeExpr]) -> list[TimeExpr]:
        if self.change_dates is None:
            return exprs
        out = []
        for t in exprs:
            if t.kind in ("before_change", "after_change") and t.document:
                dates = self.change_dates(t.document)
                if dates:
                    got = resolve_change(t, dates, today=self.today)
                    if got.resolved:
                        out.append(got)
                        continue
            out.append(t)
        return out

    @staticmethod
    def _residual(text: str, exprs: Sequence[TimeExpr]) -> str:
        out, last = [], 0
        for t in sorted(exprs, key=lambda x: x.span[0]):
            out.append(text[last : t.span[0]])
            last = t.span[1]
        out.append(text[last:])
        text = " ".join(" ".join(out).split())
        return re.sub(r"\s+([,.;:?!])", r"\1", text).strip(" ,")

    def _content(self, tokens: Sequence[str], entities: Sequence[str]) -> list[str]:
        codes = {e.split(":", 1)[-1].lower() for e in entities}
        return [
            t
            for t in tokens
            if t not in QUESTION_WORDS
            and t not in STOP
            and t.replace(".", "") not in codes
            and t not in codes
        ]

    def intent_of(self, parsed: ParsedQuery) -> tuple[str, float]:
        rest = parsed.residual
        versions_named = sum(1 for t in parsed.time if t.kind != "latest")
        compare = _COMPARE.search(rest)
        if compare and (versions_named >= 2 or _VERSIONISH.search(rest)):
            return "compare_versions", 0.9
        if compare and any(t.kind == "after" for t in parsed.time):
            return "compare_versions", 0.85
        if versions_named >= 2 and re.search(r"\b(and|vs\.?|versus|or)\b", rest, re.I):
            return "compare_versions", 0.7
        relative = any(t.kind in ("before_change", "after_change") for t in parsed.time)
        if relative and (compare or parsed.latest):
            return "compare_versions", 0.8
        if _EXPLAIN.search(rest):
            return "explain", 0.85
        content = self._content(self.tokenizer(rest), parsed.entities)
        if parsed.entities and len(content) <= self.lookup_max_terms:
            return "lookup", 0.85 if len(content) <= 1 else 0.7
        if _LOOKUP_LEAD.search(rest) and len(content) <= 2:
            return "lookup", 0.6
        if compare:
            return "search", 0.5  # a comparison, but not of versions: unsure
        return "search", 0.6

    # -- sub-queries ----------------------------------------------------------------

    def split(self, parsed: ParsedQuery) -> list[SubQuery]:
        text = parsed.text
        if parsed.intent == "compare_versions":
            return self._version_steps(parsed)
        m = _BETWEEN.search(text)
        parts = None
        if m:
            parts = [m.group(1), m.group(2)]
        elif _VS.search(text):
            parts = _VS.split(text, maxsplit=1)
        if parts and all(self._content(self.tokenizer(p), []) for p in parts):
            subs = [self._sub(f"q{i}", p.strip(" ?")) for i, p in enumerate(parts, 1)]
            subs.append(
                SubQuery(f"q{len(subs) + 1}", text, "compare", [s.id for s in subs])
            )
            return subs
        pieces = [p for p in _SPLIT_HARD.split(text) if p.strip()]
        out: list[SubQuery] = []
        for piece in pieces:
            for clause in self._split_and(piece):
                sub = self._sub(f"q{len(out) + 1}", clause.strip(" ?"))
                if out and _ANAPHORA.search(clause):
                    sub.depends_on = [out[-1].id]
                out.append(sub)
        return out if len(out) > 1 else []

    def _split_and(self, piece: str) -> list[str]:
        """Split on "and"/"then" only between two clauses that each ask
        something: the right side opens with a question word or verb, or both
        sides name an entity of their own."""
        out = [piece]
        while True:
            last = out[-1]
            done = True
            for m in _SPLIT_AND.finditer(last):
                left, right = last[: m.start()], last[m.end() :]
                if not left.strip() or not right.strip():
                    continue
                first = right.split()[0].lower().strip(",")
                lc = self._content(self.tokenizer(left), [])
                rc = self._content(self.tokenizer(right), [])
                le, re_ = self.entities(left), self.entities(right)
                asks = first in QUESTION_WORDS or (le and re_ and set(le) != set(re_))
                if asks and len(lc) >= 1 and len(rc) >= 1:
                    out[-1:] = [left, right]
                    done = False
                    break
            if done:
                return out

    def _sub(self, sid: str, text: str) -> SubQuery:
        exprs = self._resolve_changes(self.time_parser.parse(text))
        as_of = next((t.as_of for t in exprs if t.as_of is not None), None)
        return SubQuery(
            sid,
            text,
            as_of=as_of,
            time=exprs[0] if exprs else None,
            entities=self.entities(text),
        )

    def _version_steps(self, parsed: ParsedQuery) -> list[SubQuery]:
        base = _core(_COMPARE.sub(" ", parsed.residual)) or parsed.text
        points: list[TimeExpr] = []
        for t in parsed.time:
            if t.kind == "range" and t.modifier == "between" and t.start and t.end:
                points.append(t.shifted(kind="point", as_of=t.start))
                points.append(t.shifted(kind="point", as_of=t.end))
            elif t.kind == "after" and t.start:
                points.append(t.shifted(as_of=t.start - timedelta(days=1)))
                points.append(TimeExpr("latest", "latest", t.span, as_of=self.today))
            elif t.kind == "before_change" and not parsed.latest:
                points.append(t)
                points.append(TimeExpr("latest", "latest", t.span, as_of=self.today))
            else:
                points.append(t)
        if len(points) < 2:
            return []
        subs = [
            SubQuery(
                f"q{i}",
                base,
                as_of=p.as_of,
                time=p,
                entities=list(parsed.entities),
            )
            for i, p in enumerate(points[:4], 1)
        ]
        subs.append(
            SubQuery(f"q{len(subs) + 1}", parsed.text, "compare", [s.id for s in subs])
        )
        return subs

    # -- all ------------------------------------------------------------------------

    def parse(self, query: str) -> ParsedQuery:
        if not tracing.enabled():
            return self._parse(query)
        query_in = {"query": query} if tracing.captures("retrieval") else None
        with tracing.span("recensio.query.parse", "span", None, query_in) as s:
            parsed = self._parse(query)
            attrs = {
                "intent": parsed.intent,
                "intent_confidence": parsed.intent_confidence,
                "intent_source": parsed.intent_source,
                "entities": len(parsed.entities),
                "time_expressions": len(parsed.time),
                "as_of": parsed.as_of,
                "unresolved": len(parsed.unresolved),
                "expansions": len(parsed.expansions),
                "sub_queries": len(parsed.sub_queries),
            }
            tracing.set_attrs(s, attrs)
            out: dict[str, Any] = {
                "intent": parsed.intent,
                "as_of": parsed.as_of,
                "time": [
                    {"kind": t.kind, "as_of": t.as_of, "resolved": t.resolved}
                    for t in parsed.time
                ],
            }
            if tracing.captures("retrieval"):
                out["entities"] = list(parsed.entities)
                out["expansions"] = [e.term for e in parsed.expansions]
                out["sub_queries"] = [q.text for q in parsed.sub_queries]
            tracing.set_io(s, "output", out)
            return parsed

    def _parse(self, query: str) -> ParsedQuery:
        text = normalise_text(query)
        exprs = self._resolve_changes(self.time_parser.parse(text))
        entities = self.entities(text)
        parsed = ParsedQuery(
            raw=query,
            text=text,
            normalised=text.casefold(),
            tokens=self.tokenizer(text),
            entities=entities,
            time=exprs,
            residual=self._residual(text, exprs),
            today=self.today,
        )
        expansions = self.lexicon.expand(text) if self.lexicon else []
        own = set(parsed.tokens)
        if self.morphology:
            expansions += self._inflections(parsed.tokens, own)
        expansions += [
            e
            for e in self._hierarchy(entities)
            if not set(self.tokenizer(e.term)) <= own
        ]
        parsed.expansions = expansions
        parsed.intent, parsed.intent_confidence = self.intent_of(parsed)
        if (
            self.classifier is not None
            and parsed.intent_confidence < self.classifier_threshold
        ):
            got = self.classifier(text, parsed)
            if got is not None and got[0] in INTENTS:
                parsed.intent, parsed.intent_confidence = got
                parsed.intent_source = "classifier"
        subs = self.decomposer(text, parsed) if self.decomposer is not None else None
        parsed.sub_queries = subs if subs is not None else self.split(parsed)
        return parsed


def resolve_change(
    t: TimeExpr,
    dates: Sequence[date],
    *,
    today: date | None = None,
    first: date | None = None,
) -> TimeExpr:
    """Resolve a before_change / after_change expression from a document's
    change dates (the effective dates of its versions after the first).

    The change is the one `t` names (`t.change`, `t.year`; by default the
    latest). "before" it: the day before; "after" it: that day; with
    `t.shift`, that change moved by the shift instead ("a year after its
    first amendment"). `t.change == 0` is the document's first version and
    needs `first`, its effective date. With `today`, only changes on or
    before it count (a change dated later had not happened yet). If the
    change cannot be found, `t` comes back unresolved."""
    seen = sorted(d for d in dates if today is None or d <= today)
    event: date | None = None
    if t.change == 0:
        if first is not None and (today is None or first <= today):
            event = first
    elif t.year is not None:
        event = next((d for d in seen if d.year == t.year), None)
    elif t.change is not None and t.change > 0:
        event = seen[t.change - 1] if t.change <= len(seen) else None
    else:
        back = -(t.change or -1)
        event = seen[-back] if 0 < back <= len(seen) else None
    if event is None:
        return t
    if t.shift:
        months, days = t.shift
        d = add_months(event, months) + timedelta(days=days)
    elif t.kind == "before_change" and t.change != 0:
        d = event - timedelta(days=1)
    else:
        d = event
    if t.kind == "before_change":
        return t.shifted(end=d, as_of=d, resolved=True)
    return t.shifted(start=d, as_of=d, resolved=True)


async def resolve_relative(
    parsed: ParsedQuery,
    ledger: Any,
    scope: str | None = None,
    *,
    today: date | None = None,
) -> ParsedQuery:
    """Resolve the times a document's history names ("before X changed",
    "just before it was last amended", "two amendments ago", "a year after
    its first amendment", "the original version") against a ledger: the
    change dates are the effective dates of its published versions after
    the first.

    The document is the one the phrase names, found by id or key, then by a
    unique match of its key or title, then by the one title or key the name
    holds. For a pronoun or no name ("before the last change"), it is the
    single document whose title or key the question names elsewhere (quoted
    passages aside); with none or several, the expression stays unresolved.

    Only changes on or before `today` count ("before it was last amended",
    asked on 1 January 2009, means the last change before that day, not one
    made in 2013). `today` defaults to the parser's (`parsed.today`); with
    neither, every change counts, as before."""
    today = today or parsed.today
    replaced: dict[int, TimeExpr] = {}
    for i, t in enumerate(parsed.time):
        if t.resolved or t.kind not in ("before_change", "after_change"):
            continue
        if t.document:
            doc = await _find_document(ledger, t.document, scope)
        else:
            doc = await _named_document(ledger, parsed.text, scope)
        if doc is None:
            continue
        published = [v for v in await ledger.versions(doc.id, scope) if is_published(v)]
        changes = [v.effective_from for v in published if v.parents]
        first = min((v.effective_from for v in published), default=None)
        got = resolve_change(t, changes, today=today, first=first)
        if not got.resolved:
            continue
        got.document = doc.key
        replaced[id(t)] = got
        parsed.time[i] = got
    if replaced:
        done = list(replaced.values())
        for sub in parsed.sub_queries:
            if sub.time is None or sub.time.resolved:
                continue
            match = replaced.get(id(sub.time))
            if match is None and sub.time.document:
                ref = sub.time.document.lower()
                match = next(
                    (
                        t
                        for t in done
                        if t.kind == sub.time.kind
                        and (t.document or "").lower().endswith(ref.split(":")[-1])
                    ),
                    None,
                )
            if match is None:
                match = next(
                    (
                        t
                        for t in done
                        if t.kind == sub.time.kind and t.text == sub.time.text
                    ),
                    None,
                )
            if match is not None:
                sub.time, sub.as_of = match, match.as_of
    return parsed


_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”")


def _names(doc: Any) -> list[str]:
    key = doc.key or ""
    return [n for n in dict.fromkeys([doc.title or "", key, key.split(":")[-1]]) if n]


def _mentions(docs: Sequence[Any], text: str) -> Any:
    """The single document whose title or key `text` names; a name inside a
    longer name that is also matched ("Part 1" in "Part 10") does not count."""
    low = text.casefold()
    spans: list[tuple[int, int, Any]] = []
    for d in docs:
        for name in _names(d):
            pat = rf"(?<!\w){re.escape(name.casefold())}(?!\w)"
            spans += [(m.start(), m.end(), d) for m in re.finditer(pat, low)]
    kept = {
        id(d): d
        for s, e, d in spans
        if not any(
            (s2 <= s and e <= e2) and (e2 - s2) > (e - s) and d2 is not d
            for s2, e2, d2 in spans
        )
    }
    return next(iter(kept.values())) if len(kept) == 1 else None


async def _named_document(ledger: Any, text: str, scope: str | None) -> Any:
    """The one document the question names (quoted passages aside)."""
    return _mentions(await ledger.documents(scope), _QUOTED.sub(" ", text))


async def _find_document(ledger: Any, ref: str, scope: str | None) -> Any:
    # Not found by id or key: fall back to a search, then to the one
    # document whose title or key the reference holds.
    with contextlib.suppress(Exception):
        return await ledger.get_document(ref, scope)
    candidates = await ledger.documents(scope, q=ref)
    if len(candidates) == 1:
        return candidates[0]
    exact = [d for d in candidates if d.key.split(":")[-1].lower() == ref.lower()]
    if len(exact) == 1:
        return exact[0]
    titled = [d for d in candidates if (d.title or "").casefold() == ref.casefold()]
    if len(titled) == 1:
        return titled[0]
    return _mentions(await ledger.documents(scope), ref)
