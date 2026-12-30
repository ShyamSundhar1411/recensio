"""The hash chain: version hashes and each document's event chain.

Every tampering with stored history is named by `verify_chain`; history
written before the chain is reported unsealed until `seal_history`; and
compaction and restore keep the chain checkable."""

import random
from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import Ledger, LedgerError, Lines, MemoryStore, RetentionPolicy
from recensio.chain import BreakKind, ChainEvent, EventKind, check_document

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days):
        self.t += timedelta(days=days)


async def busy_ledger(store=None):
    """Edits, a draft published later, a scope overlay, a merge, a withdrawal."""
    ledger = Ledger(store or MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "terms",
        "Terms",
        "refund: 30 days\nshipping: free",
        effective_from=D(2025, 1, 1),
        metadata={"owner": "legal", "when": D(2025, 1, 1)},
    )
    await ledger.ingest(
        doc.id, "refund: 14 days\nshipping: free", effective_from=D(2026, 1, 1)
    )
    draft = await ledger.ingest(
        doc.id,
        "refund: 14 days\nshipping: free\nreturns: by post",
        effective_from=D(2026, 2, 1),
        draft=True,
    )
    await ledger.publish(draft.id)
    await ledger.ingest(
        doc.id,
        "refund: 60 days\nshipping: free",
        effective_from=D(2026, 3, 1),
        scope="acme",
    )
    side = await ledger.ingest(
        doc.id,
        "refund: 30 days\nshipping: free\nwarranty: 1 year",
        effective_from=D(2025, 6, 1),
        parent=v1.id,
        branch=True,
    )
    await ledger.merge(doc.id, [draft.id, side.id], effective_from=D(2026, 4, 1))
    bad = await ledger.ingest(
        doc.id, "refund: 0 days", effective_from=D(2026, 5, 1), author="intern"
    )
    await ledger.withdraw(bad.id, "typo", by="reviewer")
    return ledger, doc


async def test_a_fresh_ledger_verifies_and_every_version_is_hashed():
    ledger, doc = await busy_ledger()
    report = await ledger.verify_chain()
    assert report.ok, report.breaks
    (d,) = report.documents
    versions = await ledger.store.list_versions(doc.id)
    assert d.checked == d.versions == len(versions)
    assert all(v.hash for v in versions)
    # one publish per published version, one withdrawal
    published = [v for v in versions if v.published_at is not None]
    assert d.events == len(published) + 1
    assert d.unsealed == d.before_chain == 0
    assert (await ledger.verify_chain("terms")).ok


async def test_events_form_one_chain_per_document():
    ledger, doc = await busy_ledger()
    other, _ = await ledger.create_document(
        "faq", "FAQ", "q: a", effective_from=D(2025, 1, 1)
    )
    for d in (doc, other):
        events = sorted(
            (e for v in await ledger.store.list_versions(d.id) for e in v.events),
            key=lambda e: e.seq,
        )
        assert [e.seq for e in events] == list(range(len(events)))
        assert events[0].prev == ""
        assert all(b.prev == a.hash for a, b in zip(events, events[1:]))
    kinds = [
        e.kind
        for v in await ledger.store.list_versions(doc.id)
        for e in v.events
        if e.kind == EventKind.WITHDRAW
    ]
    assert kinds == ["withdraw"]


async def edit(ledger, version_id, **changes):
    v = await ledger.store.get_version(version_id)
    await ledger.store.update_version(v.model_copy(update=changes))


async def first_version(ledger, doc, n=1):
    return next(v for v in await ledger.store.list_versions(doc.id) if v.number == n)


@pytest.mark.parametrize(
    "changes",
    [
        {"note": "rewritten"},
        {"author": "someone else"},
        {"effective_from": D(2024, 1, 1)},
        {"metadata": {"owner": "sales"}},
        {"recorded_at": datetime(2020, 1, 1, tzinfo=timezone.utc)},
    ],
)
async def test_rewriting_a_version_breaks_its_hash(changes):
    ledger, doc = await busy_ledger()
    v2 = await first_version(ledger, doc, 2)
    await edit(ledger, v2.id, **changes)
    report = await ledger.verify_chain()
    assert not report.ok
    assert report.first_break.kind == BreakKind.VERSION_HASH
    assert report.first_break.version_id == v2.id


async def test_rewriting_parents_ops_or_text_is_caught():
    ledger, doc = await busy_ledger()
    v1 = await first_version(ledger, doc, 1)
    v3 = await first_version(ledger, doc, 3)
    await edit(ledger, v3.id, parents=[v1.id])
    assert (await ledger.verify_chain()).first_break.version_id == v3.id

    ledger, doc = await busy_ledger()
    v2 = await first_version(ledger, doc, 2)
    ops = (await ledger.store.get_ops([v2.id]))[v2.id]
    await ledger.store.replace_ops(v2.id, ops[:-1])
    assert (await ledger.verify_chain()).first_break.version_id == v2.id

    ledger, doc = await busy_ledger()
    v1 = await first_version(ledger, doc, 1)
    seg_id = (await ledger.store.get_ops([v1.id]))[v1.id][0].segment_id
    seg = (await ledger.store.get_segments([seg_id]))[seg_id]
    ledger.store.segments[seg_id] = seg.model_copy(update={"text": "refund: 3 days"})
    breaks = (await ledger.verify_chain()).breaks
    assert {b.kind for b in breaks} == {BreakKind.VERSION_HASH}
    assert v1.id in {b.version_id for b in breaks}


async def test_knowledge_time_is_tamper_evident():
    ledger, doc = await busy_ledger()
    v2 = await first_version(ledger, doc, 2)
    await edit(ledger, v2.id, published_at=v2.published_at - timedelta(days=30))
    report = await ledger.verify_chain()
    assert [b.kind for b in report.breaks] == [BreakKind.STATUS]

    ledger, doc = await busy_ledger()
    bad = next(v for v in await ledger.store.list_versions(doc.id) if v.withdrawn_at)
    await edit(ledger, bad.id, withdrawn_reason="policy change")
    assert [b.kind for b in (await ledger.verify_chain()).breaks] == [BreakKind.STATUS]

    # quietly un-withdrawing it leaves an event the version disagrees with
    ledger, doc = await busy_ledger()
    bad = next(v for v in await ledger.store.list_versions(doc.id) if v.withdrawn_at)
    await edit(
        ledger,
        bad.id,
        status="published",
        withdrawn_at=None,
        withdrawn_reason=None,
        withdrawn_by=None,
    )
    assert BreakKind.STATUS in {b.kind for b in (await ledger.verify_chain()).breaks}


async def test_altered_dropped_and_forked_events_are_named():
    ledger, doc = await busy_ledger()
    v2 = await first_version(ledger, doc, 2)
    (e,) = v2.events
    altered = e.model_copy(update={"at": e.at - timedelta(days=1)})
    await edit(ledger, v2.id, events=[altered], published_at=altered.at)
    kinds = {b.kind for b in (await ledger.verify_chain()).breaks}
    assert BreakKind.EVENT_HASH in kinds

    ledger, doc = await busy_ledger()
    v2 = await first_version(ledger, doc, 2)
    await edit(ledger, v2.id, events=[], published_at=None, status="draft")
    kinds = {b.kind for b in (await ledger.verify_chain()).breaks}
    assert kinds == {BreakKind.EVENT_LINK}

    # two writers that both chained from the same head
    ledger, doc = await busy_ledger()
    versions = await ledger.store.list_versions(doc.id)
    last = max((e for v in versions for e in v.events), key=lambda e: e.seq)
    v1 = await first_version(ledger, doc, 1)
    twin = ChainEvent(
        **{**last.model_dump(), "version_id": v1.id, "version_hash": v1.hash}
    )
    twin = twin.model_copy(update={"hash": twin.expected(doc.id)})
    await edit(ledger, v1.id, events=[*v1.events, twin])
    kinds = {b.kind for b in (await ledger.verify_chain()).breaks}
    assert BreakKind.FORK in kinds


async def strip_chain(ledger, doc):
    """Make the stored history look written before the chain existed."""
    for v in await ledger.store.list_versions(doc.id):
        await edit(ledger, v.id, hash=None, events=[])


async def test_history_from_before_the_chain_is_sealed_on_request():
    ledger, doc = await busy_ledger()
    await strip_chain(ledger, doc)
    report = await ledger.verify_chain()
    assert report.ok
    (d,) = report.documents
    assert d.unsealed == d.versions and d.checked == 0 and d.events == 0

    # a new version on unsealed history is not hashed either, but its
    # publication starts the event chain
    new = await ledger.ingest(
        doc.id, "refund: 21 days\nshipping: free", effective_from=D(2027, 1, 1)
    )
    assert new.hash is None and len(new.events) == 1
    assert new.events[0].version_hash is None

    sealed = await ledger.seal_history()
    assert sealed == d.versions + 1
    assert await ledger.seal_history() == 0
    report = await ledger.verify_chain()
    assert report.ok, report.breaks
    (d,) = report.documents
    assert d.checked == d.versions and d.unsealed == 0
    assert d.before_chain == d.versions - 1  # all but the new one
    newer = await ledger.ingest(
        doc.id, "refund: 22 days\nshipping: free", effective_from=D(2027, 2, 1)
    )
    assert newer.hash is not None
    assert (await ledger.verify_chain()).ok


async def compacted_history():
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock)
    doc, _ = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2025, 1, 1)
    )
    for text in ["a\nb\nc", "a\nb\nc2", "a\nb\nc3"]:
        clock.advance(1)
        await ledger.ingest(doc.id, text, effective_from=D(2025, 3, 1))
    clock.advance(1)
    await ledger.ingest(doc.id, "a\nb\nc3\nd", effective_from=D(2025, 6, 1))
    clock.advance(1)
    bad = await ledger.ingest(doc.id, "a\nb\nc3\nd\nX", effective_from=D(2025, 9, 1))
    clock.advance(1)
    await ledger.withdraw(bad.id, "typo")
    clock.advance(400)
    return ledger, doc, clock


async def test_compaction_keeps_the_chain_checkable(tmp_path):
    ledger, doc, clock = await compacted_history()
    path = tmp_path / "archive.jsonl"
    await ledger.compact(RetentionPolicy(), dry_run=False, archive=path)
    tombstones = await ledger.store.list_tombstones(doc.id)
    assert tombstones and all(t.hashes for t in tombstones)

    report = await ledger.verify_chain()
    assert report.ok, report.breaks
    (d,) = report.documents
    assert d.compacted == 1 and d.archived == 0
    # the removed versions' events are in the tombstones, so none is missing
    assert d.events == 7  # six publications and one withdrawal

    report = await ledger.verify_chain(archive=path)
    assert report.ok, report.breaks
    (d,) = report.documents
    assert d.compacted == 0 and d.archived == 1 + sum(len(t.hashes) for t in tombstones)

    # the chain runs on after compaction
    clock.advance(1)
    await ledger.ingest(doc.id, "a\nb\nc4\nd", effective_from=D(2026, 1, 1))
    assert (await ledger.verify_chain(archive=path)).ok

    # a compacted version rewritten in the store disagrees with the archive
    into = next(v for v in await ledger.store.list_versions(doc.id) if v.compacted)
    await edit(ledger, into.id, note="rewritten")
    report = await ledger.verify_chain(archive=path)
    assert [b.kind for b in report.breaks] == [BreakKind.ARCHIVE]


async def test_restore_brings_the_chain_back_whole(tmp_path):
    ledger, doc, clock = await compacted_history()
    path = tmp_path / "archive.jsonl"
    await ledger.compact(RetentionPolicy(), dry_run=False, archive=path)
    await ledger.restore(path)
    report = await ledger.verify_chain()
    assert report.ok, report.breaks
    (d,) = report.documents
    assert d.checked == d.versions and d.compacted == 0


async def test_the_sql_store_round_trip_keeps_hashes_valid(tmp_path):
    pytest.importorskip("aiosqlite")
    from recensio.store.sqlalchemy import SqlAlchemyStore

    store = SqlAlchemyStore(f"sqlite+aiosqlite:///{tmp_path / 'rc.db'}")
    await store.create_all()
    ledger, doc = await busy_ledger(store)
    report = await Ledger(store, segmenter=Lines()).verify_chain()
    assert report.ok, report.breaks
    assert report.documents[0].checked == report.documents[0].versions
    await store.engine.dispose()


async def test_check_document_works_on_plain_data():
    ledger, doc = await busy_ledger()
    versions = await ledger.store.list_versions(doc.id)
    ops = await ledger.store.get_ops([v.id for v in versions])
    seg_ids = {o.segment_id for vops in ops.values() for o in vops}
    texts = {i: s.text for i, s in (await ledger.store.get_segments(seg_ids)).items()}
    assert check_document(doc.id, versions, ops, texts).ok
    assert not check_document(doc.id, versions, ops, {}).ok


@pytest.mark.parametrize("seed", range(20))
async def test_random_histories_always_verify(seed):
    rnd = random.Random(seed)
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    ids, versions = [], []
    for key in ("d0", "d1"):
        doc, v = await ledger.create_document(
            key, key, f"{key} line0", effective_from=D(2026, 1, 1)
        )
        ids.append(doc.id)
        versions.append(v.id)
    for _ in range(12):
        doc_id = rnd.choice(ids)
        try:
            roll = rnd.random()
            if roll < 0.5:
                lines = rnd.sample(range(5), rnd.randint(1, 4))
                v = await ledger.ingest(
                    doc_id,
                    "\n".join(f"line{i} r{rnd.randint(0, 2)}" for i in sorted(lines)),
                    effective_from=D(2026, 1, 1) + timedelta(days=rnd.randint(0, 90)),
                    scope="acme" if rnd.random() < 0.2 else None,
                    draft=rnd.random() < 0.2,
                )
                if v is not None:
                    versions.append(v.id)
            elif roll < 0.7:
                await ledger.publish(rnd.choice(versions))
            else:
                await ledger.withdraw(
                    rnd.choice(versions), "test", cascade=rnd.random() < 0.5
                )
        except LedgerError:
            continue
    report = await ledger.verify_chain()
    assert report.ok, report.breaks
    assert all(d.checked == d.versions for d in report.documents)
