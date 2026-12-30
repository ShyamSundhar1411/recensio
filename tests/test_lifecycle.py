"""The version lifecycle: one transition table, typed errors, predicates."""

from datetime import date

import pytest

from recensio import Ledger, Lines, MemoryStore
from recensio.dag import InvalidOps
from recensio.lifecycle import (
    TRANSITIONS,
    ChangeType,
    IllegalTransition,
    OpType,
    VersionStatus,
    can_transition,
    check_transition,
    is_live,
    status_of,
    transition,
)
from recensio.model import Version

DRAFT, PUBLISHED, WITHDRAWN = (
    VersionStatus.DRAFT,
    VersionStatus.PUBLISHED,
    VersionStatus.WITHDRAWN,
)


def test_the_table():
    allowed = {(a, b) for a, targets in TRANSITIONS.items() for b in targets}
    assert allowed == {(DRAFT, PUBLISHED), (DRAFT, WITHDRAWN), (PUBLISHED, WITHDRAWN)}
    for a in VersionStatus:
        for b in VersionStatus:
            assert can_transition(a, b) == ((a, b) in allowed)
            if (a, b) not in allowed:
                with pytest.raises(IllegalTransition) as info:
                    check_transition(a, b)
                assert info.value.current is a and info.value.target is b
                assert isinstance(info.value, InvalidOps)  # old handlers still catch it


def test_enums_equal_their_strings():
    assert VersionStatus.PUBLISHED == "published" and OpType.MOVE == "move"
    assert ChangeType.PURGE.deletes and not ChangeType.WITHDRAW.deletes
    v = Version(document_id="d", number=1, effective_from=date(2025, 1, 1))
    assert v.status == PUBLISHED and v.is_live and not v.is_draft


def test_transition_copies_and_checks():
    v = Version(
        document_id="d", number=1, effective_from=date(2025, 1, 1), status="draft"
    )
    p = transition(v, PUBLISHED, note="ok")
    assert v.status == "draft" and p.status == "published" and p.note == "ok"
    assert isinstance(p.status, str) and type(p.status) is str
    with pytest.raises(IllegalTransition, match="only a draft can be published"):
        transition(p, PUBLISHED)
    w = transition(p, WITHDRAWN)
    assert status_of(w) is WITHDRAWN and not is_live(w)


async def test_the_ledger_goes_through_it():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "k", "K", "a", effective_from=date(2025, 1, 1)
    )
    with pytest.raises(IllegalTransition, match="only a draft can be published"):
        await ledger.publish(v1.id)
    draft = await ledger.ingest(
        doc.id, "a\nb", effective_from=date(2025, 2, 1), draft=True
    )
    assert draft.is_draft and not draft.is_live
    published = await ledger.publish(draft.id)
    assert published.is_live
    (withdrawn,) = await ledger.withdraw(published.id, "mistake")
    assert withdrawn.is_withdrawn and withdrawn.status == "withdrawn"
    with pytest.raises(IllegalTransition, match="already withdrawn"):
        await ledger.withdraw(published.id, "again")
