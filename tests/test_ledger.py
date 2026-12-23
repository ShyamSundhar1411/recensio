from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import (
    Edit,
    HeadConflict,
    InvalidOps,
    Ledger,
    Lines,
    MemoryStore,
    MergeConflict,
    NotFound,
)

D = date


def text(res):
    return [s.text for s in res.segments]


@pytest.fixture
def ledger():
    return Ledger(MemoryStore(), segmenter=Lines())


async def make(ledger, body="a\nb\nc", eff=D(2026, 1, 1), **kw):
    return await ledger.create_document(
        "doc", "A document", body, effective_from=eff, **kw
    )


async def test_versions_store_only_the_difference(ledger):
    doc, v1 = await make(ledger, "a\nb\nc\nd")
    v2 = await ledger.ingest(doc.id, "a\nB\nc\nd", effective_from=D(2026, 6, 1))
    assert (v2.number, v2.added, v2.removed, v2.parents) == (2, 1, 1, [v1.id])
    assert await ledger.ingest(doc.id, "a\nB\nc\nd") is None
    ops = await ledger.store.get_ops([v2.id])
    assert len(ops[v2.id]) == 2


async def test_resolve_by_effective_date(ledger):
    doc, _ = await make(ledger, "limit: 10000")
    await ledger.ingest(doc.id, "limit: 20000", effective_from=D(2026, 12, 15))
    before = await ledger.resolve(doc.id, as_of=D(2026, 12, 14))
    after = await ledger.resolve(doc.id, as_of=D(2026, 12, 16))
    assert text(before) == ["limit: 10000"] and before.version.number == 1
    assert text(after) == ["limit: 20000"] and after.version.number == 2
    assert await ledger.resolve(doc.id, as_of=D(2025, 1, 1)) is None


async def test_known_at_answers_as_the_ledger_knew_it(ledger):
    doc, _ = await make(ledger, "x: 1")
    t1 = ledger.now()
    v2 = await ledger.ingest(doc.id, "x: 2", effective_from=D(2026, 3, 1))
    on = D(2026, 4, 1)
    assert text(await ledger.resolve(doc.id, as_of=on, known_at=t1)) == ["x: 1"]
    assert text(await ledger.resolve(doc.id, as_of=on)) == ["x: 2"]
    t2 = ledger.now()
    await ledger.withdraw(v2.id, "wrong figure")
    assert text(await ledger.resolve(doc.id, as_of=on)) == ["x: 1"]
    assert text(await ledger.resolve(doc.id, as_of=on, known_at=t2)) == ["x: 2"]


async def test_ties_go_to_the_latest_recorded(ledger):
    doc, v1 = await make(ledger, "x: 1")
    await ledger.ingest(doc.id, "x: 2", effective_from=D(2026, 1, 1))
    assert text(await ledger.resolve(doc.id, as_of=D(2026, 2, 1))) == ["x: 2"]


async def test_effective_from_cannot_precede_the_parent(ledger):
    doc, _ = await make(ledger, eff=D(2026, 5, 1))
    with pytest.raises(InvalidOps):
        await ledger.ingest(doc.id, "z", effective_from=D(2026, 1, 1))


async def test_edits_need_the_head_unless_branching(ledger):
    doc, v1 = await make(ledger, "a\nb")
    await ledger.ingest(doc.id, "a\nb\nc", effective_from=D(2026, 9, 1))
    with pytest.raises(HeadConflict):
        await ledger.edit(doc.id, [Edit("add", "z")], parent=v1.id)
    fix = await ledger.edit(
        doc.id,
        [Edit("add", "z")],
        parent=v1.id,
        branch=True,
        effective_from=D(2026, 2, 1),
    )
    assert text(await ledger.resolve(doc.id, as_of=D(2026, 3, 1))) == ["z", "a", "b"]
    assert fix.parents == [v1.id]


async def test_edit_ops_add_remove_edit(ledger):
    doc, v1 = await make(ledger, "a\nb\nc")
    ids = [s.segment_id for s in await ledger.materialise(v1.id)]
    v2 = await ledger.edit(
        doc.id,
        [
            Edit("edit", "B", segment_id=ids[1]),
            Edit("remove", segment_id=ids[2]),
            # a run after one anchor is sent in reverse order
            Edit("add", "second-after-a", after=ids[0]),
            Edit("add", "first-after-a", after=ids[0]),
            Edit("add", "top"),
        ],
        parent=v1.id,
    )
    got = [s.text for s in await ledger.materialise(v2.id)]
    assert got == ["top", "a", "first-after-a", "second-after-a", "B"]
    by_text = {s.text: s for s in await ledger.materialise(v2.id)}
    assert by_text["B"].order_key == (await ledger.materialise(v1.id))[1].order_key
    assert by_text["a"].since_number == 1 and by_text["B"].since_number == 2
    with pytest.raises(InvalidOps):
        await ledger.edit(doc.id, [Edit("remove", segment_id="nope")])


async def test_branch_and_merge(ledger):
    doc, v1 = await make(ledger, "a\nb\nc")
    v2 = await ledger.ingest(doc.id, "a\nb\nc\nd", effective_from=D(2026, 2, 1))
    v3 = await ledger.ingest(
        doc.id, "a\nc", effective_from=D(2026, 2, 1), parent=v1.id, branch=True
    )
    m = await ledger.merge(doc.id, [v2.id, v3.id])
    assert m.parents == [v2.id, v3.id]
    assert [s.text for s in await ledger.materialise(m.id)] == ["a", "c", "d"]
    diff = await ledger.diff(v1.id, m.id)
    assert [s.text for s in diff.added] == ["d"] and [s.text for s in diff.removed] == [
        "b"
    ]
    assert diff.unchanged == 2


async def test_conflicting_merge_is_refused(ledger):
    doc, v1 = await make(ledger, "a\nb")
    v2 = await ledger.ingest(doc.id, "a\nB2", effective_from=D(2026, 2, 1))
    v3 = await ledger.ingest(
        doc.id, "a\nB3", effective_from=D(2026, 2, 1), parent=v1.id, branch=True
    )
    with pytest.raises(MergeConflict):
        await ledger.merge(doc.id, [v2.id, v3.id])


async def test_withdraw_with_descendants_needs_cascade(ledger):
    doc, v1 = await make(ledger, "a")
    v2 = await ledger.ingest(doc.id, "a\nb", effective_from=D(2026, 2, 1))
    await ledger.ingest(doc.id, "a\nb\nc", effective_from=D(2026, 3, 1))
    with pytest.raises(InvalidOps):
        await ledger.withdraw(v2.id, "wrong")
    out = await ledger.withdraw(v2.id, "wrong", cascade=True)
    assert {v.number for v in out} == {2, 3}
    assert text(await ledger.resolve(doc.id, as_of=D(2026, 6, 1))) == ["a"]
    assert (await ledger.head(doc.id)).id == v1.id


async def test_scope_overlay_is_isolated_and_carried_forward(ledger):
    doc, v1 = await make(ledger, "a\nlimit: 10\nc")
    seg = [s.segment_id for s in await ledger.materialise(v1.id)]
    await ledger.edit(
        doc.id,
        [Edit("edit", "limit: 20", segment_id=seg[1])],
        scope="acme",
        effective_from=D(2026, 3, 1),
    )
    on = D(2026, 4, 1)
    assert text(await ledger.resolve(doc.id, as_of=on, scope="acme")) == [
        "a",
        "limit: 20",
        "c",
    ]
    assert text(await ledger.resolve(doc.id, as_of=on, scope="globex")) == [
        "a",
        "limit: 10",
        "c",
    ]
    assert text(await ledger.resolve(doc.id, as_of=on)) == ["a", "limit: 10", "c"]
    # a later global revision reaches the scope with its overlay re-applied
    await ledger.ingest(doc.id, "a\nlimit: 10\nc\nd", effective_from=D(2026, 5, 1))
    later = await ledger.resolve(doc.id, as_of=D(2026, 6, 1), scope="acme")
    assert text(later) == ["a", "limit: 20", "c", "d"]
    assert later.merged_with is not None
    assert [v.scope for v in await ledger.versions(doc.id, "globex")] == [None, None]


async def test_scope_documents_are_private(ledger):
    await ledger.create_document(
        "mine", "Mine", "x", effective_from=D(2026, 1, 1), scope="acme"
    )
    assert [d.key for d in await ledger.documents("acme")] == ["mine"]
    assert await ledger.documents("globex") == []
    with pytest.raises(NotFound):
        await ledger.get_document("mine", "globex")


async def test_sync_since_keeps_ledger_edits(ledger):
    doc, v1 = await make(ledger, "a\nb\nc")
    seg = [s.segment_id for s in await ledger.materialise(v1.id)]
    # someone edits line a in the ledger
    await ledger.edit(doc.id, [Edit("edit", "A!", segment_id=seg[0])])
    # upstream file (synced at v1) changes line c
    v3 = await ledger.ingest(doc.id, "a\nb\nC", since=v1.id)
    assert [s.text for s in await ledger.materialise(v3.id)] == ["A!", "b", "C"]
    assert (v3.added, v3.removed) == (1, 1)


async def test_rewrapped_reingest_is_a_no_op():
    ledger = Ledger(MemoryStore())  # default: lines, unwrapped
    doc, _ = await ledger.create_document(
        "p",
        "P",
        "# Title\nOne long sentence that\nwraps here.\n",
        effective_from=D(2026, 1, 1),
    )
    assert (
        await ledger.ingest(doc.id, "# Title\n\nOne long sentence\nthat wraps here.")
        is None
    )


async def test_drafts_resolve_only_once_published(ledger):
    doc, _ = await make(ledger, "x: 1")
    draft = await ledger.ingest(
        doc.id, "x: 2", effective_from=D(2026, 2, 1), draft=True
    )
    assert text(await ledger.resolve(doc.id, as_of=D(2026, 3, 1))) == ["x: 1"]
    await ledger.publish(draft.id)
    assert text(await ledger.resolve(doc.id, as_of=D(2026, 3, 1))) == ["x: 2"]


async def test_snapshots_bound_the_materialise_walk():
    ledger = Ledger(MemoryStore(), segmenter=Lines(), snapshot_every=25)
    doc, _ = await ledger.create_document(
        "big",
        "Big",
        "\n".join(f"line {i}" for i in range(20)),
        effective_from=D(2026, 1, 1),
    )
    ids = []
    for i in range(300):
        v = await ledger.edit(doc.id, [Edit("add", f"rev {i}")])
        ids.append(v.id)
    from recensio.dag import Materialiser

    snaps = await ledger.store.snapshot_ids(doc.id)
    assert len(snaps) >= 11
    vmap = await ledger._vmap(doc.id)
    walk = Materialiser(vmap, snaps)
    # the walk never goes past the nearest snapshot, however long the history
    assert max(len(walk.required([v])) for v in ids) <= 26
    assert len(await ledger.materialise(ids[-1])) == 320


async def test_monotonic_clock_orders_events():
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ledger = Ledger(MemoryStore(), clock=lambda: fixed)
    a, b = ledger.now(), ledger.now()
    assert b - a == timedelta(microseconds=1)
