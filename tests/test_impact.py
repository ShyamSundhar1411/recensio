from datetime import date

import pytest

from recensio import Ledger, Lines, MemoryStore, NotFound, Pattern, RegexExtractor
from recensio.impact import ImpactReport, SavedQuery, impact

D = date

EXTRACTOR = RegexExtractor(
    [
        Pattern("rule", r"\b(R\d+)\b"),
        Pattern(
            "setting",
            r"^([a-z]+(?:_[a-z]+)+):",
            relation="defines",
            when=lambda md: md.get("kind") == "config",
        ),
        Pattern("setting", r"\b([a-z]+(?:_[a-z]+)+)\b"),
    ]
)


async def policy_ledger():
    ledger = Ledger(MemoryStore(), segmenter=Lines(), extractor=EXTRACTOR)
    rule, v1 = await ledger.create_document(
        "rule:R7",
        "Rule R7",
        "R7: purchases above approval_limit need sign-off\nApplies to every team.",
        effective_from=D(2025, 1, 1),
        metadata={"entity": "rule:R7"},
    )
    config, _ = await ledger.create_document(
        "config",
        "Settings",
        "approval_limit: 5000\nretention_days: 30",
        effective_from=D(2025, 1, 1),
        kind="config",
    )
    manual, _ = await ledger.create_document(
        "manual",
        "Purchasing manual",
        "Purchases follow R7.\nKeep receipts.",
        effective_from=D(2025, 1, 1),
    )
    return ledger, rule, v1, config, manual


async def draft_of(ledger, rule, effective_from=D(2026, 1, 1), **kw):
    return await ledger.ingest(
        rule.id,
        "R7: purchases above approval_limit need two signatures\n"
        "Applies to every team.",
        effective_from=effective_from,
        draft=True,
        note="tighten",
        **kw,
    )


async def test_entity_whose_definition_changes_is_reported():
    ledger, rule, v1, _, _ = await policy_ledger()
    draft = await draft_of(ledger, rule)
    report = await impact(ledger, "rule:R7", draft.id)
    assert isinstance(report, ImpactReport)
    assert report.status == "draft" and report.parent_number == v1.number
    assert [s.text for s in report.added] == [
        "R7: purchases above approval_limit need two signatures"
    ]
    assert [s.text for s in report.removed] == [
        "R7: purchases above approval_limit need sign-off"
    ]
    assert [e.entity for e in report.entities] == ["rule:R7"]
    assert report.entities[0].added and report.entities[0].removed
    # only mentioned, not redefined
    assert [e.entity for e in report.mentioned] == ["setting:approval_limit"]
    # the ledger is untouched: the draft still does not resolve
    r = await ledger.resolve("rule:R7", D(2026, 6, 1))
    assert r is not None and r.version.number == 1


async def test_neighbours_follow_only_edges_valid_on_effective_from():
    ledger, rule, _, config, manual = await policy_ledger()
    # before the draft takes effect: the limit is redefined, and the manual
    # stops mentioning R7
    await ledger.ingest(
        config.id,
        "approval_limit: 8000\nretention_days: 30",
        effective_from=D(2025, 6, 1),
    )
    await ledger.ingest(
        manual.id,
        "Purchases need approval.\nKeep receipts.",
        effective_from=D(2025, 9, 1),
    )
    draft = await draft_of(ledger, rule)
    report = await impact(ledger, rule.id, draft.id)
    texts = {n.text: n for n in report.neighbours if n.kind == "segment"}
    assert "approval_limit: 8000" in texts
    assert "approval_limit: 5000" not in texts
    assert "Purchases follow R7." not in texts
    limit = texts["approval_limit: 8000"]
    assert limit.hops == 2
    assert limit.path == [
        ("rule:R7", "references", "setting:approval_limit"),
        ("setting:approval_limit", "defined_by", limit.path[-1][2]),
    ]
    entity = next(n for n in report.neighbours if n.node == "setting:approval_limit")
    assert entity.kind == "entity" and entity.hops == 1

    # a draft dated before those changes sees the old edges
    early = await ledger.ingest(
        rule.id,
        "R7: purchases above approval_limit need a manager\nApplies to every team.",
        effective_from=D(2025, 3, 1),
        draft=True,
        parent=draft.parents[0],
        branch=True,
    )
    texts = {n.text for n in (await impact(ledger, rule.id, early.id)).neighbours}
    assert {"approval_limit: 5000", "Purchases follow R7."} <= texts

    # one hop reaches the entity, not the segment that defines it
    one = await impact(ledger, rule.id, draft.id, hops=1)
    assert "approval_limit: 8000" not in {n.text for n in one.neighbours}
    assert all(n.hops == 1 for n in one.neighbours)


async def test_pins_superseded_from_effective_from_with_reason_and_ref():
    ledger, rule, v1, _, _ = await policy_ledger()
    v2 = await ledger.ingest(
        rule.id,
        "R7: purchases above approval_limit need a director\nApplies to every team.",
        effective_from=D(2027, 1, 1),
    )
    await ledger.pin(v1.id, "claim 17 decided under R7", ref="claim-17")
    await ledger.pin(v2.id, "budget plan for 2027", ref="plan-2027")
    # a backdated branch from v1, in force from 2026 until v2 takes over
    draft = await draft_of(ledger, rule, parent=v1.id, branch=True)
    report = await impact(ledger, rule.id, draft.id)
    assert len(report.pins) == 1
    pin = report.pins[0]
    assert (pin.version_number, pin.reason, pin.ref) == (
        1,
        "claim 17 decided under R7",
        "claim-17",
    )
    assert pin.affected_from == D(2026, 1, 1)
    assert pin.affected_until == D(2027, 1, 1)  # v2 takes over from then anyway
    assert pin.replaced_by == draft.number
    assert "claim-17" in report.summary()

    # a draft dated after every pinned span supersedes nothing pinned... except v2
    later = await draft_of(ledger, rule, effective_from=D(2028, 1, 1))
    pins = (await impact(ledger, rule.id, later.id)).pins
    assert [p.ref for p in pins] == ["plan-2027"]
    assert pins[0].affected_from == D(2028, 1, 1) and pins[0].affected_until is None


async def test_saved_query_top_k_change_is_detected():
    ledger, rule, _, _, _ = await policy_ledger()
    draft = await draft_of(ledger, rule)
    report = await impact(
        ledger,
        rule.id,
        draft.id,
        saved_queries=[
            SavedQuery(text="R7 sign-off", k=3, name="sign-off"),
            {"text": "retention_days", "k": 1},
            SavedQuery(text="R7 sign-off", k=3, offset_days=-30),
        ],
    )
    changed, unrelated, earlier = report.queries
    assert (changed.before_date, changed.at_date) == (D(2025, 12, 31), D(2026, 1, 1))
    assert changed.changed
    assert "R7: purchases above approval_limit need sign-off" in {
        h.text for h in changed.left
    }
    assert "R7: purchases above approval_limit need two signatures" in {
        h.text for h in changed.entered
    }
    assert not unrelated.changed and unrelated.before == unrelated.after
    # shifted a month earlier, both dates fall before the change
    assert earlier.at_date == D(2025, 12, 2) and not earlier.changed
    text = report.summary()
    assert "Query 'sign-off'" in text and "unchanged" in text


async def test_first_version_and_foreign_version():
    ledger, rule, v1, config, _ = await policy_ledger()
    report = await impact(ledger, rule.id, v1.id)
    assert report.parent_id is None and len(report.added) == 2 and not report.removed
    cfg_v1 = (await ledger.versions(config.id))[0]
    with pytest.raises(NotFound, match="not of"):
        await impact(ledger, rule.id, cfg_v1.id)
