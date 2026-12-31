"""Timeline lint: problems in a ledger's history that resolve hides.

`ledger.lint(scope=None)` runs every registered rule over each document the
scope sees and returns a list of `Finding`s: the rule, a severity, the
documents and versions involved, what happens because of it and how to fix
it. The built-in rules (`LintRule`):

| Rule | Severity | Finds |
|---|---|---|
| `same_effective_date` | warning | two live versions of one line in force from the same date, neither descending from the other: precedence picks one and the other never applies from then on |
| `never_in_force` | warning | a live version that resolve never chooses, on any date, at any moment since it was published (only in imported histories, or ones written with clocks that disagree) |
| `pin_on_withdrawn` | error | a decision pinned a version that was later withdrawn |
| `stale_draft` | info | a draft older than the retention policy's `drafts_after_days`, which compaction removes |
| `stale_link` | warning | a link pinned to a version of its target that is no longer the one in force today |
| `slot_conflict` | warning | a document and a document it links to give different values for the same slot today |
| `ended_in_use` | warning | a document with nothing in force since it expired, that documents in force still link to |

The link, slot and expiry rules read the timeline as it stands today (the
ledger's clock) in the linted scope.

Rules are a registry, like telemetry backends: subclass `TimelineRule`
and either pass an instance to `lint(rules=[...])` or register it under a
name with `register_rule`, after which the name works too and `lint` runs
it by default.

    class NoNotes(TimelineRule):
        name = "no_note"
        severity = Severity.INFO
        async def check(self, ctx):
            for v in ctx.versions.values():
                if not v.note:
                    yield ctx.finding(self, [v], f"v{v.number} has no note", "say why")

    register_rule(NoNotes)
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, AsyncIterator, Iterable, Sequence

from recensio.dag import LedgerError, ancestors
from recensio.lifecycle import is_draft, is_live
from recensio.links import StaleLink as _Stale
from recensio.model import Document, Pin, Slot, Version
from recensio.resolve import boundaries, choose, precedence
from recensio.retention import RetentionPolicy

if TYPE_CHECKING:  # pragma: no cover
    from recensio.ledger import Ledger

__all__ = [
    "Finding",
    "LintContext",
    "LintRule",
    "NeverInForce",
    "PinOnWithdrawn",
    "EndedInUse",
    "SameEffectiveDate",
    "Severity",
    "SlotConflict",
    "StaleDraft",
    "StaleLink",
    "TimelineRule",
    "get_rule",
    "lint",
    "register_rule",
    "resolve_rules",
    "rule_names",
]


class LintRule(str, Enum):
    """The built-in rules. A str, so "stale_draft" and LintRule.STALE_DRAFT
    are equal; a host's own rules use their own names."""

    SAME_EFFECTIVE_DATE = "same_effective_date"
    NEVER_IN_FORCE = "never_in_force"
    PIN_ON_WITHDRAWN = "pin_on_withdrawn"
    STALE_DRAFT = "stale_draft"
    STALE_LINK = "stale_link"
    SLOT_CONFLICT = "slot_conflict"
    ENDED_IN_USE = "ended_in_use"

    def __str__(self) -> str:
        return self.value


class Severity(str, Enum):
    ERROR = "error"  # an answer or a decision is wrong because of it
    WARNING = "warning"  # an answer is probably not what was meant
    INFO = "info"  # housekeeping

    def __str__(self) -> str:
        return self.value


_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


@dataclass(frozen=True)
class Finding:
    """One problem: which rule found it, how bad it is, what it involves
    (document keys, version ids), what happens because of it and how to fix it."""

    rule: LintRule | str
    severity: Severity
    documents: tuple[str, ...]
    versions: tuple[str, ...]
    message: str
    hint: str


@dataclass
class LintContext:
    """One document as the linted scope sees it: its versions (global and
    the scope's overlays, drafts and withdrawn ones included) and its pins."""

    ledger: "Ledger"
    scope: str | None
    now: datetime
    policy: RetentionPolicy
    document: Document
    versions: dict[str, Version]
    pins: list[Pin] = field(default_factory=list)

    def finding(
        self,
        rule: "TimelineRule",
        versions: Iterable[Version],
        message: str,
        hint: str,
    ) -> Finding:
        """A finding of `rule` about this document and `versions`."""
        return Finding(
            rule=rule.name,
            severity=rule.severity,
            documents=(self.document.key,),
            versions=tuple(v.id for v in versions),
            message=message,
            hint=hint,
        )


class TimelineRule(ABC):
    """A check over one document's timeline.

    Set `name` and `severity`, and implement `check` as an async generator
    (or an async function returning an iterable) of findings; `ctx.finding`
    builds one. A rule can read other documents through `ctx.ledger`.
    """

    name: LintRule | str = ""
    severity: Severity = Severity.WARNING

    @abstractmethod
    def check(self, ctx: LintContext) -> Any:
        """The findings for `ctx.document`."""

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


def _line(v: Version) -> str:
    return f"v{v.number}" + (f" (scope {v.scope})" if v.scope else "")


def _live_lines(ctx: LintContext) -> dict[str | None, list[Version]]:
    """The live versions of each line (global, or one scope's overlay)."""
    lines: dict[str | None, list[Version]] = {}
    for v in ctx.versions.values():
        if is_live(v):
            lines.setdefault(v.scope, []).append(v)
    return lines


class SameEffectiveDate(TimelineRule):
    """Two live versions of one line in force from the same date, where
    neither descends from the other (so neither is a correction of the
    other). Resolve takes the one with the higher precedence (published
    later, then the higher number) from that date on; the other never
    applies from the moment the winner was published."""

    name = LintRule.SAME_EFFECTIVE_DATE
    severity = Severity.WARNING

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        for line in _live_lines(ctx).values():
            by_date: dict[date, list[Version]] = {}
            for v in line:
                by_date.setdefault(v.effective_from, []).append(v)
            for on, group in sorted(by_date.items()):
                if len(group) < 2:
                    continue
                winner = max(group, key=precedence)
                above = ancestors(ctx.versions, winner.id)
                for v in sorted(group, key=lambda x: x.number):
                    if v.id in above or winner.id in ancestors(ctx.versions, v.id):
                        continue
                    why = (
                        "published later"
                        if v.published_at != winner.published_at
                        else "the higher number"
                    )
                    yield ctx.finding(
                        self,
                        [v, winner],
                        f"{_line(v)} and {_line(winner)} of {ctx.document.key!r} are "
                        f"both in force from {on.isoformat()} and neither descends "
                        f"from the other. {_line(winner)} wins ({why}), so "
                        f"{_line(v)} does not apply on any date from "
                        f"{on.isoformat()}, as known now.",
                        f"If {_line(winner)} replaces {_line(v)}, record it as an "
                        f"edit of it (parent={_line(v)}); if both should apply, "
                        "merge them; if one is a mistake, withdraw it.",
                    )


class NeverInForce(TimelineRule):
    """A live version that `resolve.choose` never chooses (alone or as the
    other line of an overlay merge), on any date it could change on, at any
    moment from its publication: other versions supersede it everywhere.
    The search for a version stops at the first point where it is chosen,
    which for most is the first one checked (its own date, the moment it was
    published), so it stays cheap per document."""

    name = LintRule.NEVER_IN_FORCE
    severity = Severity.WARNING

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        vmap, scope = ctx.versions, ctx.scope
        moments = sorted(
            {t for v in vmap.values() for t in (v.published_at, v.withdrawn_at) if t}
        )
        for v in sorted(vmap.values(), key=lambda x: x.number):
            if not is_live(v) or self._ever_chosen(v, vmap, scope, moments):
                continue
            now = choose(vmap, v.effective_from, scope)
            over = [now.primary] if now else []
            names = ", ".join(_line(w) for w in over) or "another version"
            yield ctx.finding(
                self,
                [v, *over],
                f"{_line(v)} of {ctx.document.key!r} (in force from "
                f"{v.effective_from.isoformat()}) has never applied: on every "
                "date since, at every moment since it was published, resolve "
                f"chose another version ({names} on "
                f"{v.effective_from.isoformat()}, as known now).",
                "If it corrects an earlier period, give it the effective date of "
                "that period, or merge it into the version that supersedes it; "
                "if it is not needed, withdraw it.",
            )

    @staticmethod
    def _ever_chosen(
        v: Version,
        vmap: dict[str, Version],
        scope: str | None,
        moments: Sequence[datetime],
    ) -> bool:
        assert v.published_at is not None
        for known in (t for t in moments if t >= v.published_at):
            for on in boundaries(vmap, scope, known):
                if on < v.effective_from:
                    continue
                c = choose(vmap, on, scope, known)
                if c and v.id in (c.primary.id, c.other.id if c.other else None):
                    return True
        return False


class PinOnWithdrawn(TimelineRule):
    """A pin (a decision relied on a version) on a version that was later
    withdrawn: the decision rests on text that should never have applied."""

    name = LintRule.PIN_ON_WITHDRAWN
    severity = Severity.ERROR

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        for pin in sorted(ctx.pins, key=lambda p: p.created_at):
            v = ctx.versions.get(pin.version_id)
            if v is None or v.withdrawn_at is None:
                continue
            ref = f" ({pin.ref})" if pin.ref else ""
            why = f": {v.withdrawn_reason}" if v.withdrawn_reason else ""
            yield ctx.finding(
                self,
                [v],
                f"The pin {pin.reason!r}{ref} relies on {_line(v)} of "
                f"{ctx.document.key!r}, withdrawn on "
                f"{v.withdrawn_at.date().isoformat()}{why}.",
                "Re-check the decision against the version in force now on the "
                "same date, and pin that version.",
            )


class StaleDraft(TimelineRule):
    """A draft recorded longer ago than the retention policy keeps drafts
    (`RetentionPolicy.drafts_after_days`): compaction removes it unless it is
    pinned, so pinned drafts are left out."""

    name = LintRule.STALE_DRAFT
    severity = Severity.INFO

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        cut = ctx.policy.drafts_before(ctx.now)
        pinned = {p.version_id for p in ctx.pins}
        for v in sorted(ctx.versions.values(), key=lambda x: x.number):
            if not is_draft(v) or v.id in pinned or v.recorded_at > cut:
                continue
            days = (ctx.now - v.recorded_at).days
            yield ctx.finding(
                self,
                [v],
                f"Draft {_line(v)} of {ctx.document.key!r} was recorded {days} "
                f"days ago; compaction removes drafts older than "
                f"{ctx.policy.drafts_after_days} days.",
                "Publish it, withdraw it, or pin it to keep it.",
            )


def _slot_text(s: Slot) -> str:
    return f"{s.value} {s.unit}" if s.unit else str(s.value)


class StaleLink(TimelineRule):
    """A link in force today pinned to a version of its target that is no
    longer the one in force: the document was written against text that has
    since changed (`ledger.stale`)."""

    name = LintRule.STALE_LINK
    severity = Severity.WARNING

    def __init__(self) -> None:
        self._stale: dict[tuple, dict[str, list[_Stale]]] = {}

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        today = ctx.now.date()
        key = (ctx.scope, today)
        if key not in self._stale:  # one pass over the ledger per lint run
            by_doc: dict[str, list[_Stale]] = {}
            for s in await ctx.ledger.stale(today, ctx.scope):
                by_doc.setdefault(s.document_id, []).append(s)
            self._stale[key] = by_doc
        for s in self._stale[key].get(ctx.document.id, []):
            pinned = ctx.versions.get(s.version_id)
            now = (
                f"v{s.target_version_number} is in force instead"
                if s.target_version_number is not None
                else "nothing of it is in force"
            )
            yield ctx.finding(
                self,
                [pinned] if pinned else [],
                f"{ctx.document.key!r} v{s.version_number} links to "
                f"{s.link.target!r} ({s.link.relation}) pinned to the version it "
                f"was written against, but on {today.isoformat()} {now}.",
                f"Check {ctx.document.key!r} against {s.link.target!r} as it is "
                "now, then repin the link with set_links; or unpin it if it "
                "should follow whatever is in force.",
            )


class SlotConflict(TimelineRule):
    """A document and a document it links to (in force today) with a slot of
    the same name and different values: one of them is out of date, or the
    two documents disagree on a fact."""

    name = LintRule.SLOT_CONFLICT
    severity = Severity.WARNING

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        today = ctx.now.date()
        choice = choose(ctx.versions, today, ctx.scope)
        if choice is None or not choice.primary.links:
            return
        mine = await ctx.ledger.slots(ctx.document.id, today, ctx.scope)
        if not mine:
            return
        for link in choice.primary.links:
            try:
                theirs = await ctx.ledger.slots(link.target, today, ctx.scope)
            except LedgerError:  # no such document
                continue
            for name in sorted(mine.keys() & theirs.keys()):
                a, b = mine[name], theirs[name]
                if (a.value, a.unit) == (b.value, b.unit):
                    continue
                yield ctx.finding(
                    self,
                    [choice.primary],
                    f"{ctx.document.key!r} says {name} = {_slot_text(a)}, but "
                    f"{link.target!r}, which it {link.relation}, says "
                    f"{_slot_text(b)} (on {today.isoformat()}).",
                    f"If {ctx.document.key!r} should follow {link.target!r}, "
                    "update or clear its slot with set_slots; if they mean "
                    "different things, give one of them another name.",
                )


class EndedInUse(TimelineRule):
    """A document with nothing in force today because its last version
    expired (`on_expiry="none"`), while documents in force still link to it:
    they depend on a rule that has ended."""

    name = LintRule.ENDED_IN_USE
    severity = Severity.WARNING

    async def check(self, ctx: LintContext) -> AsyncIterator[Finding]:
        today = ctx.now.date()
        if choose(ctx.versions, today, ctx.scope) is not None:
            return
        ended = [
            v
            for v in ctx.versions.values()
            if is_live(v) and v.expires_on is not None and v.expires_on <= today
        ]
        if not ended:
            return
        last = max(ended, key=lambda v: v.expires_on or today)
        users = await ctx.ledger.backlinks(ctx.document.id, today, ctx.scope)
        if not users:
            return
        names = ", ".join(sorted({repr(b.document_key) for b in users}))
        yield ctx.finding(
            self,
            [last],
            f"{ctx.document.key!r} has had nothing in force since {_line(last)} "
            f"expired on {last.expires_on.isoformat() if last.expires_on else ''}, "
            f"but {names} still link to it.",
            "Update or unlink those documents, or extend it with set_expiry if "
            "it should still apply.",
        )


# -- registry ---------------------------------------------------------------------

_REGISTRY: dict[str, type[TimelineRule] | TimelineRule] = {}


def register_rule(
    rule: type[TimelineRule] | TimelineRule,
    name: str | None = None,
    *,
    replace: bool = False,
) -> Any:
    """Register a rule class (or instance) under `name` (default its `name`
    attribute). Returns `rule`, so it works as a class decorator."""
    key = str(name or getattr(rule, "name", ""))
    if not key:
        raise ValueError("a lint rule needs a name")
    is_rule = isinstance(rule, TimelineRule) or (
        isinstance(rule, type) and issubclass(rule, TimelineRule)
    )
    if not is_rule:
        raise TypeError(f"{rule!r} is not a TimelineRule")
    if key in _REGISTRY and not replace and _REGISTRY[key] is not rule:
        raise ValueError(f"a lint rule named {key!r} is registered")
    _REGISTRY[key] = rule
    return rule


def rule_names() -> tuple[str, ...]:
    return tuple(_REGISTRY)


def get_rule(name: str) -> TimelineRule:
    """A registered rule, by name, as an instance."""
    try:
        found = _REGISTRY[str(name)]
    except KeyError:
        raise ValueError(
            f"unknown lint rule {name!r}; registered: {rule_names()}"
        ) from None
    return found() if isinstance(found, type) else found


def resolve_rules(
    spec: Iterable[str | TimelineRule | type[TimelineRule]],
) -> tuple[TimelineRule, ...]:
    """Rule instances from names, instances or classes (order kept, repeats
    dropped)."""
    out: list[TimelineRule] = []
    seen: set[Any] = set()
    for item in spec:
        if isinstance(item, str):
            rule = get_rule(item.strip())
        elif isinstance(item, TimelineRule):
            rule = item
        elif isinstance(item, type) and issubclass(item, TimelineRule):
            rule = item()
        else:
            raise TypeError(f"{item!r} is not a rule name or TimelineRule")
        key = str(rule.name) or id(rule)
        if key not in seen:
            seen.add(key)
            out.append(rule)
    return tuple(out)


for _cls in (
    SameEffectiveDate,
    NeverInForce,
    PinOnWithdrawn,
    StaleDraft,
    StaleLink,
    SlotConflict,
    EndedInUse,
):
    register_rule(_cls)


# -- running ------------------------------------------------------------------------


async def _run(rule: TimelineRule, ctx: LintContext) -> list[Finding]:
    out = rule.check(ctx)
    if hasattr(out, "__aiter__"):
        return [f async for f in out]
    if hasattr(out, "__await__"):
        out = await out
    return list(out or ())


async def lint(
    ledger: "Ledger",
    scope: str | None = None,
    *,
    document: str | None = None,
    rules: Iterable[str | TimelineRule | type[TimelineRule]] | None = None,
    policy: RetentionPolicy | None = None,
) -> list[Finding]:
    chosen = resolve_rules(rule_names() if rules is None else rules)
    if document is not None:
        docs = [await ledger.get_document(document, scope)]
    else:
        docs = await ledger.documents(scope)
    now = ledger.clock()
    policy = policy or RetentionPolicy()
    out: list[Finding] = []
    for doc in docs:
        versions = await ledger.versions(doc.id, scope)
        ctx = LintContext(
            ledger=ledger,
            scope=scope,
            now=now,
            policy=policy,
            document=doc,
            versions={v.id: v for v in versions},
            pins=await ledger.pins(doc.id),
        )
        for rule in chosen:
            out += await _run(rule, ctx)
    return sorted(out, key=lambda f: (_ORDER.get(f.severity, 3), f.documents))
