"""Scoring one query's hits, and aggregating scores per tag.

Relevance is judged per *target*: a target is found by the first hit in the
top k that matches it, and is credited once, so a document with many
matching lines cannot inflate nDCG past 1.

- recall@k: targets found / targets expected.
- precision@k: hits that match any expected target / k.
- MRR: 1 / rank of the first relevant hit (0 if none).
- nDCG@k: graded gains of credited hits, against the ideal ordering.
- hit rate: queries with at least one target found.
- temporal violations: hits not in force at the query's as_of (valid_from
  after it: "not_yet_valid"; valid_to at or before it: "superseded"), hits
  from another scope ("wrong_scope"), and hits matching a `must_not` target
  ("must_not"). The rate is violating hits / hits returned; it must be 0.
- channels: for every credited hit, each channel in its `why`; a hit only
  one channel found is that channel's unique find.
- duplicates: hits in the top k whose text repeats an earlier hit's, exactly
  after normalising case and whitespace, or nearly (token-set Jaccard at or
  above `near_duplicate`, 0.9 by default). The rate is duplicate hits /
  hits returned.
- latency p50 / p95 cover every query; the empty-result rate covers the
  queries that expect something (an empty answer is right for a probe
  that only checks nothing leaks in early).
"""

import math
from datetime import date
from typing import Iterable, Mapping, Sequence

from pydantic import BaseModel, Field

from recensio.eval.golden import GoldenQuery, Target
from recensio.filters import as_of_for
from recensio.retrieval.dedupe import jaccard, normalise, token_set
from recensio.retrieval.hit import Hit

VIOLATIONS = ("not_yet_valid", "superseded", "wrong_scope", "must_not")


class HitView(BaseModel):
    """What a report keeps of a hit."""

    rank: int
    id: str
    document: str = ""
    segment: str = ""
    version: int | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    start: int | None = None
    end: int | None = None
    score: float = 0.0
    why: list[str] = Field(default_factory=list)
    relevant: bool = False
    violation: str | None = None
    duplicate: bool = False
    text: str = ""


class QueryResult(BaseModel):
    id: str
    query: str
    tags: list[str] = Field(default_factory=list)
    k: int
    scored: bool
    latency_ms: float
    stages_ms: dict[str, float] = Field(default_factory=dict)
    n_hits: int
    recall: float | None = None
    precision: float | None = None
    rr: float | None = None
    ndcg: float | None = None
    found: list[int | None] = Field(
        default_factory=list, description="rank (1-based) per expected target"
    )
    missed: list[str] = Field(default_factory=list)
    violations: dict[str, int] = Field(default_factory=dict)
    duplicates: int = Field(0, description="hits repeating an earlier hit's text")
    relevant_channels: dict[str, int] = Field(default_factory=dict)
    unique_channels: dict[str, int] = Field(default_factory=dict)
    hit_channels: dict[str, int] = Field(default_factory=dict)
    credited: int = Field(0, description="hits credited to a target")
    hits: list[HitView] = Field(default_factory=list)
    error: str | None = None
    plan: str | None = Field(None, description="fingerprint of the plan, if planned")


def violation(hit: Hit, query: GoldenQuery, basis_field: str = "basis") -> str | None:
    for target in query.must_not:
        if target.matches(hit):
            return "must_not"
    if query.scope is not None and hit.scope not in (None, query.scope):
        return "wrong_scope"
    if query.scope is None and hit.scope is not None:
        return "wrong_scope"
    if not hit.has_provenance() or query.as_of is None:
        return None
    on = as_of_for(query.as_of, hit.metadata, basis_field)
    if on is None:
        return None
    if hit.valid_from is not None and hit.valid_from > on:
        return "not_yet_valid"
    if hit.valid_to is not None and hit.valid_to <= on:
        return "superseded"
    return None


def duplicate_flags(texts: Sequence[str], near: float = 0.9) -> list[bool]:
    """True for each text that repeats an earlier one (exactly, or with a
    token-set Jaccard similarity of at least `near`): the rule `Dedupe`
    applies in the pipeline."""
    seen_exact: set[str] = set()
    seen_sets: list[frozenset[str]] = []
    out = []
    for text in texts:
        norm = normalise(text)
        tokens = token_set(norm)
        dup = norm in seen_exact or any(
            jaccard(tokens, other) >= near for other in seen_sets
        )
        out.append(dup)
        seen_exact.add(norm)
        seen_sets.append(tokens)
    return out


def _dcg(gains: Sequence[float]) -> float:
    return sum(g / math.log2(i + 2) for i, g in enumerate(gains))


def score_query(
    query: GoldenQuery,
    hits: Sequence[Hit],
    k: int,
    latency_ms: float,
    *,
    stages_ms: Mapping[str, float] | None = None,
    keep_hits: int = 10,
    basis_field: str = "basis",
    text_chars: int = 160,
    near_duplicate: float = 0.9,
) -> QueryResult:
    top = list(hits[:k])
    dups = duplicate_flags([h.text for h in top], near_duplicate)
    targets: list[Target] = query.expected
    found: list[int | None] = [None] * len(targets)
    gains = [0.0] * len(top)
    views: list[HitView] = []
    violations: dict[str, int] = {}
    relevant_ch: dict[str, int] = {}
    unique_ch: dict[str, int] = {}
    hit_ch: dict[str, int] = {}
    relevant_hits = credited = 0
    first_relevant: int | None = None
    for rank, hit in enumerate(top, 1):
        matched = [i for i, t in enumerate(targets) if t.matches(hit)]
        relevant = bool(matched)
        for c in hit.why:
            hit_ch[c] = hit_ch.get(c, 0) + 1
        if relevant:
            relevant_hits += 1
            first_relevant = first_relevant or rank
            fresh = [i for i in matched if found[i] is None]
            if fresh:
                for i in fresh:
                    found[i] = rank
                gains[rank - 1] = max(targets[i].grade for i in fresh)
                credited += 1
                for c in hit.why:
                    relevant_ch[c] = relevant_ch.get(c, 0) + 1
                if len(hit.why) == 1:
                    c = hit.why[0]
                    unique_ch[c] = unique_ch.get(c, 0) + 1
        v = violation(hit, query, basis_field)
        if v:
            violations[v] = violations.get(v, 0) + 1
        if rank <= keep_hits:
            views.append(
                HitView(
                    rank=rank,
                    id=hit.id,
                    document=hit.document_key or hit.document_id,
                    segment=hit.segment_id,
                    version=hit.version_number,
                    valid_from=hit.valid_from,
                    valid_to=hit.valid_to,
                    start=hit.start,
                    end=hit.end,
                    score=round(hit.score, 6),
                    why=list(hit.why),
                    relevant=relevant,
                    violation=v,
                    duplicate=dups[rank - 1],
                    text=hit.text[:text_chars],
                )
            )
    result = QueryResult(
        id=query.id,
        query=query.query,
        tags=list(query.tags),
        k=k,
        scored=query.scored,
        latency_ms=round(latency_ms, 3),
        stages_ms={s: round(v, 3) for s, v in (stages_ms or {}).items()},
        n_hits=len(top),
        violations=violations,
        relevant_channels=relevant_ch,
        unique_channels=unique_ch,
        hit_channels=hit_ch,
        duplicates=sum(dups),
        credited=credited,
        hits=views,
    )
    if query.scored:
        ideal = sorted((t.grade for t in targets), reverse=True)[:k]
        idcg = _dcg(ideal)
        result.recall = sum(f is not None for f in found) / len(targets)
        result.precision = relevant_hits / k
        result.rr = 1.0 / first_relevant if first_relevant else 0.0
        result.ndcg = _dcg(gains) / idcg if idcg else 0.0
        result.found = found
        result.missed = [t.label() for t, f in zip(targets, found) if f is None]
    return result


class ChannelStats(BaseModel):
    relevant: int = 0
    unique: int = 0
    hits: int = 0
    share: float = Field(0.0, description="relevant / all credited relevant hits")


class Metrics(BaseModel):
    n: int = 0
    n_scored: int = 0
    recall: float | None = None
    precision: float | None = None
    mrr: float | None = None
    ndcg: float | None = None
    hit_rate: float | None = None
    recall_at: dict[int, float] = Field(
        default_factory=dict, description="recall at cutoffs below k (1, 3, 5)"
    )
    temporal_violation_rate: float = 0.0
    temporal_violation_queries: float = 0.0
    violations: dict[str, int] = Field(default_factory=dict)
    empty_rate: float = 0.0
    duplicate_rate: float = 0.0
    duplicate_queries: float = 0.0
    errors: int = 0
    latency_p50_ms: float = 0.0
    latency_p95_ms: float = 0.0
    latency_mean_ms: float = 0.0
    stages_p50_ms: dict[str, float] = Field(default_factory=dict)
    channels: dict[str, ChannelStats] = Field(default_factory=dict)


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _mean(values: Iterable[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), 6) if vals else None


def aggregate(
    results: Sequence[QueryResult], cutoffs: Sequence[int] = (1, 3, 5)
) -> Metrics:
    m = Metrics(n=len(results))
    if not results:
        return m
    scored = [r for r in results if r.scored and r.error is None]
    m.n_scored = len(scored)
    m.recall = _mean(r.recall for r in scored)
    m.precision = _mean(r.precision for r in scored)
    m.mrr = _mean(r.rr for r in scored)
    m.ndcg = _mean(r.ndcg for r in scored)
    m.hit_rate = _mean(
        1.0 if any(f is not None for f in r.found) else 0.0 for r in scored
    )
    for c in cutoffs:
        vals = [
            sum(1 for f in r.found if f is not None and f <= c) / len(r.found)
            for r in scored
            if c < r.k and r.found
        ]
        if vals:
            m.recall_at[c] = round(sum(vals) / len(vals), 6)
    total_hits = sum(r.n_hits for r in results)
    bad = 0
    for r in results:
        for kind, n in r.violations.items():
            m.violations[kind] = m.violations.get(kind, 0) + n
            bad += n
    m.temporal_violation_rate = round(bad / total_hits, 6) if total_hits else 0.0
    m.temporal_violation_queries = round(
        sum(1 for r in results if r.violations) / len(results), 6
    )
    pool = scored or results
    m.empty_rate = round(sum(1 for r in pool if r.n_hits == 0) / len(pool), 6)
    m.duplicate_rate = (
        round(sum(r.duplicates for r in results) / total_hits, 6) if total_hits else 0.0
    )
    m.duplicate_queries = round(
        sum(1 for r in results if r.duplicates) / len(results), 6
    )
    m.errors = sum(1 for r in results if r.error)
    lat = [r.latency_ms for r in results]
    m.latency_p50_ms = round(percentile(lat, 50), 3)
    m.latency_p95_ms = round(percentile(lat, 95), 3)
    m.latency_mean_ms = round(sum(lat) / len(lat), 3)
    stages = sorted({s for r in results for s in r.stages_ms})
    m.stages_p50_ms = {
        s: round(
            percentile([r.stages_ms[s] for r in results if s in r.stages_ms], 50), 3
        )
        for s in stages
    }
    channels: dict[str, ChannelStats] = {}
    for r in results:
        for c, n in r.hit_channels.items():
            channels.setdefault(c, ChannelStats()).hits += n
        for c, n in r.relevant_channels.items():
            channels.setdefault(c, ChannelStats()).relevant += n
        for c, n in r.unique_channels.items():
            channels.setdefault(c, ChannelStats()).unique += n
    credited = sum(r.credited for r in results)
    for stats in channels.values():
        stats.share = round(stats.relevant / credited, 6) if credited else 0.0
    m.channels = dict(sorted(channels.items()))
    return m


def by_tag(
    results: Sequence[QueryResult], cutoffs: Sequence[int] = (1, 3, 5)
) -> dict[str, Metrics]:
    groups: dict[str, list[QueryResult]] = {}
    for r in results:
        for t in r.tags:
            groups.setdefault(t, []).append(r)
    return {t: aggregate(rs, cutoffs) for t, rs in sorted(groups.items())}
