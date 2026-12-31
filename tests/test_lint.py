from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import Ledger, Lines, MemoryStore, RetentionPolicy
from recensio.lint import (
    _REGISTRY,
    Finding,
    LintRule,
    NeverInForce,
    Severity,
    TimelineRule,
    get_rule,
    register_rule,
    resolve_rules,
    rule_names,
)

D = date


class Clock:
    """A clock that moves one day per call, so every write has its own day."""

    def __init__(self) -> None:
        self.t = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.t += timedelta(days=1)
        return self.t


async def pricing():
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=Clock())
    doc, v1 = await ledger.create_document(
        "pricing",
        "Pricing",
        "Price: 10 EUR.\nSupport: email.",
        effective_from=D(2026, 1, 1),
    )
    v2 = await ledger.ingest(
        doc.id, "Price: 10 EUR.\nSupport: chat.", effective_from=D(2026, 3, 1)
    )
    return ledger, doc, v1, v2


def rules_of(findings: list[Finding]) -> list[str]:
    return [str(f.rule) for f in findings]


async def test_a_clean_timeline_has_no_findings():
    ledger, doc, v1, v2 = await pricing()
    # a backdated correction branched from what it corrects is not a conflict
    await ledger.ingest(
        doc.id,
        "Price: 12 EUR.\nSupport: email.",
        effective_from=D(2026, 1, 1),
        parent=v1.id,
        branch=True,
    )
    assert await ledger.lint() == []


async def test_same_effective_date_names_the_winner():
    ledger, doc, v1, v2 = await pricing()
    v3 = await ledger.ingest(
        doc.id,
        "Price: 11 EUR.\nSupport: email.",
        effective_from=D(2026, 3, 1),
        parent=v1.id,
        branch=True,
    )
    (f,) = await ledger.lint()
    assert f.rule == LintRule.SAME_EFFECTIVE_DATE and f.rule == "same_effective_date"
    assert f.severity is Severity.WARNING
    assert f.documents == ("pricing",)
    assert f.versions == (v2.id, v3.id)
    assert "v3 wins (published later)" in f.message
    assert "2026-03-01" in f.message and "merge" in f.hint
    # a later edit of the winner, on the same date, is a correction
    await ledger.ingest(
        doc.id, "Price: 11 EUR.\nSupport: phone.", effective_from=D(2026, 3, 1)
    )
    assert [f.versions[0] for f in await ledger.lint()] == [v2.id]


async def test_withdrawn_versions_do_not_conflict():
    ledger, doc, v1, v2 = await pricing()
    v3 = await ledger.ingest(
        doc.id,
        "Price: 11 EUR.\nSupport: email.",
        effective_from=D(2026, 3, 1),
        parent=v1.id,
        branch=True,
    )
    await ledger.withdraw(v3.id, "duplicate")
    assert await ledger.lint() == []


async def test_never_in_force_when_publish_times_tie():
    # Two writers stamped the same publish time: precedence falls to the
    # higher number, so v2 is never chosen at any moment.
    ledger, doc, v1, v2 = await pricing()
    v3 = await ledger.ingest(
        doc.id,
        "Price: 11 EUR.\nSupport: email.",
        effective_from=D(2026, 3, 1),
        parent=v1.id,
        branch=True,
    )
    tied = v3.model_copy(update={"published_at": v2.published_at})
    await ledger.store.update_version(tied)
    found = await ledger.lint()
    assert sorted(rules_of(found)) == ["never_in_force", "same_effective_date"]
    never = next(f for f in found if f.rule == LintRule.NEVER_IN_FORCE)
    assert never.versions == (v2.id, v3.id)
    assert "v2 of 'pricing'" in never.message and "v3 on 2026-03-01" in never.message
    same = next(f for f in found if f.rule == LintRule.SAME_EFFECTIVE_DATE)
    assert "(the higher number)" in same.message


async def test_every_live_version_applies_when_published():
    # The ledger's own clock always increases, so each version is chosen on
    # its own date at the moment it is published.
    ledger, doc, v1, v2 = await pricing()
    for day in (2, 3, 1):
        await ledger.ingest(
            doc.id,
            f"Price: {day} EUR.\nSupport: email.",
            effective_from=D(2026, 2, day),
            parent=v1.id,
            branch=True,
        )
    assert await ledger.lint(rules=[NeverInForce]) == []


async def test_pin_on_withdrawn_version():
    ledger, doc, v1, v2 = await pricing()
    await ledger.pin(v2.id, "March invoices", ref="inv-03")
    await ledger.withdraw(v2.id, "wrong support channel", by="ops")
    (f,) = await ledger.lint()
    assert f.rule == LintRule.PIN_ON_WITHDRAWN and f.severity is Severity.ERROR
    assert f.versions == (v2.id,)
    assert "'March invoices' (inv-03) relies on v2" in f.message
    assert f.message.endswith(": wrong support channel.")


async def test_stale_drafts_follow_the_retention_policy():
    ledger, doc, v1, v2 = await pricing()
    old = await ledger.ingest(
        doc.id,
        "Price: 9 EUR.\nSupport: chat.",
        effective_from=D(2026, 4, 1),
        draft=True,
    )
    assert await ledger.lint() == []
    later = ledger.clock() + timedelta(days=40)
    ledger.clock = lambda: later
    (f,) = await ledger.lint()
    assert f.rule == LintRule.STALE_DRAFT and f.severity is Severity.INFO
    assert f.versions == (old.id,)
    assert "older than 30 days" in f.message
    assert await ledger.lint(policy=RetentionPolicy(drafts_after_days=60)) == []
    await ledger.pin(old.id, "keep for the audit")
    assert await ledger.lint() == []


async def test_scope_sees_its_own_overlays():
    ledger, doc, v1, v2 = await pricing()
    a = await ledger.ingest(
        doc.id,
        "Price: 8 EUR.\nSupport: chat.",
        effective_from=D(2026, 5, 1),
        scope="eu",
    )
    b = await ledger.ingest(
        doc.id,
        "Price: 7 EUR.\nSupport: chat.",
        effective_from=D(2026, 5, 1),
        scope="eu",
        parent=v2.id,
        branch=True,
    )
    assert await ledger.lint() == []
    (f,) = await ledger.lint("eu")
    assert f.versions == (a.id, b.id) and "(scope eu)" in f.message
    assert await ledger.lint("us") == []


async def test_document_and_rules_narrow_the_run():
    ledger, doc, v1, v2 = await pricing()
    other, w1 = await ledger.create_document(
        "terms", "Terms", "Old terms.", effective_from=D(2026, 1, 1)
    )
    await ledger.pin(w1.id, "signed contract")
    await ledger.withdraw(w1.id, "superseded draft")
    assert rules_of(await ledger.lint()) == ["pin_on_withdrawn"]
    assert await ledger.lint(document="pricing") == []
    assert rules_of(await ledger.lint(document="terms")) == ["pin_on_withdrawn"]
    assert await ledger.lint(rules=["stale_draft"]) == []
    with pytest.raises(ValueError, match="unknown lint rule"):
        await ledger.lint(rules=["nope"])


async def test_findings_sort_errors_first():
    ledger, doc, v1, v2 = await pricing()
    await ledger.ingest(
        doc.id,
        "Price: 11 EUR.\nSupport: email.",
        effective_from=D(2026, 3, 1),
        parent=v1.id,
        branch=True,
    )
    other, w1 = await ledger.create_document(
        "terms", "Terms", "Old terms.", effective_from=D(2026, 1, 1)
    )
    await ledger.pin(w1.id, "signed contract")
    await ledger.withdraw(w1.id, "superseded")
    assert [f.severity for f in await ledger.lint()] == [
        Severity.ERROR,
        Severity.WARNING,
    ]


# -- the registry ----------------------------------------------------------------------


class NoNote(TimelineRule):
    name = "no_note"
    severity = Severity.INFO

    async def check(self, ctx):
        for v in ctx.versions.values():
            if not v.note:
                yield ctx.finding(self, [v], f"v{v.number} has no note", "say why")


class Listed(TimelineRule):
    """A rule whose check returns a list instead of yielding."""

    name = "listed"

    def check(self, ctx):
        return [ctx.finding(self, [], "checked", "")]


def test_builtin_rules_are_registered():
    assert set(rule_names()) >= {r.value for r in LintRule}
    assert isinstance(get_rule("never_in_force"), NeverInForce)
    with pytest.raises(ValueError, match="registered"):
        get_rule("nope")


async def test_a_host_registers_its_own_rule():
    ledger, doc, v1, v2 = await pricing()
    register_rule(NoNote)
    try:
        assert "no_note" in rule_names()
        found = await ledger.lint()  # registered rules run by default
        assert rules_of(found) == ["no_note"]
        assert found[0].rule == "no_note" and found[0].documents == ("pricing",)
        with pytest.raises(ValueError, match="is registered"):
            register_rule(Listed, "no_note")
        register_rule(Listed, "no_note", replace=True)
        assert rules_of(await ledger.lint(rules=["no_note"])) == ["listed"]
    finally:
        _REGISTRY.pop("no_note", None)
    assert "no_note" not in rule_names()


async def test_rules_by_instance_or_class():
    ledger, *_ = await pricing()
    assert rules_of(await ledger.lint(rules=[Listed(), Listed])) == ["listed"]
    assert [r.name for r in resolve_rules(["stale_draft", NoNote])] == [
        LintRule.STALE_DRAFT,
        "no_note",
    ]
    with pytest.raises(TypeError):
        resolve_rules([42])
    with pytest.raises(TypeError):
        register_rule(object, "x")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="needs a name"):
        register_rule(TimelineRule)
