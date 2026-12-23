"""Optional debug collection for `Pipeline.search`: what each stage did.

    trace = SearchTrace()
    hits = await pipe.search("refund window", k=5, corpus=corpus, as_of=d, trace=trace)
    last = trace.rounds[-1]
    last.channels        # per channel: its ranked hits, as the channel returned them
    last.dropped         # what the point-in-time filter removed, each with a reason
    last.fused           # the fused list of what is in force (filtered first)
    last.collapsed       # repeats folded into another hit (see `Dedupe`)

Off by default: without `trace=` the pipeline runs exactly as before. The
trace only observes; it never changes which hits come back or their order.
"""

from dataclasses import dataclass, field

from recensio.filters import as_of_for
from recensio.records import GLOBAL_TAG, Record
from recensio.retrieval.channels import Context
from recensio.retrieval.dedupe import Collapsed
from recensio.retrieval.hit import Hit

# Why the point-in-time filter dropped a candidate.
DROP_REASONS = (
    "not_yet_valid",  # valid_from is after the date asked about
    "superseded",  # valid_to is on or before it
    "wrong_scope",  # another scope's record
    "overlaid",  # a global record of a document the scope overlays
    "no_provenance",  # unknown to the ledger, and the filter drops unknowns
    "filtered",  # anything else the filter refused
)


@dataclass
class ChannelRun:
    name: str
    hits: list[Hit]
    ms: float = 0.0


@dataclass
class Dropped:
    """A candidate the point-in-time filter removed.

    `stage` is "filter" when a channel returned it and the filter took it out
    of that channel's list, or "pushdown" when a channel that filters while
    it searches (BM25, exact, dense) never returned it: the trace then finds
    it with an unfiltered lexical probe, so you can still see what was
    withheld and why. The probe runs only when tracing; results are the same.
    """

    hit: Hit
    reason: str
    stage: str = "filter"


@dataclass
class Round:
    """One pass of the channels at one depth (`limit`)."""

    limit: int
    channels: list[ChannelRun] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)
    fused: list[Hit] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    dropped: list[Dropped] = field(default_factory=list)
    collapsed: list[Collapsed] = field(default_factory=list)
    saturated: bool = False


@dataclass
class SearchTrace:
    rounds: list[Round] = field(default_factory=list)
    reranked: bool = False
    stages_ms: dict[str, float] = field(default_factory=dict)
    # the query the text-scoring channels saw, when the pipeline rewrites it
    query: str | None = None
    # look up candidates a filtering channel withheld (Dropped stage "pushdown")
    probe_withheld: bool = True

    @property
    def last(self) -> Round | None:
        return self.rounds[-1] if self.rounds else None


def drop_reason(hit: Hit, ctx: Context) -> str:
    """Why `PointInTime` would refuse `hit` in this context."""
    record: Record | None = None
    if ctx.corpus is not None:
        record = ctx.corpus.record(hit.id)
    if record is None and hit.has_provenance():
        record = hit.record()
    if record is None:
        return "no_provenance"
    md = record.flat()
    tag = md["rc_scope"]
    if ctx.scope is None and tag != GLOBAL_TAG:
        return "wrong_scope"
    if ctx.scope is not None and tag not in (GLOBAL_TAG, ctx.scope):
        return "wrong_scope"
    if ctx.scope is not None and tag == GLOBAL_TAG and md["rc_doc"] in ctx.overlaid:
        return "overlaid"
    on = as_of_for(ctx.as_of, md, ctx.basis_field)
    if on is not None:
        if record.valid_from is not None and record.valid_from > on:
            return "not_yet_valid"
        if record.valid_to is not None and record.valid_to <= on:
            return "superseded"
    return "filtered"


__all__ = [
    "DROP_REASONS",
    "ChannelRun",
    "Collapsed",
    "Dropped",
    "Round",
    "SearchTrace",
    "drop_reason",
]
