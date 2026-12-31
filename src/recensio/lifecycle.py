"""Lifecycles, in one place: version states, the moves allowed between them,
and the kinds of ops and change sets.

    draft ──publish──▶ published ──withdraw──▶ withdrawn
      └───────────────withdraw──────────────────▲

A version starts as a draft (`ingest(..., draft=True)`) or published.
`publish` moves a draft to published; `withdraw` moves a draft or a
published version to withdrawn, which is final. Every status the ledger
sets goes through `transition`, which raises `IllegalTransition` (an
`InvalidOps`) for any other move, and every status check goes through the
predicates here (`is_live`, `is_draft`, ...), also available as
`Version.is_live` and friends.

The enums are `str` subclasses, so `VersionStatus.PUBLISHED == "published"`
and the models, which store their plain string values, compare equal to them.
"""

from enum import Enum
from typing import Any, Mapping

from recensio.errors import InvalidOps

__all__ = [
    "TRANSITIONS",
    "ChangeType",
    "IllegalTransition",
    "OpType",
    "ExpiryFallback",
    "VersionStatus",
    "can_transition",
    "check_transition",
    "initial_status",
    "is_draft",
    "is_live",
    "is_published",
    "is_withdrawn",
    "status_of",
    "transition",
]


class VersionStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"
    WITHDRAWN = "withdrawn"

    def __str__(self) -> str:
        return self.value


class ExpiryFallback(str, Enum):
    """What is in force once a version expires (`Version.on_expiry`).

    PREVIOUS: the version that was in force before it, as if it had never
    been published from its effective date on (a promotion ends, the
    standing rule shows through). NONE: nothing; the document has no text
    in force from the expiry on, until a later version takes effect.
    """

    PREVIOUS = "previous"
    NONE = "none"

    def __str__(self) -> str:
        return self.value


class OpType(str, Enum):
    """The kinds of op a version records (`Op.kind`)."""

    ADD = "add"
    REMOVE = "remove"
    MOVE = "move"

    def __str__(self) -> str:
        return self.value


class ChangeType(str, Enum):
    """The kinds of change set sinks receive (`ChangeSet.kind`)."""

    PUBLISH = "publish"  # a version became visible
    WITHDRAW = "withdraw"  # a version stopped resolving
    PURGE = "purge"  # compaction removed records for good
    EVICT = "evict"  # records left the hot index
    RESTORE = "restore"  # an archive was restored

    def __str__(self) -> str:
        return self.value

    @property
    def deletes(self) -> bool:
        """Whether removed records are deleted from an index (else closed)."""
        return self in (ChangeType.PURGE, ChangeType.EVICT)


TRANSITIONS: Mapping[VersionStatus, frozenset[VersionStatus]] = {
    VersionStatus.DRAFT: frozenset({VersionStatus.PUBLISHED, VersionStatus.WITHDRAWN}),
    VersionStatus.PUBLISHED: frozenset({VersionStatus.WITHDRAWN}),
    VersionStatus.WITHDRAWN: frozenset(),
}

# The change set a move emits.
CHANGE_FOR: Mapping[VersionStatus, ChangeType] = {
    VersionStatus.PUBLISHED: ChangeType.PUBLISH,
    VersionStatus.WITHDRAWN: ChangeType.WITHDRAW,
}


class IllegalTransition(InvalidOps):
    """A status change the version lifecycle does not allow."""

    def __init__(
        self, current: VersionStatus, target: VersionStatus, message: str = ""
    ) -> None:
        self.current = current
        self.target = target
        super().__init__(
            message or f"a {current.value} version cannot become {target.value}"
        )


def _messages(current: VersionStatus, target: VersionStatus) -> str:
    if target is VersionStatus.PUBLISHED:
        return "only a draft can be published"
    if current is VersionStatus.WITHDRAWN:
        return "already withdrawn"
    return ""


def status_of(version: Any) -> VersionStatus:
    """A version's state (withdrawn once it has a `withdrawn_at`)."""
    if getattr(version, "withdrawn_at", None) is not None:
        return VersionStatus.WITHDRAWN
    return VersionStatus(version.status)


def initial_status(draft: bool) -> VersionStatus:
    return VersionStatus.DRAFT if draft else VersionStatus.PUBLISHED


def can_transition(current: VersionStatus | str, target: VersionStatus | str) -> bool:
    return VersionStatus(target) in TRANSITIONS[VersionStatus(current)]


def check_transition(current: VersionStatus | str, target: VersionStatus | str) -> None:
    """Raise `IllegalTransition` unless `current -> target` is allowed."""
    cur, tgt = VersionStatus(current), VersionStatus(target)
    if tgt not in TRANSITIONS[cur]:
        raise IllegalTransition(cur, tgt, _messages(cur, tgt))


def transition(version: Any, target: VersionStatus | str, **updates: Any) -> Any:
    """A copy of `version` moved to `target` (with `updates`), or
    `IllegalTransition`. The version itself is not changed."""
    tgt = VersionStatus(target)
    check_transition(status_of(version), tgt)
    return version.model_copy(update={**updates, "status": tgt.value})


def is_draft(version: Any) -> bool:
    return version.status == VersionStatus.DRAFT


def is_published(version: Any) -> bool:
    """Published status (a withdrawn version's status is "withdrawn")."""
    return version.status == VersionStatus.PUBLISHED


def is_withdrawn(version: Any) -> bool:
    return getattr(version, "withdrawn_at", None) is not None


def is_live(version: Any) -> bool:
    """Published and not withdrawn: the version can resolve from now on."""
    return is_published(version) and not is_withdrawn(version)
