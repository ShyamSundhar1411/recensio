"""The version DAG, pure: materialise, merge, diff. No I/O.

A version stores ops against its first parent. Its segments are

    segments(parent) - removed + added        (moves re-key a kept segment)

Merge semantics. A version with several parents is a merge. Its state is the
three-way merge of its parents against their lowest common ancestor (LCA),
folded left over the parents, and then its own ops (a conflict resolution, if
any) are applied. Per segment, relative to the LCA:

- a segment one side removed and the other kept is removed;
- a segment either side added is present (once, if both added it);
- a segment one side moved and the other kept takes the move;
- an *edit* is a removal plus an addition at the removed segment's order key.
  Both sides editing the same segment differently, or one side editing a
  segment the other removed, is a conflict, and the merge is refused
  (`MergeConflict`); the caller must resolve it explicitly with ops.

When two common ancestors are both lowest (a criss-cross), the most recent
(highest number) is used.
"""

from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from recensio.errors import InvalidOps, LedgerError
from recensio.lifecycle import OpType
from recensio.model import Op, Placed, State, Version

__all__ = [
    "InvalidOps",
    "LedgerError",
    "Materialiser",
    "MergeConflict",
    "ancestors",
    "apply_ops",
    "descendants",
    "diff_states",
    "lowest_common_ancestor",
    "ops_between",
    "ordered",
    "three_way",
]


class MergeConflict(LedgerError):
    def __init__(self, conflicts: list[str]) -> None:
        super().__init__("; ".join(conflicts))
        self.conflicts = conflicts


def apply_ops(state: State, ops: Iterable[Op], version_id: str) -> State:
    """Apply ops in place (removes, then moves, then adds) and return the state."""
    ops = list(ops)
    for op in ops:
        if op.kind == OpType.REMOVE and state.pop(op.segment_id, None) is None:
            raise InvalidOps(f"remove of a segment not present: {op.segment_id}")
    for op in ops:
        if op.kind == OpType.MOVE:
            placed = state.get(op.segment_id)
            if placed is None:
                raise InvalidOps(f"move of a segment not present: {op.segment_id}")
            state[op.segment_id] = Placed(op.segment_id, op.order_key, placed.since)
    for op in ops:
        if op.kind == OpType.ADD:
            if op.segment_id in state:
                raise InvalidOps(f"add of a segment already present: {op.segment_id}")
            state[op.segment_id] = Placed(op.segment_id, op.order_key, version_id)
    return state


def ordered(state: State) -> list[Placed]:
    return sorted(state.values(), key=lambda p: (p.order_key, p.segment_id))


def ancestors(versions: Mapping[str, Version], vid: str) -> set[str]:
    """`vid` and every version it descends from."""
    seen: set[str] = set()
    stack = [vid]
    while stack:
        current = stack.pop()
        if current in seen or current not in versions:
            continue
        seen.add(current)
        stack.extend(versions[current].parents)
    return seen


def descendants(versions: Mapping[str, Version], vid: str) -> set[str]:
    children: dict[str, list[str]] = {}
    for v in versions.values():
        for p in v.parents:
            children.setdefault(p, []).append(v.id)
    seen: set[str] = set()
    stack = list(children.get(vid, []))
    while stack:
        current = stack.pop()
        if current not in seen:
            seen.add(current)
            stack.extend(children.get(current, []))
    return seen


def lowest_common_ancestor(
    versions: Mapping[str, Version], a: str, b: str
) -> str | None:
    common = ancestors(versions, a) & ancestors(versions, b)
    if not common:
        return None
    lowest = [
        c
        for c in common
        if not any(c != o and c in ancestors(versions, o) for o in common)
    ]
    return max(lowest, key=lambda v: versions[v].number)


def _edits(base: State, side: State) -> dict[str, frozenset[str]]:
    """For each base segment the side removed: what it put at the same order key."""
    added_at: dict[str, set[str]] = {}
    for sid, placed in side.items():
        if sid not in base:
            added_at.setdefault(placed.order_key, set()).add(sid)
    return {
        sid: frozenset(added_at.get(placed.order_key, ()))
        for sid, placed in base.items()
        if sid not in side
    }


def three_way(base: State, ours: State, theirs: State) -> State:
    """Merge `theirs` into `ours` against `base`. Raises MergeConflict."""
    ours_edits, theirs_edits = _edits(base, ours), _edits(base, theirs)
    conflicts: list[str] = []
    result = dict(ours)
    for sid, theirs_new in theirs_edits.items():
        if sid in ours:
            del result[sid]
            continue
        ours_new = ours_edits[sid]
        if ours_new and theirs_new and ours_new != theirs_new:
            conflicts.append(f"both sides edited segment {sid}")
        elif bool(ours_new) != bool(theirs_new):
            conflicts.append(f"segment {sid} edited on one side, removed on the other")
    for sid, placed in theirs.items():
        if sid not in base:
            result.setdefault(sid, placed)
        elif (
            sid in ours
            and placed.order_key != base[sid].order_key
            and ours[sid].order_key == base[sid].order_key
        ):
            result[sid] = Placed(sid, placed.order_key, ours[sid].since)
    if conflicts:
        raise MergeConflict(conflicts)
    return result


@dataclass
class Materialiser:
    """Materialise versions of one document from ops and snapshots.

    `required(target)` names the versions whose ops or snapshots are needed,
    so a store can load just those; `state(target)` then computes. The walk
    stops at the nearest snapshot, so the cost is bounded by the snapshot
    interval, not by the length of the history.
    """

    versions: Mapping[str, Version]
    snapshot_ids: set[str] = field(default_factory=set)

    def required(self, targets: Sequence[str]) -> set[str]:
        needed: set[str] = set()
        stack = list(targets)
        while stack:
            vid = stack.pop()
            if vid in needed:
                continue
            needed.add(vid)
            if vid in self.snapshot_ids:
                continue
            parents = self.versions[vid].parents
            stack.extend(parents)
            for other in parents[1:]:
                base = lowest_common_ancestor(self.versions, parents[0], other)
                if base:
                    stack.append(base)
        return needed

    def states(
        self,
        targets: Sequence[str],
        ops: Mapping[str, Sequence[Op]],
        snapshots: Mapping[str, State],
    ) -> dict[str, State]:
        needed = self.required(targets)
        order = sorted(needed, key=lambda v: self.versions[v].number)
        consumers: dict[str, int] = dict.fromkeys(needed, 0)
        merge_bases: dict[str, list[str | None]] = {}
        for vid in order:
            if vid in snapshots:
                continue
            parents = self.versions[vid].parents
            bases = [
                lowest_common_ancestor(self.versions, parents[0], other)
                for other in parents[1:]
            ]
            merge_bases[vid] = bases
            for p in list(parents) + [b for b in bases if b]:
                consumers[p] = consumers.get(p, 0) + 1
        keep = set(targets)
        memo: dict[str, State] = {}

        def take(vid: str) -> State:
            consumers[vid] -= 1
            if consumers[vid] <= 0 and vid not in keep:
                return memo.pop(vid)
            return dict(memo[vid])

        for vid in order:
            if vid in snapshots:
                memo[vid] = dict(snapshots[vid])
                continue
            parents = self.versions[vid].parents
            if not parents:
                state: State = {}
            else:
                state = take(parents[0])
                for other, base in zip(parents[1:], merge_bases[vid]):
                    theirs = take(other)
                    base_state = take(base) if base else {}
                    state = three_way(base_state, state, theirs)
            memo[vid] = apply_ops(state, ops.get(vid, ()), vid)
        return {t: memo[t] for t in targets}


def diff_states(a: State, b: State) -> tuple[list[Placed], list[Placed], list[Placed]]:
    """(added, removed, moved) going from `a` to `b`."""
    added = [p for s, p in b.items() if s not in a]
    removed = [p for s, p in a.items() if s not in b]
    moved = [p for s, p in b.items() if s in a and a[s].order_key != p.order_key]
    return (
        ordered({p.segment_id: p for p in added}),
        ordered({p.segment_id: p for p in removed}),
        ordered({p.segment_id: p for p in moved}),
    )


def ops_between(a: State, b: State) -> list[Op]:
    """Ops that turn state `a` into state `b`."""
    added, removed, moved = diff_states(a, b)
    return (
        [Op(kind=OpType.REMOVE, segment_id=p.segment_id) for p in removed]
        + [
            Op(kind=OpType.MOVE, segment_id=p.segment_id, order_key=p.order_key)
            for p in moved
        ]
        + [
            Op(kind=OpType.ADD, segment_id=p.segment_id, order_key=p.order_key)
            for p in added
        ]
    )
