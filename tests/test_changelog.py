"""Every release in CHANGELOG.md has a headline, Why, API changes and Changes,
and the package version has an entry (the docs site and the publish workflow
rely on this)."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / "CHANGELOG.md").read_text()
RELEASE = re.compile(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})\n", re.M)
PARTS = ("### Why", "### API changes", "### Changes")


def releases() -> dict[str, str]:
    heads = list(RELEASE.finditer(TEXT))
    out = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(TEXT)
        out[m.group(1)] = TEXT[m.end() : end]
    return out


def section(body: str, title: str) -> str:
    m = re.search(rf"^{re.escape(title)}\n(.*?)(?=^### |\Z)", body, re.M | re.S)
    return m.group(1).strip() if m else ""


def test_every_release_has_headline_why_api_and_changes():
    found = releases()
    assert found, "no releases found in CHANGELOG.md"
    for version, body in found.items():
        assert re.search(r"^> \S", body, re.M), f"{version}: no '> headline' line"
        for part in PARTS:
            assert part in body, f"{version}: missing {part}"
            assert section(body, part), f"{version}: {part} is empty"


def test_package_version_has_an_entry():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["project"]["version"] in releases()
