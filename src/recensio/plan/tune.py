"""Tuned profiles: fusion settings learned on a dev split, checked on a test split.

    dev, test = split(golden, dev=0.7, by="document")
    profile = await tune(golden, ledger, k=5)        # splits, tunes on dev only
    profile.save("profiles/policies.json")
    hits = await ledger.search(q, 5, optimizer=Tuned.load("profiles/policies.json"))

`split` is deterministic: each query goes to dev or test by a hash of its
group key (by default the first expected document, so questions about one
document never straddle the split), stratified by the query's first tag.
`tune` runs coordinate ascent over the RRF weights, `rrf_k`, `oversample` and
the dedupe threshold on the dev split only, maximising nDCG@k with zero
temporal violations and a duplicate rate no worse than the starting
settings; the test split is scored once, at the end, for the report.

A profile is one global setting. `ProfileSettings.by_intent` is reserved for
per-intent settings (keyed by `QueryParser` intent) and is not used yet.
"""

import hashlib
import json
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from pydantic import BaseModel, Field

from recensio.clock import SYSTEM_CLOCK
from recensio.eval.golden import GoldenQuery
from recensio.plan.cost import CostOptimizer
from recensio.plan.model import Plan
from recensio.plan.planner import Draft, PlanContext
from recensio.retrieval.corpus import Corpus
from recensio.retrieval.dedupe import Dedupe

FORMAT = "recensio.profile/1"
WEIGHTS = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0)
RRF_K = (10, 30, 60, 100)
OVERSAMPLE = (2, 4, 6)
DEDUPE = (0.85, 0.9, 0.95)


class ProfileSettings(BaseModel):
    weights: dict[str, float]
    rrf_k: int = 60
    oversample: int = 4
    dedupe: float | None = 0.9
    by_intent: dict[str, "ProfileSettings"] = Field(
        default_factory=dict, description="reserved: per-intent settings, not used yet"
    )


class Split(BaseModel):
    by: str
    dev_fraction: float
    seed: int
    dev: list[str]
    test: list[str]


class Profile(BaseModel):
    format: str = FORMAT
    settings: ProfileSettings
    objective: str = "ndcg"
    k: int
    metrics: dict[str, dict[str, dict[str, float]]] = Field(
        default_factory=dict, description="split -> default|tuned -> metric -> value"
    )
    split: Split
    golden_hash: str
    corpus_fingerprint: str
    recensio_version: str = ""
    created_at: datetime

    @property
    def hash(self) -> str:
        raw = json.dumps(
            {
                "settings": self.settings.model_dump(),
                "split": self.split.model_dump(),
                "golden": self.golden_hash,
            },
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:12]

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=1) + "\n")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        profile = cls.model_validate_json(Path(path).read_text())
        if profile.format != FORMAT:
            raise ValueError(f"not a {FORMAT} file: {profile.format}")
        return profile


# -- fingerprints and the split ------------------------------------------------------


def golden_hash(golden: Iterable[GoldenQuery]) -> str:
    rows = sorted(q.model_dump_json(exclude_defaults=True) for q in golden)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def corpus_fingerprint(corpus: Corpus) -> str:
    """What the corpus holds, independent of generated ids."""
    rows = sorted(
        f"{r.document_key}|{r.segment_id}|{r.start}|{r.valid_from}|{r.valid_to}|{r.scope}"
        for r in corpus.records.values()
    )
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def _group(q: GoldenQuery, by: str) -> str:
    if by == "document":
        for t in q.expected:
            if t.document:
                return f"doc:{t.document}"
    return f"query:{q.id}"


def _rank(key: str, seed: int) -> str:
    return hashlib.blake2b(f"{seed}:{key}".encode(), digest_size=8).hexdigest()


def split(
    golden: Sequence[GoldenQuery], dev: float = 0.7, by: str = "document", seed: int = 0
) -> tuple[list[GoldenQuery], list[GoldenQuery]]:
    """(dev, test), deterministic; groups never straddle; stratified by first tag."""
    if not 0 < dev < 1:
        raise ValueError("dev is a fraction between 0 and 1")
    groups: dict[str, list[GoldenQuery]] = {}
    for q in golden:
        groups.setdefault(_group(q, by), []).append(q)
    strata: dict[str, list[str]] = {}
    for key, qs in groups.items():
        strata.setdefault(qs[0].tags[0] if qs[0].tags else "", []).append(key)
    dev_keys: set[str] = set()
    for keys in strata.values():
        keys.sort(key=lambda k: _rank(k, seed))
        n = round(len(keys) * dev)
        if len(keys) >= 2:
            n = min(max(n, 1), len(keys) - 1)
        dev_keys.update(keys[:n])
    dev_q = [q for q in golden if _group(q, by) in dev_keys]
    test_q = [q for q in golden if _group(q, by) not in dev_keys]
    return dev_q, test_q


# -- the tuned optimizer ------------------------------------------------------------


class Tuned:
    """The cost optimizer with a profile's settings on top."""

    name = "tuned"

    def __init__(self, profile: Profile | str | Path, base: Any = None) -> None:
        self.profile = (
            profile if isinstance(profile, Profile) else Profile.load(profile)
        )
        self.base = base or CostOptimizer()
        self._seen: set[int] = set()

    @classmethod
    def load(cls, path: str | Path, base: Any = None) -> "Tuned":
        return cls(Profile.load(path), base)

    def check(self, golden: Iterable[GoldenQuery]) -> None:
        """Refuse a golden set that overlaps the profile's dev split."""
        overlap = {q.id for q in golden} & set(self.profile.split.dev)
        if overlap:
            raise ValueError(
                f"{len(overlap)} queries were in this profile's dev split "
                f"(e.g. {sorted(overlap)[0]!r}); evaluate on its test split"
            )

    def observe(self, plan: Plan, trace: Any) -> None:
        observe = getattr(self.base, "observe", None)
        if observe is not None:
            observe(plan, trace)

    def plan(self, query: str, k: int, ctx: PlanContext) -> Plan:
        d = Draft.of(self.name, query, k, ctx)
        self.base.apply(d)
        self.apply_profile(d)
        if d.in_force is None:
            d.in_force = ctx.in_force()
        return d.finish()

    def apply_profile(self, d: Draft) -> None:
        s = self.profile.settings
        corpus = d.ctx.corpus
        if corpus is not None and id(corpus) not in self._seen:
            self._seen.add(id(corpus))
            if corpus_fingerprint(corpus) != self.profile.corpus_fingerprint:
                warnings.warn(
                    "this corpus differs from the one the profile was tuned on",
                    stacklevel=2,
                )
        for name, w in s.weights.items():
            e = d.entry(name)
            if e is not None and e.weight != w:
                d.decide("weights", f"{name} {e.weight:g} -> {w:g}", "tuned", "tuned")
                e.weight = w
        if d.rrf_k != s.rrf_k:
            d.decide("rrf_k", f"{d.rrf_k} -> {s.rrf_k}", "tuned", "tuned")
            d.rrf_k = s.rrf_k
        if d.oversample != s.oversample:
            d.decide(
                "oversample", f"{d.oversample} -> {s.oversample}", "tuned", "tuned"
            )
            d.oversample = s.oversample
        d.dedupe = Dedupe(s.dedupe) if s.dedupe is not None else d.dedupe
        d.profile = self.profile.hash


# -- tuning ---------------------------------------------------------------------------


def _metrics(report: Any) -> dict[str, float]:
    m = report.overall
    return {
        "ndcg": m.ndcg or 0.0,
        "mrr": m.mrr or 0.0,
        "recall": m.recall or 0.0,
        "temporal_violation_rate": m.temporal_violation_rate,
        "duplicate_rate": m.duplicate_rate,
    }


async def _score(
    queries: Sequence[GoldenQuery],
    settings: ProfileSettings,
    ledger: Any,
    pipeline: Any,
    k: int,
    phase: str,
) -> dict[str, float]:
    """Evaluate `settings` on `queries` (the only place tuning searches)."""
    from recensio.eval.runner import LedgerRetriever, evaluate

    stub = Profile(
        settings=settings,
        k=k,
        split=Split(by="", dev_fraction=0.5, seed=0, dev=[], test=[]),
        golden_hash="",
        corpus_fingerprint="",
        created_at=SYSTEM_CLOCK.now(),
    )
    opt = Tuned(stub)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        report = await evaluate(
            queries, LedgerRetriever(ledger, pipeline, True, opt), k=k, warmup=0
        )
    return _metrics(report)


async def tune(
    golden: Sequence[GoldenQuery],
    ledger: Any,
    *,
    k: int = 5,
    pipeline: Any = None,
    dev: float = 0.7,
    by: str = "document",
    seed: int = 0,
    passes: int = 2,
    progress: Callable[[str], None] | None = None,
) -> Profile:
    """Split, tune on dev only, score dev and test once at the end."""
    from recensio import __version__

    pipeline = pipeline or ledger._default_pipeline()
    dev_q, test_q = split(golden, dev, by, seed)
    if not dev_q:
        raise ValueError("the dev split is empty")
    corpus = await ledger.corpus(cached=True)
    ctx = PlanContext(base=pipeline, corpus=corpus)
    start = Draft.of("tuned", "", k, ctx)
    CostOptimizer().apply(start)
    current = ProfileSettings(
        weights={e.channel.name: e.weight for e in start.entries},
        rrf_k=start.rrf_k,
        oversample=start.oversample,
        dedupe=start.dedupe.near if start.dedupe is not None else None,
    )
    baseline = await _score(dev_q, current, ledger, pipeline, k, "dev")
    best = baseline["ndcg"]

    def ok(m: dict[str, float]) -> bool:
        return (
            m["temporal_violation_rate"] == 0.0
            and m["duplicate_rate"] <= baseline["duplicate_rate"] + 1e-12
        )

    def candidates(s: ProfileSettings):
        for name in sorted(s.weights):
            for w in WEIGHTS:
                if w != s.weights[name]:
                    yield s.model_copy(update={"weights": {**s.weights, name: w}})
        for v in RRF_K:
            if v != s.rrf_k:
                yield s.model_copy(update={"rrf_k": v})
        for v in OVERSAMPLE:
            if v != s.oversample:
                yield s.model_copy(update={"oversample": v})
        for v in DEDUPE:
            if v != s.dedupe:
                yield s.model_copy(update={"dedupe": v})

    for n in range(passes):
        improved = False
        for cand in list(candidates(current)):
            m = await _score(dev_q, cand, ledger, pipeline, k, "dev")
            if ok(m) and m["ndcg"] > best + 1e-9:
                current, best, improved = cand, m["ndcg"], True
        if progress is not None:
            progress(f"pass {n + 1}: dev nDCG {best:.4f}")
        if not improved:
            break
    start_settings = ProfileSettings(
        weights={e.channel.name: e.weight for e in start.entries},
        rrf_k=start.rrf_k,
        oversample=start.oversample,
        dedupe=start.dedupe.near if start.dedupe is not None else None,
    )
    metrics = {
        "dev": {
            "default": baseline,
            "tuned": await _score(dev_q, current, ledger, pipeline, k, "dev"),
        }
    }
    if test_q:
        metrics["test"] = {
            "default": await _score(
                test_q, start_settings, ledger, pipeline, k, "test"
            ),
            "tuned": await _score(test_q, current, ledger, pipeline, k, "test"),
        }
    return Profile(
        settings=current,
        k=k,
        metrics=metrics,
        split=Split(
            by=by,
            dev_fraction=dev,
            seed=seed,
            dev=[q.id for q in dev_q],
            test=[q.id for q in test_q],
        ),
        golden_hash=golden_hash(golden),
        corpus_fingerprint=corpus_fingerprint(corpus),
        recensio_version=__version__,
        created_at=SYSTEM_CLOCK.now(),
    )


__all__ = [
    "FORMAT",
    "Profile",
    "ProfileSettings",
    "Split",
    "Tuned",
    "corpus_fingerprint",
    "golden_hash",
    "split",
    "tune",
]
