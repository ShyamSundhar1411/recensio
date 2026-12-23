from datetime import date

import pytest

from recensio import CallbackSink, Edit, Ledger, Lines, RetentionPolicy

pytest.importorskip("aiosqlite")

from recensio.store.sqlalchemy import SqlAlchemyStore  # noqa: E402

D = date


@pytest.fixture
async def store(tmp_path):
    s = SqlAlchemyStore(f"sqlite+aiosqlite:///{tmp_path / 'kb.sqlite'}", prefix="kb_")
    await s.create_all()
    yield s
    await s.engine.dispose()


async def test_the_ledger_runs_on_sqlalchemy(store, tmp_path):
    seen = []
    ledger = Ledger(
        store, segmenter=Lines(), snapshot_every=3, sinks=[CallbackSink(seen.append)]
    )
    doc, v1 = await ledger.create_document(
        "p", "P", "a\nlimit: 10\nc", effective_from=D(2026, 1, 1)
    )
    for i in range(4):
        await ledger.edit(doc.id, [Edit("add", f"r{i}")], effective_from=D(2026, 2, 1))
    v6 = await ledger.ingest(
        doc.id, "a\nlimit: 20\nc\nr0\nr1\nr2\nr3", effective_from=D(2026, 6, 1)
    )
    assert (v6.added, v6.removed) == (1, 1)
    assert await store.snapshot_ids(doc.id)
    old = await ledger.resolve(doc.id, as_of=D(2026, 3, 1))
    assert [s.text for s in old.segments] == [
        "r3",
        "r2",
        "r1",
        "r0",
        "a",
        "limit: 10",
        "c",
    ]
    seg = {s.text: s.segment_id for s in old.segments}
    await ledger.edit(
        doc.id,
        [Edit("edit", "limit: 15", segment_id=seg["limit: 10"])],
        scope="acme",
        parent=v1.id,
        branch=True,
        effective_from=D(2026, 1, 1),
    )
    acme = await ledger.resolve(doc.id, as_of=D(2026, 3, 1), scope="acme")
    assert "limit: 15" in [s.text for s in acme.segments]
    assert "limit: 15" not in [
        s.text for s in (await ledger.resolve(doc.id, as_of=D(2026, 3, 1))).segments
    ]
    await ledger.pin(v1.id, "relied on")
    ledger.touch([seg["a"]], cited=True)
    assert await ledger.flush_usage() == 1
    assert (await store.get_usage())[seg["a"]][1] == 1
    stats = await ledger.stats()
    assert stats.versions == 7 and stats.pinned == 1 and stats.snapshots >= 1
    plan = await ledger.compact(
        RetentionPolicy(squash_after_days=0),
        dry_run=False,
        archive=tmp_path / "a.jsonl",
    )
    assert plan.applied
    after = await ledger.resolve(doc.id, as_of=D(2026, 3, 1))
    assert [s.text for s in after.segments] == [s.text for s in old.segments]
    hits = await ledger.search("limit", k=3, as_of=D(2026, 7, 1))
    assert hits[0].text == "limit: 20"
    assert seen and seen[0].kind == "publish"


async def test_edges_persist_in_sql_and_traverse_by_date(store):
    from recensio import Pattern, RegexExtractor
    from recensio.store.edges import SqlEdgeSink

    edges = SqlEdgeSink(store.engine, prefix="kb_")
    await edges.create_all()
    extractor = RegexExtractor(
        [Pattern("clause", r"\bC\d\b"), Pattern("setting", r"\bwindow_days\b")]
    )
    ledger = Ledger(store, segmenter=Lines(), extractor=extractor, sinks=[edges])
    doc, _ = await ledger.create_document(
        "p", "P", "C1 uses window_days\nwindow_days: 30", effective_from=D(2026, 1, 1)
    )
    await ledger.ingest(doc.id, "C1 uses window_days", effective_from=D(2026, 3, 1))
    assert await edges.count() > 0
    before = await edges.graph(as_of=D(2026, 2, 1))
    after = await edges.graph(as_of=D(2026, 4, 1))
    mentions = lambda g: {  # noqa: E731
        e.src for e in g.edges if e.dst == "setting:window_days"
    }
    assert len(mentions(before)) == 2
    assert len(mentions(after)) == 1
    # Replaying is idempotent: the table holds the same rows afterwards.
    n = await edges.count()
    await ledger.replay(edges)
    assert await edges.count() == n
