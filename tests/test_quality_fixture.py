"""The retrieval-quality fixture in examples/quality as a regression gate."""

import importlib.util
from pathlib import Path

from recensio.eval import evaluate, load_golden

HERE = Path(__file__).parent.parent / "examples" / "quality"
spec = importlib.util.spec_from_file_location("quality_fixture", HERE / "fixture.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


async def test_fixture_has_no_duplicates_violations_or_uncitable_hits():
    report = await evaluate(load_golden(fixture.GOLDEN), await fixture.build(), k=5)
    m = report.overall
    assert m.temporal_violation_rate == 0.0
    assert m.duplicate_rate == 0.0
    assert m.recall == 1.0
    g = await fixture.grounding()
    assert g["citable_rate"] == 1.0
    assert g["context_chars_max"] <= 5 * 1000  # five windows at most
