"""Set difference: the ops that turn the head's segments into a revised text.

Unchanged segments keep their identity and order key. The kept segments that
stay in order are found as a longest increasing subsequence (the patience
diff on unique segments), so a moved paragraph is one move, not "remove
everything, add everything". Between two kept anchors, a removed segment and
an added one are paired as an *edit* (same stable key, else position), and
the new text takes the old order key.
"""

from bisect import bisect_left
from typing import Mapping, Sequence

from recensio.keys import spread
from recensio.lifecycle import OpType
from recensio.model import Op, Placed
from recensio.segment import Segment


def _lis(values: Sequence[int]) -> set[int]:
    """Indexes (into `values`) of one longest strictly increasing subsequence."""
    tails: list[int] = []
    tails_at: list[int] = []
    previous = [-1] * len(values)
    for i, v in enumerate(values):
        j = bisect_left(tails, v)
        if j == len(tails):
            tails.append(v)
            tails_at.append(i)
        else:
            tails[j] = v
            tails_at[j] = i
        previous[i] = tails_at[j - 1] if j else -1
    out: set[int] = set()
    i = tails_at[-1] if tails_at else -1
    while i >= 0:
        out.add(i)
        i = previous[i]
    return out


def set_difference(
    head: Sequence[Placed],
    new: Sequence[Segment],
    keys: Mapping[str, str | None] | None = None,
) -> list[Op]:
    """Ops from the ordered `head` to the `new` segments (both duplicate-free)."""
    keys = keys or {}
    head_pos = {p.segment_id: i for i, p in enumerate(head)}
    new_ids = {s.id for s in new}
    common = [(i, head_pos[s.id]) for i, s in enumerate(new) if s.id in head_pos]
    anchors_at = _lis([pos for _, pos in common])
    anchor_new = {common[i][0] for i in anchors_at}

    # Gaps: runs of new segments between anchors, with the head's removed
    # segments that lay between the same anchors.
    ops: list[Op] = []
    gaps: list[tuple[str | None, str | None, list[Segment], list[Placed]]] = []
    lo_key: str | None = None
    lo_pos = -1
    pending: list[Segment] = []
    for i, seg in enumerate(new):
        if i in anchor_new:
            pos = head_pos[seg.id]
            removed = [p for p in head[lo_pos + 1 : pos] if p.segment_id not in new_ids]
            gaps.append((lo_key, head[pos].order_key, pending, removed))
            lo_key, lo_pos, pending = head[pos].order_key, pos, []
        else:
            pending.append(seg)
    removed = [p for p in head[lo_pos + 1 :] if p.segment_id not in new_ids]
    gaps.append((lo_key, None, pending, removed))

    for lo, hi, items, removed in gaps:
        ops.extend(Op(kind=OpType.REMOVE, segment_id=p.segment_id) for p in removed)
        ops.extend(_place(lo, hi, items, removed, head_pos, keys))
    return ops


def _pair(
    items: Sequence[Segment],
    removed: Sequence[Placed],
    head_pos: Mapping[str, int],
    keys: Mapping[str, str | None],
) -> dict[str, str]:
    """New segment id -> the order key of the removed segment it edits."""
    added = [s for s in items if s.id not in head_pos]
    pairs: dict[str, str] = {}
    free = list(removed)
    by_key = {keys.get(p.segment_id): p for p in removed if keys.get(p.segment_id)}
    for seg in added:
        if seg.key and seg.key in by_key and by_key[seg.key] in free:
            pairs[seg.id] = by_key[seg.key].order_key
            free.remove(by_key[seg.key])
    unpaired = [s for s in added if s.id not in pairs and not s.key]
    unkeyed = [p for p in free if not keys.get(p.segment_id)]
    for seg, old in zip(unpaired, unkeyed):
        pairs[seg.id] = old.order_key
    return pairs


def _place(
    lo: str | None,
    hi: str | None,
    items: Sequence[Segment],
    removed: Sequence[Placed],
    head_pos: Mapping[str, int],
    keys: Mapping[str, str | None],
) -> list[Op]:
    pairs = _pair(items, removed, head_pos, keys)
    assigned: dict[str, str] = {}
    run: list[Segment] = []
    prev = lo

    def flush(upper: str | None) -> None:
        nonlocal run
        for seg, key in zip(run, spread(prev, upper, len(run))):
            assigned[seg.id] = key
        run = []

    for seg in items:
        reused = pairs.get(seg.id)
        if (
            reused is not None
            and (prev is None or reused > prev)
            and (hi is None or reused < hi)
        ):
            flush(reused)
            assigned[seg.id] = reused
            prev = reused
            continue
        run.append(seg)
    flush(hi)
    ops: list[Op] = []
    for seg in items:
        kind = OpType.MOVE if seg.id in head_pos else OpType.ADD
        ops.append(Op(kind=kind, segment_id=seg.id, order_key=assigned[seg.id]))
    return ops
