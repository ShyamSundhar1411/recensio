"""The walkthrough pages in docs/ run as written.

Each page's ```python blocks run in order in one namespace, with top-level
`await`, as in `python -m asyncio`. A ```text block right after a python block
is the output it shows, and must match what the block prints (trailing spaces
ignored). A block that imports an optional package that is not installed is
skipped, along with the blocks after it on that page.
"""

import ast
import asyncio
import contextlib
import importlib.util
import io
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"
PAGES = ["quickstart.md", "recipes.md", "history.md", "expiry-and-links.md", "slots.md"]
OPTIONAL = ["chromadb"]
FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.M | re.S)


def blocks(text: str) -> list[tuple[str, str | None]]:
    """(python source, expected output or None) for each python block."""
    fences = [(m.group(1), m.group(2)) for m in FENCE.finditer(text)]
    out = []
    for i, (lang, body) in enumerate(fences):
        if lang != "python":
            continue
        nxt = fences[i + 1] if i + 1 < len(fences) else None
        out.append((body, nxt[1] if nxt and nxt[0] == "text" else None))
    return out


def missing(source: str) -> str | None:
    for name in OPTIONAL:
        imported = re.search(rf"^\s*(import|from) {name}\b", source, re.M)
        if imported and importlib.util.find_spec(name) is None:
            return name
    return None


def tidy(s: str) -> str:
    return "\n".join(line.rstrip() for line in s.strip().splitlines())


async def run_page(name: str) -> list[str]:
    ns: dict = {"__name__": "__docs__"}
    skipped = []
    for n, (source, expected) in enumerate(blocks((DOCS / name).read_text()), 1):
        if lib := missing(source):
            skipped.append(f"block {n} and later need {lib}")
            break
        code = compile(
            source, f"{name}#block{n}", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = eval(code, ns)
            if asyncio.iscoroutine(result):
                await result
        if expected is not None:
            assert tidy(buf.getvalue()) == tidy(expected), f"{name} block {n}"
    return skipped


@pytest.mark.parametrize("name", PAGES)
def test_page_runs(name):
    skipped = asyncio.run(run_page(name))
    if skipped:
        # the blocks before the skipped one ran and matched their output
        pytest.skip("; ".join(skipped))
