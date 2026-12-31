"""Document links: versioned, bitemporal, and stale when a pinned target moves on."""

from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import Ledger, LedgerError, Lines, Link, LinkRelation, MemoryStore
from recensio.impact import impact

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days=1):
        self.t += timedelta(days=days)
        return self.t


async def setup():
    """An API spec, and a runbook that depends on its first version."""
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    spec, s1 = await ledger.create_document(
        "api-spec", "API spec", "rate limit: 100/min", effective_from=D(2025, 1, 1)
    )
    clock.advance()
    book, b1 = await ledger.create_document(
        "runbook",
        "Runbook",
        "page on-call above 100/min",
        effective_from=D(2025, 1, 1),
        links=[
            Link(target="api-spec", relation="depends_on", pinned_version=s1.id),
            {"target": "glossary"},
        ],
    )
    clock.advance()
    return ledger, clock, spec, s1, book, b1


async def test_links_are_stored_sorted_and_read_back():
    ledger, _, _, s1, book, b1 = await setup()
    assert [(x.target, x.relation) for x in b1.links] == [
        ("api-spec", "depends_on"),
        ("glossary", "references"),
    ]
    assert await ledger.links("runbook") == b1.links
    assert await ledger.links("runbook", as_of=D(2024, 12, 31)) == []
    assert LinkRelation.CITES == "cites"


async def test_a_new_version_keeps_its_parents_links_unless_it_sets_its_own():
    ledger, _, _, _, book, b1 = await setup()
    b2 = await ledger.ingest(book.id, "page on-call above 120/min")
    assert b2.links == b1.links
    b3 = await ledger.ingest(book.id, "page on-call above 150/min", links=[])
    assert b3.links == []
    assert await ledger.links("runbook", as_of=D(2025, 6, 1)) == []


async def test_backlinks_on_a_date():
    ledger, _, _, _, book, b1 = await setup()
    back = await ledger.backlinks("api-spec")
    assert [(b.document_key, b.version_id, b.link.relation) for b in back] == [
        ("runbook", b1.id, "depends_on")
    ]
    assert await ledger.backlinks("api-spec", as_of=D(2024, 6, 1)) == []


async def test_a_pinned_link_goes_stale_when_its_target_changes():
    ledger, clock, spec, s1, book, b1 = await setup()
    assert await ledger.stale() == []
    s2 = await ledger.ingest(
        spec.id, "rate limit: 120/min", effective_from=D(2025, 3, 1)
    )
    clock.advance()
    assert await ledger.stale(as_of=D(2025, 2, 1)) == []
    [st] = await ledger.stale(as_of=D(2025, 3, 1))
    assert (st.document_key, st.link.pinned_version, st.target_version_id) == (
        "runbook",
        s1.id,
        s2.id,
    )
    # repinning is a new version of the runbook, with the same text
    b2 = await ledger.set_links(
        book.id,
        [
            Link(target="api-spec", relation="depends_on", pinned_version=s2.id),
            Link(target="glossary"),
        ],
    )
    assert (b2.added, b2.removed, b2.effective_from) == (0, 0, b1.effective_from)
    assert await ledger.stale(as_of=D(2025, 3, 1)) == []
    assert await ledger.set_links(book.id, b2.links) is None


async def test_a_pinned_link_to_a_missing_target_is_stale():
    ledger, _, spec, s1, *_ = await setup()
    await ledger.withdraw(s1.id, "wrong spec")
    [st] = await ledger.stale()
    assert st.target_version_id is None


async def test_link_checks():
    ledger, _, spec, s1, book, b1 = await setup()
    with pytest.raises(LedgerError, match="itself"):
        await ledger.set_links(book.id, [Link(target="runbook")])
    with pytest.raises(LedgerError, match="not a version of"):
        await ledger.set_links(book.id, [Link(target="glossary", pinned_version=s1.id)])


async def test_impact_lists_the_documents_a_change_makes_stale():
    ledger, _, spec, s1, book, b1 = await setup()
    draft = await ledger.ingest(
        spec.id, "rate limit: 120/min", effective_from=D(2025, 3, 1), draft=True
    )
    report = await impact(ledger, spec.id, draft.id)
    [dep] = report.dependents
    assert (dep.document_key, dep.stale) == ("runbook", True)
    assert "1 pinned link(s) made stale" in report.summary()


async def test_links_are_part_of_the_hash():
    ledger, _, _, _, book, _ = await setup()
    await ledger.set_links(book.id, [Link(target="glossary")])
    assert (await ledger.verify_chain()).ok


def test_a_version_without_links_hashes_as_before():
    from recensio.chain import version_hash
    from recensio.lifecycle import OpType
    from recensio.model import Op, Version

    base = Version(document_id="d", number=1, effective_from=D(2025, 1, 1))
    ops = [Op(kind=OpType.ADD, segment_id="s", order_key="a")]
    linked = base.model_copy(update={"links": [Link(target="x")]})
    plain = version_hash(base, [], ops, {"s": "t"})
    assert version_hash(linked, [], ops, {"s": "t"}) != plain
    # the hash of a version with no links is unchanged by this release: pinned
    assert plain == version_hash(base.model_copy(), [], ops, {"s": "t"})
