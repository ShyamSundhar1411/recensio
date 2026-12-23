import random

import pytest

from recensio import (
    ExternalChunks,
    Lines,
    MergeConflict,
    Normaliser,
    Paragraphs,
    Piece,
    key_between,
    set_difference,
    spread,
    three_way,
)
from recensio.dag import Materialiser, apply_ops, ordered
from recensio.model import Placed, Version
from recensio.segment import hash_pieces

N = Normaliser()


def segs(text, segmenter=Lines()):
    return hash_pieces(segmenter.split(text), N)


def apply(head_state, ops, vid="v"):
    return apply_ops(dict(head_state), ops, vid)


def texts(state, by_id):
    return [by_id[p.segment_id] for p in ordered(state)]


# -- order keys ----------------------------------------------------------------


def test_key_between_is_strictly_between_under_random_insertion():
    rng = random.Random(7)
    keys = [key_between(None, None)]
    for _ in range(2000):
        i = rng.randrange(len(keys) + 1)
        lo = keys[i - 1] if i else None
        hi = keys[i] if i < len(keys) else None
        k = key_between(lo, hi)
        assert (lo is None or lo < k) and (hi is None or k < hi)
        assert not k.endswith("0")
        keys.insert(i, k)
    assert keys == sorted(keys)


def test_spread_is_increasing_and_short():
    keys = spread(None, None, 1000)
    assert keys == sorted(keys) and len(set(keys)) == 1000
    assert max(len(k) for k in keys) <= 4
    inner = spread(keys[10], keys[11], 50)
    assert all(keys[10] < k < keys[11] for k in inner)


# -- segmenting and normalisation --------------------------------------------------


def test_rewrapped_text_hashes_the_same():
    a = "# Refunds\n\nRefunds are paid within thirty days\nof the request.\n- one\n- two"
    b = "# Refunds\nRefunds are paid within\nthirty days of the request.\n\n- one\n- two  "
    lines = Lines(unwrap=True)
    assert [s.id for s in segs(a, lines)] == [s.id for s in segs(b, lines)]
    assert [s.id for s in segs(a, Paragraphs())] != []


def test_unicode_and_whitespace_normalised():
    composed, decomposed = "café  menu", "café menu"
    assert segs(composed)[0].id == segs(decomposed)[0].id


def test_repeated_lines_get_distinct_ids():
    s = segs("---\nA\n---")
    assert len({x.id for x in s}) == 3


def test_external_chunks_keep_their_keys():
    pieces = ExternalChunks().split([{"text": "a", "key": "k1"}, ("b", "k2"), "c"])
    assert pieces == [Piece("a", "k1"), Piece("b", "k2"), Piece("c")]


# -- set difference ------------------------------------------------------------------


def materialised(text):
    new = segs(text)
    state = apply({}, set_difference([], new), "v1")
    return state, {s.id: s.text for s in new}


def test_one_changed_line_is_one_remove_and_one_add_at_the_same_key():
    state, by_id = materialised("a\nb\nc\nd")
    new = segs("a\nB\nc\nd")
    ops = set_difference(ordered(state), new)
    assert sorted(o.kind for o in ops) == ["add", "remove"]
    removed = next(o for o in ops if o.kind == "remove")
    added = next(o for o in ops if o.kind == "add")
    assert added.order_key == state[removed.segment_id].order_key
    by_id.update({s.id: s.text for s in new})
    assert texts(apply(state, ops), by_id) == ["a", "B", "c", "d"]


def test_identical_text_is_a_no_op():
    state, _ = materialised("a\nb")
    assert set_difference(ordered(state), segs("a\n  b  \n\n")) == []


def test_a_moved_line_is_one_move():
    state, by_id = materialised("a\nb\nc\nd\ne")
    new = segs("a\nc\nd\ne\nb")
    ops = set_difference(ordered(state), new)
    assert [o.kind for o in ops] == ["move"]
    assert texts(apply(state, ops), by_id) == ["a", "c", "d", "e", "b"]


def test_inserts_keep_existing_keys():
    state, by_id = materialised("a\nc")
    new = segs("x\na\nb\nc\ny")
    ops = set_difference(ordered(state), new)
    assert all(o.kind == "add" for o in ops) and len(ops) == 3
    by_id.update({s.id: s.text for s in new})
    assert texts(apply(state, ops), by_id) == ["x", "a", "b", "c", "y"]


def test_keyed_chunks_pair_edits_by_key():
    chunks = ExternalChunks()
    new1 = hash_pieces(chunks.split([("alpha", "k1"), ("beta", "k2")]), N)
    state = apply({}, set_difference([], new1))
    new2 = hash_pieces(chunks.split([("alpha", "k1"), ("beta revised", "k2")]), N)
    keys = {s.id: s.key for s in new1}
    ops = set_difference(ordered(state), new2, keys)
    removed = next(o for o in ops if o.kind == "remove")
    added = next(o for o in ops if o.kind == "add")
    assert added.order_key == state[removed.segment_id].order_key


def test_random_revisions_reproduce_the_text():
    rng = random.Random(3)
    words = [f"w{i}" for i in range(40)]
    current = rng.sample(words, 15)
    state, by_id = materialised("\n".join(current))
    for _ in range(60):
        nxt = list(current)
        for _ in range(rng.randint(1, 4)):
            action = rng.choice(["add", "remove", "move"])
            if action == "add":
                w = rng.choice([w for w in words if w not in nxt] or ["zz"])
                if w not in nxt:
                    nxt.insert(rng.randint(0, len(nxt)), w)
            elif action == "remove" and len(nxt) > 1:
                nxt.pop(rng.randrange(len(nxt)))
            elif len(nxt) > 1:
                nxt.insert(
                    rng.randint(0, len(nxt) - 1), nxt.pop(rng.randrange(len(nxt)))
                )
        new = segs("\n".join(nxt))
        by_id.update({s.id: s.text for s in new})
        state = apply(state, set_difference(ordered(state), new))
        assert texts(state, by_id) == nxt
        current = nxt


# -- DAG, merge ------------------------------------------------------------------


def P(sid, key, since="v"):
    return Placed(sid, key, since)


def test_three_way_combines_independent_changes():
    base = {"a": P("a", "1"), "b": P("b", "2"), "c": P("c", "3")}
    ours = {"a": P("a", "1"), "c": P("c", "3"), "x": P("x", "4")}  # removed b, added x
    theirs = {"a": P("a", "1"), "b": P("b", "2"), "c": P("c", "3"), "y": P("y", "5")}
    merged = three_way(base, ours, theirs)
    assert set(merged) == {"a", "c", "x", "y"}


def test_three_way_refuses_two_different_edits_of_one_segment():
    base = {"a": P("a", "1"), "b": P("b", "2")}
    ours = {"a": P("a", "1"), "b1": P("b1", "2")}
    theirs = {"a": P("a", "1"), "b2": P("b2", "2")}
    with pytest.raises(MergeConflict):
        three_way(base, ours, theirs)


def test_three_way_refuses_edit_against_delete():
    base = {"a": P("a", "1"), "b": P("b", "2")}
    ours = {"a": P("a", "1")}
    theirs = {"a": P("a", "1"), "b2": P("b2", "2")}
    with pytest.raises(MergeConflict):
        three_way(base, ours, theirs)


def test_materialiser_walks_branches_and_merges():
    from datetime import date

    from recensio.model import Op

    def v(vid, n, parents):
        return Version(
            id=vid,
            document_id="d",
            number=n,
            parents=parents,
            effective_from=date(2026, 1, 1),
        )

    versions = {
        "v1": v("v1", 1, []),
        "v2": v("v2", 2, ["v1"]),
        "v3": v("v3", 3, ["v1"]),
        "v4": v("v4", 4, ["v2", "v3"]),
    }
    ops = {
        "v1": [
            Op(kind="add", segment_id="a", order_key="V"),
            Op(kind="add", segment_id="b", order_key="k"),
        ],
        "v2": [Op(kind="add", segment_id="c", order_key="s")],
        "v3": [Op(kind="remove", segment_id="a")],
        "v4": [],
    }
    m = Materialiser(versions)
    states = m.states(["v4", "v2"], ops, {})
    assert set(states["v4"]) == {"b", "c"}
    assert set(states["v2"]) == {"a", "b", "c"}
    # with a snapshot at v2, v1's ops are not needed for v2
    m2 = Materialiser(versions, {"v2"})
    assert "v1" not in m2.required(["v2"])
