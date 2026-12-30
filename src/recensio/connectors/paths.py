"""Glob patterns over `/`-separated relative paths, the same on every Python.

`*` matches within one folder, `**` across folders (`**/*.md` matches
`a.md` and `x/y/a.md`), `?` one character. Hidden files and folders (a part
starting with `.`) are left out unless the pattern names them.
"""

import re
from functools import lru_cache
from typing import Sequence

__all__ = ["glob_match", "selected"]


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def glob_match(path: str, pattern: str) -> bool:
    return _compile(pattern).match(path) is not None


def _hidden(path: str) -> bool:
    return any(part.startswith(".") for part in path.split("/"))


def selected(path: str, include: Sequence[str], exclude: Sequence[str]) -> bool:
    """Whether `path` matches an `include` pattern and no `exclude` one."""
    if any(glob_match(path, p) for p in exclude):
        return False
    hidden = _hidden(path)
    return any(glob_match(path, p) and (not hidden or _hidden(p)) for p in include)
