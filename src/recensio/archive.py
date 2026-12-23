"""Cold storage: a hash-chained JSONL archive of what compaction removed.

Each line is `{"seq", "prev", "hash", "entry"}` where `hash` is the SHA-256
of `prev` and the canonical JSON of `entry`. Altering, dropping or reordering
any line breaks the chain, which `read_archive` checks. `Ledger.restore`
puts the archived versions back.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Iterator


class ArchiveError(Exception):
    pass


def _digest(prev: str, entry: dict[str, Any]) -> str:
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev + canonical).encode()).hexdigest()


class ArchiveSink:
    """Appends entries to a JSONL file, continuing an existing chain."""

    GENESIS = "0" * 64

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.seq = 0
        self.prev = self.GENESIS
        if self.path.exists():
            for line in read_archive(self.path):
                self.seq, self.prev = line["seq"], line["hash"]

    def write(self, entry: dict[str, Any]) -> dict[str, Any]:
        self.seq += 1
        line = {
            "seq": self.seq,
            "prev": self.prev,
            "hash": _digest(self.prev, entry),
            "entry": entry,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(line, sort_keys=True, default=str) + "\n")
        self.prev = line["hash"]
        return line


def read_archive(path: str | Path) -> Iterator[dict[str, Any]]:
    prev = ArchiveSink.GENESIS
    expected = 1
    with Path(path).open() as f:
        for raw in f:
            if not raw.strip():
                continue
            line = json.loads(raw)
            if line["seq"] != expected or line["prev"] != prev:
                raise ArchiveError(f"archive chain broken at line {expected}")
            if _digest(prev, line["entry"]) != line["hash"]:
                raise ArchiveError(f"archive entry {expected} was altered")
            prev = line["hash"]
            expected += 1
            yield line
