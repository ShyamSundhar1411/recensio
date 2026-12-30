"""ROADMAP.md keeps the shape website/scripts/roadmap.mjs reads: numbered
phases, each with a goal, a known status and at least one item."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "ROADMAP.md").read_text()
PHASE = re.compile(r"^## Phase (\d+): (.+)\n", re.M)
STATUSES = {"shipped", "in progress", "next", "planned"}
ITEM = re.compile(r"^- \[( |x)\] \*\*(.+?)\*\*: \S", re.M)


def phases() -> dict[int, str]:
    heads = list(PHASE.finditer(TEXT))
    out = {}
    for i, m in enumerate(heads):
        end = (
            heads[i + 1].start() if i + 1 < len(heads) else TEXT.find("\n## ", m.end())
        )
        out[int(m.group(1))] = TEXT[m.end() : end if end != -1 else len(TEXT)]
    return out


def test_phases_are_numbered_in_order():
    found = list(phases())
    assert found, "no phases found in ROADMAP.md"
    assert found == list(range(1, len(found) + 1))


def test_every_phase_has_a_goal_a_status_and_items():
    for n, body in phases().items():
        assert re.search(r"^> \S", body, re.M), f"phase {n}: no '> goal' line"
        status = re.search(r"^Status: (.+)$", body, re.M)
        assert status, f"phase {n}: no 'Status:' line"
        assert status.group(1).strip() in STATUSES, f"phase {n}: unknown status"
        assert ITEM.search(body), f"phase {n}: no '- [ ] **Item**: ...' lines"


def test_a_shipped_phase_has_every_item_checked():
    for n, body in phases().items():
        status = re.search(r"^Status: (.+)$", body, re.M)
        if status and status.group(1).strip() == "shipped":
            assert all(m.group(1) == "x" for m in ITEM.finditer(body)), (
                f"phase {n} is shipped but has unchecked items"
            )
