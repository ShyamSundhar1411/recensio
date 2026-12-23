"""A small, domain-neutral demo store for Studio (`python -m recensio.studio --demo`).

A refund policy, a pricing page, a supplier contract, an incident runbook and
an API guide, with revisions, a backdated branch and its merge, future-dated
versions, a scope overlay, a withdrawal, a draft, pins, an empty document
and notes that need attention. Deterministic: a fixed clock.
"""

import re
from datetime import date, datetime, timedelta, timezone

from recensio.extract import Pattern, RegexExtractor
from recensio.ledger import Edit, Ledger
from recensio.segment import Lines
from recensio.store import MemoryStore

D = date


def demo_extractor() -> RegexExtractor:
    return RegexExtractor(
        [
            Pattern("policy", r"\b(POL-\d{3})\b"),
            Pattern(
                "clause",
                r"\b(C\d+(?:\.\d+)?)\b",
                hierarchy=lambda v: [v.split(".")[0]] if "." in v else [],
            ),
            Pattern("step", r"\b(RB\d+)\b"),
            Pattern(
                "term",
                r"^([A-Z][a-z]+(?: [a-z]+){0,3}):",
                relation="defines",
                normalise=str.lower,
            ),
            Pattern(
                "term",
                r"\b(refund window|starter plan|team plan|rate limit|"
                r"escalation window|failover timeout|notice period|"
                r"service level|payment terms)\b",
                flags=re.IGNORECASE,
                normalise=str.lower,
            ),
        ]
    )


class _Clock:
    def __init__(self, start: datetime) -> None:
        self.t = start

    def __call__(self) -> datetime:
        return self.t

    def at(self, day: date, hour: int = 10) -> None:
        self.t = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)

    def tick(self, days: int = 1) -> None:
        self.t += timedelta(days=days)


REFUNDS_1 = """POL-001 Refund policy
Refund window: 30 days from delivery.
Refunds go to the original payment method.
Damaged items are refunded in full, including delivery.
Opened software is not refundable.
Plan prices are listed in POL-002."""

REFUNDS_2 = REFUNDS_1.replace("30 days from delivery", "21 days from delivery")

REFUNDS_3 = REFUNDS_2.replace("21 days from delivery", "14 days from delivery").replace(
    "Refunds go to the original payment method.",
    "Refunds go to the original payment method within 5 working days.",
)

PRICING_1 = """POL-002 Pricing
Starter plan: 9 per month, up to 3 projects.
Team plan: 29 per month per seat, unlimited projects.
Annual billing saves 15 percent.
Refunds of plan fees follow POL-001."""

PRICING_2 = PRICING_1.replace("29 per month per seat", "35 per month per seat")

PRICING_3 = PRICING_2.replace(
    "9 per month, up to 3 projects", "12 per month, up to 3 projects"
)

CONTRACT_1 = """Supplier agreement, master terms
C1 The supplier delivers the goods listed in schedule A.
C2 Payment terms: 30 days from invoice.
C3 Notice period: 90 days in writing.
C4 Quality: goods must pass inspection on arrival.
C4.1 Damaged goods are replaced at the supplier's cost.
C5 Service level: 98 percent on-time delivery."""

RUNBOOK_1 = """RB1 Paging
Escalation window: page the secondary after 15 minutes.
RB2 Database failover
Promote the replica, then rotate the connection string.
RB3 Postmortem
Write the postmortem within 5 working days of RB1 paging."""

RUNBOOK_2 = RUNBOOK_1.replace("after 15 minutes", "after 10 minutes").replace(
    "Promote the replica, then rotate the connection string.",
    "Promote the replica, then rotate the connection string. "
    "Failover timeout: placeholder, see RB2.",
)

RUNBOOK_3 = RUNBOOK_2.replace(
    "Failover timeout: placeholder, see RB2.", "Failover timeout: 90 seconds, see RB2."
)

API_GUIDE_1 = """API guide
Rate limit: 100 requests per minute per key.
Pagination uses cursors; a page holds up to 50 items.
Webhooks are retried for 24 hours."""

API_GUIDE_2 = API_GUIDE_1.replace("100 requests per minute", "300 requests per minute")


async def build_demo(ledger: Ledger | None = None) -> Ledger:
    """A populated in-memory ledger, or populate the one given (an empty one:
    its clock and segmenter are replaced for the demo).

    Events run in date order, so transaction times are realistic and "as
    known at" questions have interesting answers.
    """
    clock = _Clock(datetime(2024, 12, 1, tzinfo=timezone.utc))
    if ledger is None:
        ledger = Ledger(
            MemoryStore(),
            segmenter=Lines(),
            extractor=demo_extractor(),
            clock=clock,
        )
    else:
        ledger.clock = clock
        ledger.segmenter = Lines()

    clock.at(D(2024, 12, 20))
    refunds, _ = await ledger.create_document(
        "refund-policy",
        "Refund policy",
        REFUNDS_1,
        effective_from=D(2025, 1, 1),
        kind="policy",
        metadata={"entity": "policy:POL-001", "owner": "customer care"},
        author="ana",
        source="policies/refunds.md",
    )
    clock.at(D(2024, 12, 21))
    pricing, _ = await ledger.create_document(
        "pricing",
        "Pricing",
        PRICING_1,
        effective_from=D(2025, 1, 1),
        kind="pricing",
        metadata={"entity": "policy:POL-002", "owner": "sales"},
        author="ana",
    )
    clock.at(D(2025, 1, 25))
    runbook, _ = await ledger.create_document(
        "incident-runbook",
        "Incident runbook",
        RUNBOOK_1,
        effective_from=D(2025, 2, 1),
        kind="runbook",
        author="ops",
    )
    clock.at(D(2025, 2, 20))
    contract, c1 = await ledger.create_document(
        "supplier-agreement",
        "Supplier agreement",
        CONTRACT_1,
        effective_from=D(2025, 3, 1),
        kind="contract",
        metadata={"counterparty": "supplier A"},
        author="legal",
    )
    clock.at(D(2025, 4, 1))
    guide, g1 = await ledger.create_document(
        "api-guide",
        "API guide",
        API_GUIDE_1,
        effective_from=D(2025, 4, 1),
        kind="docs",
        author="platform",
    )

    # Refund policy: a shorter window, pinned because answers cited it.
    clock.at(D(2025, 8, 20))
    r2 = await ledger.ingest(
        refunds.id,
        REFUNDS_2,
        effective_from=D(2025, 9, 1),
        author="ana",
        note="Shorter refund window, board decision of August",
    )
    assert r2 is not None
    clock.at(D(2025, 9, 25))
    c2 = await ledger.ingest(
        contract.id,
        CONTRACT_1.replace("30 days from invoice", "45 days from invoice"),
        effective_from=D(2025, 10, 1),
        author="legal",
        note="Renegotiated payment terms",
    )
    assert c2 is not None
    # One team overlays the refund policy: a longer window for its customers.
    clock.at(D(2025, 10, 2))
    await ledger.ingest(
        refunds.id,
        REFUNDS_2.replace("21 days from delivery", "45 days from delivery"),
        effective_from=D(2025, 10, 1),
        scope="team-b",
        parent=r2.id,
        branch=True,
        author="carla",
        note="Team B keeps a 45-day window for enterprise customers",
    )
    # Supplier contract: a backdated amendment on a branch, merged later.
    clock.at(D(2025, 11, 10))
    view = {x.text: x.segment_id for x in await ledger.materialise(c1.id)}
    amend = await ledger.edit(
        contract.id,
        [
            Edit(
                "edit",
                "C5 Service level: 95 percent on-time delivery during the 2025 "
                "peak season.",
                segment_id=view["C5 Service level: 98 percent on-time delivery."],
            )
        ],
        parent=c1.id,
        branch=True,
        effective_from=D(2025, 6, 1),
        author="legal",
        note="Backdated amendment signed in November",
    )
    clock.at(D(2025, 12, 2))
    await ledger.pin(
        r2.id, "Support answers of Q4 2025 cited this text", "audit-2025-q4"
    )
    clock.at(D(2026, 1, 5))
    p2 = await ledger.ingest(
        pricing.id,
        PRICING_2,
        effective_from=D(2026, 1, 15),
        author="sales",
        note="Team plan price rise",
    )
    clock.at(D(2026, 2, 1))
    merged = await ledger.merge(
        contract.id,
        [c2.id, amend.id],
        effective_from=D(2026, 2, 1),
        author="legal",
        note="Merge the amendment into the renegotiated terms",
    )
    assert p2 is not None
    # An application records what each answer relied on: one ref per run.
    clock.at(D(2026, 2, 10), 14)
    for vid in (r2.id, merged.id):
        await ledger.pin(vid, "Answer relied on this version", "run:4821/answer:1")
    clock.at(D(2026, 3, 2), 9)
    for vid in (p2.id, g1.id):
        await ledger.pin(vid, "Answer relied on this version", "run:5307/answer:2")
    clock.at(D(2026, 3, 28))
    await ledger.ingest(
        runbook.id,
        RUNBOOK_2,
        effective_from=D(2026, 4, 1),
        author="ops",
        note="Faster escalation",
    )
    # Pricing: a version published in error, then withdrawn.
    clock.at(D(2026, 5, 1))
    p3 = await ledger.ingest(
        pricing.id,
        PRICING_3,
        effective_from=D(2026, 5, 1),
        author="sales",
        note="Starter plan price rise",
    )
    assert p3 is not None
    clock.at(D(2026, 5, 3))
    await ledger.withdraw(p3.id, "Published in error: not approved", "ana")
    # The API guide: a higher rate limit from September.
    clock.at(D(2026, 8, 20))
    await ledger.ingest(
        guide.id,
        API_GUIDE_2,
        effective_from=D(2026, 9, 1),
        author="platform",
        note="Rate limit raised",
    )
    # An empty document someone created and never filled.
    clock.at(D(2026, 6, 1))
    await ledger.create_document(
        "travel-policy",
        "Travel policy",
        "",
        effective_from=D(2026, 7, 1),
        kind="policy",
        author="finance",
        note="Placeholder: text to follow",
    )
    # A future-dated revision whose date still needs confirming.
    clock.at(D(2026, 11, 30))
    await ledger.ingest(
        refunds.id,
        REFUNDS_3,
        effective_from=D(2027, 3, 1),
        author="ben",
        note="New payout rule; effective date to confirm with legal",
    )
    # A draft that fills the runbook's placeholder.
    clock.at(D(2026, 12, 15))
    await ledger.ingest(
        runbook.id,
        RUNBOOK_3,
        effective_from=D(2027, 1, 1),
        author="ops",
        note="Failover timeout measured in the December drill",
        draft=True,
    )
    clock.at(D(2026, 12, 20))
    return ledger


__all__ = ["build_demo", "demo_extractor"]
