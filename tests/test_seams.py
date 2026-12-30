"""The three seams: segmenters, change sinks, and point-in-time on the read side."""

from datetime import date

import pytest

from recensio import (
    BruteForceIndex,
    CallbackSink,
    ExternalChunks,
    HashingEmbedder,
    Hit,
    IndexSink,
    Ledger,
    Lines,
    MemoryStore,
    matches,
    point_in_time,
    to_chroma,
    to_elasticsearch,
    to_qdrant,
    to_sql,
)
from recensio.filters import And, Cmp, Or
from recensio.records import GLOBAL_TAG

D = date


async def test_callback_sink_sees_each_change_and_replay_matches():
    seen = []
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[CallbackSink(seen.append)])
    doc, v1 = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2026, 1, 1)
    )
    v2 = await ledger.ingest(doc.id, "a\nB", effective_from=D(2026, 6, 1))
    await ledger.withdraw(v2.id, "typo")
    kinds = [(c.kind, c.version_number, len(c.added), len(c.updated)) for c in seen]
    assert kinds == [("publish", 1, 2, 0), ("publish", 2, 1, 1), ("withdraw", 2, 0, 1)]
    added = seen[1].added[0]
    assert added.text == "B" and added.valid_from == D(2026, 6, 1)
    assert seen[1].updated[0][1] == D(2026, 6, 1)  # "b" closed on the revision date
    assert seen[2].removed == [added.id]  # the withdrawn interval disappears
    assert seen[2].updated[0][1] is None  # and "b" is open again

    replayed = []
    assert await ledger.replay(CallbackSink(replayed.append)) == 3
    assert [c.id for c in replayed] == [c.id for c in seen]
    tail = []
    await ledger.replay(CallbackSink(tail.append), since=v1.id)
    assert [c.version_number for c in tail] == [2, 2]


async def test_sinks_are_idempotent():
    calls = []
    sink = CallbackSink(calls.append)
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[sink])
    await ledger.create_document("p", "P", "a", effective_from=D(2026, 1, 1))
    await ledger.replay(sink)
    assert len(calls) == 1


async def test_index_sink_mirrors_into_a_vector_index():
    index = BruteForceIndex()
    ledger = Ledger(
        MemoryStore(), segmenter=Lines(), sinks=[IndexSink(index, HashingEmbedder())]
    )
    doc, _ = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2026, 1, 1)
    )
    await ledger.ingest(doc.id, "a\nc", effective_from=D(2026, 6, 1))
    assert await index.count() == 3
    f = await ledger.filter_for(D(2026, 7, 1))
    vec = (await HashingEmbedder().embed(["b"]))[0]
    texts = {h.text for h in await index.query(vec, 10, f)}
    assert texts == {"a", "c"}
    f_old = await ledger.filter_for(D(2026, 2, 1))
    assert {h.text for h in await index.query(vec, 10, f_old)} == {"a", "b"}


async def test_index_sink_closes_a_withdrawn_record_like_every_mirror():
    index = BruteForceIndex()
    ledger = Ledger(
        MemoryStore(), segmenter=Lines(), sinks=[IndexSink(index, HashingEmbedder())]
    )
    doc, _ = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2026, 1, 1)
    )
    v2 = await ledger.ingest(doc.id, "a\nc", effective_from=D(2026, 6, 1))
    await ledger.withdraw(v2.id, "wrong")
    # closed to nothing, not deleted: the same as MirrorSink and ChromaSink
    assert await index.count() == 3
    vec = (await HashingEmbedder().embed(["c"]))[0]
    rows = {h.text: h.metadata for h in await index.query(vec, 10)}
    assert rows["c"]["rc_valid_to"] == 0
    f = await ledger.filter_for(D(2026, 7, 1))
    assert {h.text for h in await index.query(vec, 10, f)} == {"a", "b"}


async def test_edges_travel_in_change_sets():
    from recensio import Pattern, RegexExtractor

    seen = []
    ledger = Ledger(
        MemoryStore(),
        segmenter=Lines(),
        extractor=RegexExtractor([Pattern("rule", r"\b(R\d+)\b")]),
        sinks=[CallbackSink(seen.append)],
    )
    doc, _ = await ledger.create_document(
        "p", "P", "see R1", effective_from=D(2026, 1, 1), metadata={"entity": "doc:p"}
    )
    await ledger.ingest(doc.id, "see R2", effective_from=D(2026, 2, 1))
    first = {(e.src, e.relation, e.dst) for e in seen[0].edges_added}
    assert ("doc:p", "references", "rule:R1") in first
    # the edge closes on the date its segment was replaced
    assert any(
        i.startswith("doc:p|references|rule:R1|") and d == D(2026, 2, 1)
        for i, d in seen[1].edges_updated
    )
    edges_2 = {e.relation for e in seen[1].edges_added}
    assert {"references", "supersedes"} <= edges_2


def test_to_chroma_folds_empty_lists_chroma_refuses():
    a, b = Cmp("a", "eq", 1), Cmp("b", "eq", 2)
    assert to_chroma(Cmp("x", "nin", [])) is None
    assert to_chroma(Cmp("x", "in", [])) == {"rc_valid_to": {"$lt": 0}}
    assert to_chroma(And((a, Cmp("x", "nin", [])))) == {"a": {"$eq": 1}}
    assert to_chroma(And((a, Cmp("x", "in", [])))) == {"rc_valid_to": {"$lt": 0}}
    assert to_chroma(Or((a, Cmp("x", "in", [])))) == {"a": {"$eq": 1}}
    assert to_chroma(Or((a, Cmp("x", "nin", [])))) is None
    assert to_chroma(And((a, b))) == {"$and": [{"a": {"$eq": 1}}, {"b": {"$eq": 2}}]}
    # the clause for "nothing" matches nothing that `matches` would keep
    assert not matches(Cmp("rc_valid_to", "lt", 0), {"rc_valid_to": 0})


def test_filter_translations():
    f = point_in_time(D(2026, 6, 1), "acme", overlaid=["doc1"])
    md_ok = {
        "rc_scope": GLOBAL_TAG,
        "rc_doc": "doc2",
        "rc_valid_from": 20260101,
        "rc_valid_to": 99991231,
    }
    assert matches(f, md_ok)
    assert not matches(f, {**md_ok, "rc_doc": "doc1"})
    assert not matches(f, {**md_ok, "rc_valid_to": 20260601})
    chroma = to_chroma(f)
    assert chroma == {
        "$and": [
            {
                "$or": [
                    {"rc_scope": {"$eq": "acme"}},
                    {
                        "$and": [
                            {"rc_scope": {"$eq": GLOBAL_TAG}},
                            {"rc_doc": {"$nin": ["doc1"]}},
                        ]
                    },
                ]
            },
            {
                "$and": [
                    {"rc_valid_from": {"$lte": 20260601}},
                    {"rc_valid_to": {"$gt": 20260601}},
                ]
            },
        ]
    }
    sql, params = to_sql(f)
    assert sql.startswith(
        '(("rc_scope" = :p1 OR ("rc_scope" = :p2 AND ("rc_doc" IS NULL OR "rc_doc" NOT IN (:p3))))'
    )
    assert params == {
        "p1": "acme",
        "p2": GLOBAL_TAG,
        "p3": "doc1",
        "p4": 20260601,
        "p5": 20260601,
    }
    sql_n, args = to_sql(f, style="numeric")
    assert "$5" in sql_n and len(args) == 5
    es = to_elasticsearch(f)
    assert es["bool"]["filter"][1]["bool"]["filter"][0] == {
        "range": {"rc_valid_from": {"lte": 20260601}}
    }
    qd = to_qdrant(f)
    assert {"key": "rc_valid_to", "range": {"gt": 20260601}} in qd["must"][1]["must"]
    # nin keeps points without the field, as `matches` does (not `match.except`)
    assert to_qdrant(Cmp("basis", "nin", ["signed"])) == {
        "must": [{"must_not": [{"key": "basis", "match": {"any": ["signed"]}}]}]
    }


def test_per_basis_dates():
    f = point_in_time({"signed": D(2026, 1, 10), "*": D(2026, 3, 1)}, None)
    base = {"rc_scope": GLOBAL_TAG, "rc_valid_from": 20260201, "rc_valid_to": 99991231}
    assert not matches(
        f, {**base, "basis": "signed"}
    )  # in force only after the signing date
    assert matches(f, {**base, "basis": "renewal"})  # falls back to "*"


async def _two_versions():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, _ = await ledger.create_document(
        "terms",
        "Terms",
        "refund window: 30 days\nshipping: free",
        effective_from=D(2025, 1, 1),
    )
    await ledger.ingest(
        doc.id, "refund window: 14 days\nshipping: free", effective_from=D(2026, 1, 1)
    )
    return ledger


async def test_post_filter_drops_what_was_not_in_force():
    ledger = await _two_versions()
    records = await ledger.records()
    as_dicts = [{"id": r.id, "text": r.text, "metadata": r.flat()} for r in records]
    kept = await ledger.post_filter(as_dicts, D(2026, 6, 1))
    assert {h.text for h in kept} == {"refund window: 14 days", "shipping: free"}
    ids_only = [{"id": r.id, "text": r.text} for r in records]  # no metadata: looked up
    kept = await ledger.post_filter(ids_only, D(2025, 6, 1))
    assert {h.text for h in kept} == {"refund window: 30 days", "shipping: free"}


class FakeRAG:
    """A host retriever that knows nothing about versions."""

    def __init__(self, records):
        self.records = records

    async def search(self, query, k):
        return [
            {"id": r.id, "text": r.text, "score": 0.9 - i * 0.01, "metadata": r.flat()}
            for i, r in enumerate(self.records)
        ][:k]


async def test_wrap_drops_a_superseded_segment():
    ledger = await _two_versions()
    rag = FakeRAG(await ledger.records())
    fused = ledger.wrap(rag, with_ledger=True)
    hits = await fused.search("refund window", k=5, as_of=D(2026, 6, 1))
    texts = [h.text for h in hits]
    assert "refund window: 30 days" not in texts
    assert texts[0] == "refund window: 14 days"
    assert set(hits[0].why) >= {"external", "lexical"}
    assert hits[0].version_number == 2 and hits[0].valid_from == D(2026, 1, 1)
    assert fused.describe()["mode"] == "fusion (rrf)"
    # the default keeps the retriever's own ranking: no fusion
    bare = ledger.wrap(rag)
    assert [h.why for h in await bare.search("refund", k=1, as_of=D(2026, 6, 1))] == [
        ["external"]
    ]
    assert bare.describe()["channels"] == ["external"]


class FilteringRAG(FakeRAG):
    """A host store that applies a metadata filter when it is given one."""

    def __init__(self, records):
        super().__init__(records)
        self.wheres = []

    async def search(self, query, k, where=None):
        from recensio.filters import matches

        self.wheres.append(where)
        rows = [r for r in self.records if where is None or matches(where, r.flat())]
        return [
            {"id": r.id, "text": r.text, "score": 0.9 - i * 0.01, "metadata": r.flat()}
            for i, r in enumerate(rows)
        ][:k]


async def test_wrap_pushdown_passes_the_filter_to_the_store():
    ledger = await _two_versions()
    rag = FilteringRAG(await ledger.records())
    wrapped = ledger.wrap(rag, with_ledger=False, pushdown=True)
    hits = await wrapped.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert rag.wheres and rag.wheres[-1] is not None
    texts = [h.text for h in hits]
    assert "refund window: 14 days" in texts and "refund window: 30 days" not in texts
    # the store only ever returned records in force
    assert all(h.valid_from <= D(2026, 6, 1) for h in hits)
    # no translator known: the default ("auto") post-filters
    plain = FilteringRAG(await ledger.records())
    auto = ledger.wrap(plain)
    await auto.search("refund", k=5, as_of=D(2026, 6, 1))
    assert plain.wheres == [None]
    assert auto.describe()["filter"].startswith("post (no translator")


async def test_wrap_pushdown_answers_as_known_at_a_backdated_correction():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "policy", "Policy", "x: 1", effective_from=D(2026, 1, 1)
    )
    before_fix = ledger.now()
    # recorded later, effective from an earlier date: a backdated correction
    await ledger.ingest(doc.id, "x: 2", effective_from=D(2026, 3, 1))
    on = D(2026, 4, 1)
    rag = FilteringRAG(await ledger.records())
    wrapped = ledger.wrap(rag, with_ledger=False, pushdown=True)
    then = await wrapped.search("x", k=5, as_of=on, known_at=before_fix)
    assert [h.text for h in then] == ["x: 1"]
    assert rag.wheres[-1] is None  # no store filter for a known_at search
    now = await wrapped.search("x", k=5, as_of=on)
    assert [h.text for h in now] == ["x: 2"]
    assert rag.wheres[-1] is not None


async def test_wrap_known_at_drops_text_recorded_later():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "policy", "Policy", "x: 1", effective_from=D(2026, 1, 1)
    )
    before_fix = ledger.now()
    await ledger.ingest(doc.id, "x: 2", effective_from=D(2026, 3, 1))
    wrapped = ledger.wrap(FakeRAG(await ledger.records()), with_ledger=False)
    then = await wrapped.search("x", k=5, as_of=D(2026, 4, 1), known_at=before_fix)
    assert [h.text for h in then] == ["x: 1"]


async def test_searches_reuse_the_corpus_until_a_write(monkeypatch):
    ledger = await _two_versions()
    builds = []
    real = Ledger.corpus

    async def counting(self, scope=None, known_at=None, *, cached=False):
        if not cached:  # a cache miss builds through the uncached path
            builds.append((scope, known_at))
        return await real(self, scope, known_at, cached=cached)

    monkeypatch.setattr(Ledger, "corpus", counting)
    wrapped = ledger.wrap(FakeRAG(await ledger.records()))
    for on in (D(2025, 6, 1), D(2026, 6, 1)):
        await ledger.search("refund window", k=2, as_of=on)
        await wrapped.search("refund window", k=2, as_of=on)
        await ledger.post_filter([], on)
    assert len(builds) == 1  # one corpus for every search at this epoch
    doc = await ledger.get_document("terms")
    await ledger.ingest(
        doc.id, "refund window: 7 days\nshipping: free", effective_from=D(2027, 1, 1)
    )
    hits = await ledger.search("refund window", k=1, as_of=D(2027, 6, 1))
    assert [h.text for h in hits] == ["refund window: 7 days"]
    assert len(builds) == 2  # a write starts a new epoch, so a new corpus


async def test_wrap_pushdown_translates_and_needs_where():
    from recensio.filters import to_chroma

    ledger = await _two_versions()
    seen = []

    class ChromaLike(FakeRAG):
        async def search(self, query, k, where=None):
            seen.append(where)
            return await super().search(query, k)

    wrapped = ledger.wrap(
        ChromaLike(await ledger.records()), pushdown=True, translate=to_chroma
    )
    await wrapped.search("refund", k=3, as_of=D(2026, 6, 1))
    assert isinstance(seen[-1], dict)  # the Chroma `where` dialect
    with pytest.raises(ValueError, match="accepts `where`"):
        ledger.wrap(FakeRAG([]), pushdown=True)


class DeclaringRAG(FilteringRAG):
    """A store that says which filter language its `where` takes."""

    recensio_translate = "recensio"


async def test_wrap_auto_pushes_when_the_store_declares_a_translator():
    ledger = await _two_versions()
    rag = DeclaringRAG(await ledger.records())
    wrapped = ledger.wrap(rag)  # pushdown="auto"
    hits = await wrapped.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert rag.wheres[-1] is not None
    assert "refund window: 30 days" not in [h.text for h in hits]
    assert wrapped.describe()["filter"].startswith("pushdown (native")
    # an explicit translate= also turns auto pushdown on
    seen = FilteringRAG(await ledger.records())
    await ledger.wrap(seen, translate=lambda f: f).search(
        "refund", k=5, as_of=D(2026, 6, 1)
    )
    assert seen.wheres[-1] is not None
    # a dialect name is accepted too
    chroma = []

    class ChromaLike(FakeRAG):
        async def search(self, query, k, where=None):
            chroma.append(where)
            return await super().search(query, k)

    await ledger.wrap(ChromaLike(await ledger.records()), translate="chroma").search(
        "refund", k=3, as_of=D(2026, 6, 1)
    )
    assert isinstance(chroma[-1], dict) and "$and" in chroma[-1]
    with pytest.raises(ValueError, match="unknown filter dialect"):
        ledger.wrap(seen, translate="mongo")


async def test_wrap_auto_falls_back_without_where_or_when_the_store_refuses():
    ledger = await _two_versions()
    # no `where` on search: post-filter, even with a translator
    rag = FakeRAG(await ledger.records())
    wrapped = ledger.wrap(rag, translate="recensio")
    hits = await wrapped.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert "refund window: 14 days" in [h.text for h in hits]
    assert "refund window: 30 days" not in [h.text for h in hits]
    assert "takes no `where`" in wrapped.describe()["filter"]

    class Refusing(DeclaringRAG):
        async def search(self, query, k, where=None):
            if where is not None:
                raise ValueError("bad filter")
            return await super().search(query, k)

    refusing = ledger.wrap(Refusing(await ledger.records()))
    with pytest.warns(RuntimeWarning, match="refused"):
        hits = await refusing.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert "refund window: 14 days" in [h.text for h in hits]
    assert "refund window: 30 days" not in [h.text for h in hits]
    assert "refused" in refusing.describe()["filter"]
    # an explicit pushdown=True does not hide the store's error
    with pytest.raises(ValueError, match="bad filter"):
        await ledger.wrap(Refusing(await ledger.records()), pushdown=True).search(
            "refund", k=5, as_of=D(2026, 6, 1)
        )


async def test_wrap_pushdown_false_never_passes_a_filter():
    ledger = await _two_versions()
    rag = DeclaringRAG(await ledger.records())
    wrapped = ledger.wrap(rag, pushdown=False)
    hits = await wrapped.search("refund window", k=5, as_of=D(2026, 6, 1))
    assert rag.wheres == [None]
    assert "refund window: 30 days" not in [h.text for h in hits]
    assert wrapped.describe()["filter"] == "post (pushdown=False)"
    with pytest.raises(ValueError, match="True, False or"):
        ledger.wrap(rag, pushdown="sometimes")


async def test_wrap_auto_never_pushes_a_known_at_search():
    ledger = Ledger(MemoryStore())
    doc, _ = await ledger.create_document(
        "policy", "Policy", "x: 1", effective_from=D(2026, 1, 1)
    )
    before_fix = ledger.now()
    await ledger.ingest(doc.id, "x: 2", effective_from=D(2026, 3, 1))
    rag = DeclaringRAG(await ledger.records())
    for fused in (False, True):
        wrapped = ledger.wrap(rag, with_ledger=fused)
        then = await wrapped.search("x", k=5, as_of=D(2026, 4, 1), known_at=before_fix)
        assert [h.text for h in then] == ["x: 1"]
        assert rag.wheres[-1] is None
        now = await wrapped.search("x", k=5, as_of=D(2026, 4, 1))
        assert [h.text for h in now] == ["x: 2"]
        assert rag.wheres[-1] is not None


class MirrorStore:
    """A host store kept by the ledger's change sets the way `ChromaSink`
    keeps one: a rewritten or withdrawn interval is closed to nothing
    (`rc_valid_to` 0), never deleted. Its search takes no `where`."""

    def __init__(self):
        self.rows = {}

    async def apply(self, change):
        from recensio.records import OPEN_END, date_int

        for r in change.added:
            self.rows[r.id] = (r.text, r.flat())
        for rid, valid_to in change.updated:
            self.rows[rid][1]["rc_valid_to"] = date_int(valid_to, OPEN_END)
        for rid in change.removed:
            self.rows[rid][1]["rc_valid_to"] = 0

    async def search(self, query, k):
        return [
            {"id": i, "text": t, "metadata": dict(md)}
            for i, (t, md) in self.rows.items()
        ][:k]


async def test_post_filtering_drops_a_withdrawn_version_the_store_kept():
    # Before 0.3.0 a record closed to nothing (rc_valid_to 0) read as open
    # when post-filtered, so a withdrawn version's text came back.
    store = MirrorStore()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[store])
    doc, _ = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2026, 1, 1)
    )
    v2 = await ledger.ingest(doc.id, "a\nB", effective_from=D(2026, 6, 1))
    await ledger.withdraw(v2.id, "typo")
    # a passage only the store holds, from a document this ledger does not
    # govern, in force by its own metadata: kept (the MCP --chroma path)
    outside = {
        "rc_doc": "outside",
        "rc_segment": "o1",
        "rc_scope": "__global__",
        "rc_valid_from": 20260101,
        "rc_valid_to": 99991231,
    }
    store.rows["outside-1"] = ("o", outside)
    for fused in (False, True):
        hits = await ledger.wrap(store, with_ledger=fused).search(
            "a b", k=10, as_of=D(2026, 7, 1)
        )
        assert sorted(h.text for h in hits) == ["a", "b", "o"]
    rows = await store.search("", 10)
    kept = await ledger.post_filter(rows, D(2026, 7, 1))
    assert sorted(h.text for h in kept) == ["a", "b", "o"]


async def test_external_chunks_with_keys_version_by_key():
    ledger = Ledger(MemoryStore())
    chunks = ExternalChunks()
    doc, v1 = await ledger.create_document(
        "manual",
        "Manual",
        [
            {"text": "Step one: open the lid", "key": "s1"},
            {"text": "Step two: pour", "key": "s2"},
        ],
        effective_from=D(2026, 1, 1),
        segmenter=chunks,
    )
    v2 = await ledger.ingest(
        doc.id,
        [
            {"text": "Step one: open the lid", "key": "s1"},
            {"text": "Step two: pour slowly", "key": "s2"},
        ],
        segmenter=chunks,
        effective_from=D(2026, 2, 1),
    )
    assert (v2.added, v2.removed) == (1, 1)
    d = await ledger.diff(v1.id, v2.id)
    assert d.added[0].key == "s2" and d.added[0].order_key == d.removed[0].order_key


def test_hit_from_flat_metadata_round_trips():
    from recensio import Record

    r = Record(
        id="x",
        text="t",
        valid_from=D(2026, 1, 1),
        document_id="d",
        segment_id="s",
        version_number=3,
    )
    hit = Hit.from_record(Record.from_flat("x", "t", r.flat()), 1.0, "dense")
    assert (
        hit.valid_from == D(2026, 1, 1)
        and hit.version_number == 3
        and hit.valid_to is None
    )


@pytest.mark.skipif(
    __import__("importlib").util.find_spec("chromadb") is None,
    reason="chromadb not installed",
)
async def test_chroma_sink_and_index_live():
    import chromadb

    from recensio.adapters.chroma import ChromaIndex, ChromaSink

    col = chromadb.EphemeralClient().create_collection(
        "rc_test", embedding_function=None, metadata={"hnsw:space": "cosine"}
    )
    emb = HashingEmbedder()
    ledger = Ledger(MemoryStore(), segmenter=Lines(), sinks=[ChromaSink(col, emb)])
    doc, _ = await ledger.create_document(
        "p", "P", "a\nb", effective_from=D(2026, 1, 1)
    )
    await ledger.ingest(doc.id, "a\nc", effective_from=D(2026, 6, 1))
    index = ChromaIndex(col)
    hits = await index.query(
        (await emb.embed(["b"]))[0], 10, await ledger.filter_for(D(2026, 7, 1))
    )
    assert {h.text for h in hits} == {"a", "c"}


def test_to_sql_keeps_rows_without_the_field_like_matches():
    """`ne` and `nin` pass a row whose field is NULL, as `matches` passes a
    record without the key (SQL's NOT IN and <> alone would drop it)."""
    import sqlite3

    rows = [{"basis": "signed"}, {"basis": "published"}, {"basis": None}]
    db = sqlite3.connect(":memory:")
    db.execute("create table t (basis text)")
    db.executemany("insert into t values (?)", [(r["basis"],) for r in rows])
    for f in (Cmp("basis", "nin", ["signed"]), Cmp("basis", "ne", "signed")):
        sql, params = to_sql(f)
        got = sorted(
            str(b) for (b,) in db.execute(f"select basis from t where {sql}", params)
        )
        want = sorted(
            str(r["basis"])
            for r in rows
            if matches(f, {k: v for k, v in r.items() if v is not None})
        )
        assert got == want == ["None", "published"]
