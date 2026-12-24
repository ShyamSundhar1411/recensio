"""Tuned profiles: the split, leakage, fingerprints, the tuned optimizer."""

import importlib.util
import json
from pathlib import Path

import pytest

from recensio.eval import evaluate, load_golden
from recensio.plan import resolve
from recensio.plan import tune as tuning
from recensio.plan.tune import Profile, Tuned, corpus_fingerprint, split, tune

HERE = Path(__file__).parent.parent / "examples" / "quality"
_spec = importlib.util.spec_from_file_location("quality_fixture_t", HERE / "fixture.py")
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)


def golden():
    return load_golden(fixture.GOLDEN)


def test_split_is_deterministic_and_documents_never_straddle():
    g = golden()
    dev, test = split(g, 0.7)
    assert [q.id for q in dev] == [q.id for q in split(g, 0.7)[0]]
    assert {q.id for q in dev} | {q.id for q in test} == {q.id for q in g}
    assert not {q.id for q in dev} & {q.id for q in test}
    doc = {q.id: q.expected[0].document for q in g if q.expected}
    assert not {doc[q.id] for q in dev if q.id in doc} & {
        doc[q.id] for q in test if q.id in doc
    }
    with pytest.raises(ValueError):
        split(g, 1.0)


async def test_tuning_scores_only_the_dev_split_until_the_end(monkeypatch, tmp_path):
    seen: list[tuple[str, frozenset[str]]] = []
    real = tuning._score

    async def spy(queries, settings, ledger, pipeline, k, phase):
        seen.append((phase, frozenset(q.id for q in queries)))
        return await real(queries, settings, ledger, pipeline, k, phase)

    monkeypatch.setattr(tuning, "_score", spy)
    target = await fixture.build()
    profile = await tune(golden(), target.ledger, k=5, pipeline=target.pipeline)
    dev, test = set(profile.split.dev), set(profile.split.test)
    assert test and seen[-2:] == [("test", frozenset(test))] * 2
    assert all(phase == "dev" and ids == dev for phase, ids in seen[:-2])
    assert set(profile.metrics) == {"dev", "test"}
    assert {"ndcg", "mrr"} <= set(profile.metrics["test"]["tuned"])
    assert (
        profile.metrics["dev"]["tuned"]["ndcg"]
        >= profile.metrics["dev"]["default"]["ndcg"]
    )
    assert profile.metrics["dev"]["tuned"]["temporal_violation_rate"] == 0.0

    path = profile.save(tmp_path / "p.json")
    loaded = Profile.load(path)
    assert loaded.hash == profile.hash
    assert loaded.corpus_fingerprint == corpus_fingerprint(await target.ledger.corpus())
    assert isinstance(resolve(str(path)), Tuned)
    raw = json.loads(path.read_text())
    assert {"settings", "split", "golden_hash", "corpus_fingerprint"} <= set(raw)

    tuned = Tuned.load(path)
    with pytest.raises(ValueError, match="dev split"):
        await evaluate(golden(), target, k=5, optimizer=tuned)
    held_out = [q for q in golden() if q.id in test]
    report = await evaluate(held_out, target, k=5, optimizer=tuned)
    assert report.config["optimizer"] == "tuned"
    assert report.config["profile"] == profile.hash
    assert report.overall.ndcg == pytest.approx(
        profile.metrics["test"]["tuned"]["ndcg"]
    )
    plan = await target.ledger.explain("refund window", 5, optimizer=tuned)
    assert plan.profile == profile.hash and plan.optimizer == "tuned"


async def test_a_profile_warns_on_another_corpus(tmp_path):
    target = await fixture.build()
    profile = await tune(
        golden(), target.ledger, k=5, pipeline=target.pipeline, passes=1
    )
    other = profile.model_copy(update={"corpus_fingerprint": "0" * 16})
    with pytest.warns(UserWarning, match="differs"):
        await target.ledger.search("refund window", 3, optimizer=Tuned(other))


def test_a_name_alone_is_not_a_tuned_optimizer():
    with pytest.raises(ValueError, match="needs a profile"):
        resolve("tuned")
