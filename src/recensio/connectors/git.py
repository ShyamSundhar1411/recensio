"""A Git repository's history as a source, commit by commit.

    GitConnector("path/to/repo", include=["docs/**/*.md"])

The first sync replays the history of `ref` along its first parents, oldest
commit first: each commit is one listing, its added and modified files
(those `include` selects) are items, and its deleted files are reported as
deleted. A file's revision is its blob id, so a file a commit did not change
is never fetched again. The cursor is the last commit synced; the next sync
lists only the commits after it.

Each version takes the commit's author date as its modified date (so, by
default, `effective_from`), the author's name as its author and the commit's
subject as its note. The commit id, its commit date and the full message are
kept in the version's metadata; the author's email is not. When the ledger
learned of a commit (`published_at`) is the time of the sync, never a date
from the repository.

It runs the `git` command (2.24 or later), with fixed arguments and no
shell. No Python dependency.
"""

import asyncio
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Sequence

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem
from recensio.connectors.paths import selected

__all__ = ["GitConnector", "GitError"]

_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_SEP = "\x1f"  # between the fields of a commit header


class GitError(RuntimeError):
    """`git` failed or is not installed."""


class GitConnector(SourceConnector):
    system = "git"
    concurrency = 4

    def __init__(
        self,
        repo: str | Path,
        include: Sequence[str] = ("**/*",),
        exclude: Sequence[str] = (),
        *,
        ref: str = "HEAD",
        name: str = "git",
        encoding: str = "utf-8",
        git: str = "git",
    ) -> None:
        if not ref or ref.startswith("-"):
            raise ValueError(f"not a ref: {ref!r}")
        self.repo = Path(repo)
        self.include = list(include)
        self.exclude = list(exclude)
        self.ref = ref
        self.name = name
        self.encoding = encoding
        self.git = git
        self._commits: tuple[str, list[str]] | None = None  # (tip, oldest first)

    async def ping(self) -> None:
        await self._git("rev-parse", "--verify", "--end-of-options", self.ref)

    async def _list(self, cursor: str | None) -> Listing:
        commits = await self._history()
        if cursor is not None:
            if not _SHA.match(cursor):
                raise ValueError(f"not a commit id: {cursor!r}")
            if cursor not in commits:
                raise GitError(
                    f"{cursor} is not on the first-parent line of {self.ref}"
                )
            start = commits.index(cursor) + 1
        else:
            start = 0
        if start >= len(commits):
            return Listing(items=[], cursor=cursor, complete=False)
        sha = commits[start]
        parent = commits[start - 1] if start else None
        header, changes = await asyncio.gather(
            self._header(sha), self._changes(parent, sha)
        )
        items, deleted = [], []
        for status, blob, path in changes:
            if not selected(path, self.include, self.exclude):
                continue
            if status == "D":
                deleted.append(self._item(path, "", header))
            else:
                items.append(self._item(path, blob, header))
        return Listing(
            items=items,
            deleted=deleted,
            cursor=sha,
            complete=False,
            more=start + 1 < len(commits),
        )

    async def _fetch(self, item: SourceItem) -> SourceContent:
        data = await self._git_bytes("cat-file", "blob", item.revision)
        meta = item.metadata
        return SourceContent(
            text=data.decode(self.encoding),
            author=meta.get("author"),
            note=meta.get("subject"),
            metadata={k: meta[k] for k in ("commit", "committed_at", "message")},
        )

    # -- git ----------------------------------------------------------------------

    async def _history(self) -> list[str]:
        tip = (
            await self._git("rev-parse", "--verify", "--end-of-options", self.ref)
        ).strip()
        if self._commits is None or self._commits[0] != tip:
            out = await self._git(
                "rev-list", "--first-parent", "--reverse", "--end-of-options", tip
            )
            self._commits = (tip, out.split())
        return self._commits[1]

    async def _header(self, sha: str) -> dict[str, str]:
        fmt = _SEP.join(["%H", "%an", "%aI", "%cI", "%s", "%B"])
        out = await self._git("show", "-s", f"--format={fmt}", sha)
        commit, author, authored, committed, subject, body = out.split(_SEP, 5)
        return {
            "commit": commit,
            "author": author,
            "authored_at": authored,
            "committed_at": committed,
            "subject": subject,
            "message": body.strip(),
        }

    async def _changes(
        self, parent: str | None, sha: str
    ) -> list[tuple[str, str, str]]:
        """(status, blob id after, path) for each file the commit changed."""
        args = ["diff-tree", "-r", "-z", "--no-renames", "--no-commit-id"]
        args += ["--root", sha] if parent is None else [parent, sha]
        out = await self._git(*args)
        fields = out.split("\0")
        changes = []
        for i in range(0, len(fields) - 1, 2):
            # ":<mode> <mode> <blob before> <blob after> <status>", then the path
            meta, path = fields[i].split(), fields[i + 1]
            changes.append((meta[4][0], meta[3], path))
        return changes

    def _item(self, path: str, blob: str, header: dict[str, str]) -> SourceItem:
        return SourceItem(
            external_id=path,
            revision=blob,
            title=PurePosixPath(path).stem,
            modified_at=datetime.fromisoformat(header["authored_at"]),
            metadata={**header, "path": path},
        )

    async def _git(self, *args: str) -> str:
        return (await self._git_bytes(*args)).decode(self.encoding, errors="replace")

    async def _git_bytes(self, *args: str) -> bytes:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.git,
                "-C",
                str(self.repo),
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise GitError(f"git not found: {self.git!r}") from exc
        out, err = await proc.communicate()
        if proc.returncode != 0:
            msg = err.decode(errors="replace").strip()
            raise GitError(f"git {args[0]} failed: {msg}")
        return out
