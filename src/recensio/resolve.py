"""Bitemporal resolution, pure: which version is in force on a date.

`resolve(as_of, scope, known_at)` picks, among the versions visible to the
scope as known at `known_at`, the one with the greatest `effective_from` on
or before `as_of` (ties: the latest published, then the highest number).

Visible means: published at or before `known_at` (drafts never), not
withdrawn as of `known_at`, and either global (scope None) or the caller's
own scope. A scope's versions are an *overlay* on the global line: the best
global candidate G and the best scope candidate F are found separately. If
one descends from the other the newer wins; otherwise the scope's changes are
carried forward onto the newer global text with a three-way merge, so a
global revision never silently drops a scope's overlay (and an overlay never
hides a later global revision).

Expiry: a version with `expires_on` is in force on `[effective_from,
expires_on)`. From its expiry on, its `on_expiry` decides: PREVIOUS lets the
best version from a strictly earlier effective date show through (corrections
sharing its date were replaced by it, so they don't), NONE leaves nothing in
force on that line. With no date (`as_of=None`) expiry does not apply.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Mapping

from recensio.dag import ancestors
from recensio.lifecycle import ExpiryFallback
from recensio.model import Tombstone, Version


def visible(v: Version, scope: str | None, known_at: datetime | None) -> bool:
    if v.scope is not None and v.scope != scope:
        return False
    if v.published_at is None:
        return False
    if known_at is not None and v.published_at > known_at:
        return False
    if v.withdrawn_at is not None and (known_at is None or v.withdrawn_at <= known_at):
        return False
    return True


def precedence(v: Version) -> tuple:
    return (v.effective_from, v.published_at or v.recorded_at, v.number)


def expired(v: Version, as_of: date | None) -> bool:
    return as_of is not None and v.expires_on is not None and v.expires_on <= as_of


def _best(candidates: Iterable[Version], as_of: date | None) -> Version | None:
    pool = [v for v in candidates if as_of is None or v.effective_from <= as_of]
    while pool:
        top = max(pool, key=precedence)
        if not expired(top, as_of):
            return top
        if top.on_expiry == ExpiryFallback.NONE:
            return None
        pool = [v for v in pool if v.effective_from < top.effective_from]
    return None


@dataclass(frozen=True)
class Choice:
    """The version in force, and the other line to combine it with, if any."""

    primary: Version
    other: Version | None = None


def choose(
    versions: Mapping[str, Version],
    as_of: date | None,
    scope: str | None = None,
    known_at: datetime | None = None,
) -> Choice | None:
    seen = [v for v in versions.values() if visible(v, scope, known_at)]
    g = _best((v for v in seen if v.scope is None), as_of)
    f = _best((v for v in seen if v.scope is not None), as_of) if scope else None
    if f is None or g is None:
        chosen = f or g
        return Choice(chosen) if chosen else None
    if g.id in ancestors(versions, f.id):
        return Choice(f)
    if f.id in ancestors(versions, g.id):
        return Choice(g)
    primary, other = (f, g) if precedence(f) >= precedence(g) else (g, f)
    return Choice(primary, other)


def boundaries(
    versions: Mapping[str, Version],
    scope: str | None = None,
    known_at: datetime | None = None,
) -> list[date]:
    """Every date on which the answer for this scope can change."""
    seen = [v for v in versions.values() if visible(v, scope, known_at)]
    return sorted(
        {v.effective_from for v in seen}
        | {v.expires_on for v in seen if v.expires_on is not None}
    )


def in_compacted_range(
    tombstones: Iterable[Tombstone], known_at: datetime | None
) -> bool:
    if known_at is None:
        return False
    return any(t.recorded_from <= known_at <= t.recorded_to for t in tombstones)
