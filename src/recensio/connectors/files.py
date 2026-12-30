"""A folder of text files as a source.

    FilesConnector("handbook/", include=["**/*.md"])

Each file is an item: its path relative to the folder (with `/`) is the
external id, the sha256 of its bytes the revision, and its modification
time the modified date. Every listing is complete, so a file that is gone
was deleted. Hidden files and folders (a name starting with `.`) are left
out unless `include` names them. No extra dependency.
"""

import asyncio
import hashlib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Sequence

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem

__all__ = ["FilesConnector"]


class FilesConnector(SourceConnector):
    system = "filesystem"

    def __init__(
        self,
        root: str | Path,
        include: Sequence[str] = ("**/*",),
        exclude: Sequence[str] = (),
        *,
        name: str = "files",
        encoding: str = "utf-8",
    ) -> None:
        self.root = Path(root)
        self.include = list(include)
        self.exclude = list(exclude)
        self.name = name
        self.encoding = encoding

    async def ping(self) -> None:
        if not self.root.is_dir():
            raise FileNotFoundError(f"not a folder: {self.root}")

    async def _list(self, cursor: str | None) -> Listing:
        await self.ping()
        items = await asyncio.to_thread(self._scan)
        return Listing(items=items, complete=True)

    async def _fetch(self, item: SourceItem) -> SourceContent:
        path = self.root / item.external_id
        data = await asyncio.to_thread(path.read_bytes)
        if _digest(data) != item.revision:
            raise ChangedWhileSyncing(item.external_id)
        return SourceContent(text=data.decode(self.encoding))

    def _scan(self) -> list[SourceItem]:
        found: dict[str, Path] = {}
        for pattern in self.include:
            for path in self.root.glob(pattern):
                if not path.is_file():
                    continue
                rel = PurePosixPath(path.relative_to(self.root).as_posix())
                if self._excluded(rel, pattern):
                    continue
                found[str(rel)] = path
        items = []
        for rel, path in sorted(found.items()):
            data = path.read_bytes()
            mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            items.append(
                SourceItem(
                    external_id=rel,
                    revision=_digest(data),
                    title=PurePosixPath(rel).stem,
                    modified_at=mtime,
                    metadata={"path": rel, "bytes": len(data)},
                )
            )
        return items

    def _excluded(self, rel: PurePosixPath, pattern: str) -> bool:
        if any(rel.match(p) or _full_match(rel, p) for p in self.exclude):
            return True
        hidden = any(part.startswith(".") for part in rel.parts)
        return hidden and not any(part.startswith(".") for part in Path(pattern).parts)


class ChangedWhileSyncing(RuntimeError):
    """A file changed between being listed and being read. The item fails
    this sync and is picked up, at its new revision, by the next."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _full_match(rel: PurePosixPath, pattern: str) -> bool:
    # PurePath.match anchors at the right; "drafts/**" should match below drafts/
    if pattern.endswith("/**"):
        prefix = pattern[: -len("/**")]
        return rel.as_posix() == prefix or rel.as_posix().startswith(prefix + "/")
    return False
