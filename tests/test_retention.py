from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import (
    ArchiveError,
    CallbackSink,
    Ledger,
    Lines,
    MemoryStore,
    RetentionPolicy,
    StorageThresholds,
)

D = date


class Clock:
    def __init__(self):
        self.t = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, days):
        self.t += timedelta(days=days)


async def history(sinks=()):
    clock = Clock()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), clock=clock, sinks=list(sinks))
    doc, v1 = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2025, 1, 1)
    )
    # three quick fixes on the same effective date: only the last can resolve today
    for text in ["a\nb\nc", "a\nb\nc2", "a\nb\nc3"]:
        clock.advance(1)
        await ledger.ingest(doc.id, text, effective_from=D(2025, 3, 1))
    clock.advance(1)
    v5 = await ledger.ingest(doc.id, "a\nb\nc3\nd", effective_from=D(2025, 6, 1))
    clock.advance(1)
    bad = await ledger.ingest(
        doc.id, "a\nb\nc3\nd\nWRONG", effective_from=D(2025, 9, 1)
    )
    clock.advance(1)
    await ledger.withdraw(bad.id, "typo")
    clock.advance(1)
    draft = await ledger.ingest(
        doc.id, "a\nb\nc3\nd\nmaybe", effective_from=D(2025, 9, 1), draft=True
    )
    clock.advance(400)
    return ledger, doc, clock, v1, v5, bad, draft


async def answers(ledger, doc, dates, known_at=None):
    out = {}
    for d in dates:
        r = await ledger.resolve(doc.id, as_of=d, known_at=known_at)
        out[d] = [s.text for s in r.segments] if r else None
    return out


def boundary_dates():
    days = [D(2025, 1, 1), D(2025, 3, 1), D(2025, 6, 1), D(2025, 9, 1)]
    return sorted({d + timedelta(days=k) for d in days for k in (-1, 0, 1)})


async def test_compaction_never_changes_resolve_at_any_boundary(tmp_path):
    ledger, doc, clock, *_ = await history()
    before = await answers(ledger, doc, boundary_dates())
    plan = await ledger.compact(RetentionPolicy(), dry_run=True)
    assert [s.versions for s in plan.squash] == [[2, 3]]
    assert {tuple(a.versions) for a in plan.archive} >= {(2, 3), (6,), (7,)}
    assert plan.bytes_freed > 0 and not plan.applied
    assert len(await ledger.store.list_versions(doc.id)) == 7  # dry run changed nothing
    applied = await ledger.compact(
        RetentionPolicy(), dry_run=False, archive=tmp_path / "a.jsonl"
    )
    assert applied.applied
    assert [v.number for v in await ledger.store.list_versions(doc.id)] == [1, 4, 5]
    assert await answers(ledger, doc, boundary_dates()) == before
    v4 = next(v for v in await ledger.store.list_versions(doc.id) if v.number == 4)
    assert v4.compacted["numbers"] == [2, 3]


async def test_known_at_inside_a_squashed_range_is_marked():
    ledger, doc, clock, v1, *_ = await history()
    inside = v1.published_at + timedelta(days=1, hours=12)
    await ledger.compact(RetentionPolicy(), dry_run=False)
    r = await ledger.resolve(doc.id, as_of=D(2025, 4, 1), known_at=inside)
    assert r.compacted
    assert not (await ledger.resolve(doc.id, as_of=D(2025, 4, 1))).compacted


async def test_pinned_versions_survive():
    ledger, doc, clock, v1, v5, bad, draft = await history()
    versions = {v.number: v for v in await ledger.store.list_versions(doc.id)}
    await ledger.pin(versions[2].id, "declaration D-1 relied on it", ref="D-1")
    await ledger.pin(bad.id, "audit hold")
    await ledger.compact(RetentionPolicy(), dry_run=False)
    numbers = [v.number for v in await ledger.store.list_versions(doc.id)]
    assert 2 in numbers and 6 in numbers and 7 not in numbers


async def test_archive_restore_round_trip(tmp_path):
    ledger, doc, *_ = await history()
    original = {
        v.id: (v.number, v.parents, [s.text for s in await ledger.materialise(v.id)])
        for v in await ledger.store.list_versions(doc.id)
    }
    path = tmp_path / "archive.jsonl"
    await ledger.compact(RetentionPolicy(), dry_run=False, archive=path)
    assert await ledger.restore(path) == 4
    restored = {
        v.id: (v.number, v.parents, [s.text for s in await ledger.materialise(v.id)])
        for v in await ledger.store.list_versions(doc.id)
    }
    assert restored == original
    assert await ledger.store.list_tombstones(doc.id) == []
    import json

    lines = path.read_text().splitlines()
    first = json.loads(lines[0])
    first["entry"]["kind"] = "tampered"
    path.write_text("\n".join([json.dumps(first)] + lines[1:]))
    with pytest.raises(ArchiveError):
        await ledger.restore(path)


async def test_purge_events_reach_sinks():
    seen = []
    ledger, doc, *_ = await history([CallbackSink(seen.append)])
    await ledger.compact(RetentionPolicy(), dry_run=False)
    purge = [c for c in seen if c.kind == "purge"]
    assert purge and purge[0].purged_segments  # "WRONG", "maybe", "c", "c2" went
    texts = {
        s.text
        for s in (
            await ledger.store.get_segments(await ledger.store.all_segment_ids())
        ).values()
    }
    assert "WRONG" not in texts and "maybe" not in texts and "c3" in texts


async def test_stale_records_leave_the_hot_index():
    seen = []
    ledger, doc, clock, *_ = await history([CallbackSink(seen.append)])
    await ledger.ingest(
        doc.id, "a\nb", effective_from=D(2025, 10, 1)
    )  # c3 and d closed
    clock.advance(60)
    records = {r.text: r for r in await ledger.records()}
    ledger.touch([records["c3"].segment_id])  # c3 was retrieved recently
    policy = RetentionPolicy(retire_superseded_after_days=30, retire_idle_days=30)
    plan = await ledger.compact(policy, dry_run=True)
    assert plan.evict == [records["d"].id]
    await ledger.compact(policy, dry_run=False)
    evicted = [c for c in seen if c.kind == "evict"]
    assert evicted[0].removed == [records["d"].id]


async def test_stats_and_alerts():
    alerts = []
    ledger, doc, *_ = await history()
    ledger.thresholds = StorageThresholds(max_versions_per_document=3)
    ledger.on_alert = alerts.append
    stats = await ledger.stats()
    assert stats.documents == 1 and stats.versions == 7 and stats.bytes > 0
    assert stats.by_document[0].key == "p" and stats.by_document[0].versions == 7
    assert [a.kind for a in alerts] == ["versions"]
