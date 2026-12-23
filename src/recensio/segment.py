"""Segments: the unit of change, and how text becomes segments.

A segment's id is a hash of its *normalised* text (plus its optional stable
key and, for repeated text, its occurrence), so re-formatting a document
(re-wrapped lines, trailing spaces, Unicode composition) changes no ids and
creates no versions.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Protocol, Sequence


@dataclass(frozen=True)
class Normaliser:
    """Applied before hashing. The stored text is the first form seen."""

    nfc: bool = True
    collapse_whitespace: bool = True
    strip: bool = True
    casefold: bool = False

    def __call__(self, text: str) -> str:
        if self.nfc:
            text = unicodedata.normalize("NFC", text)
        if self.collapse_whitespace:
            text = " ".join(text.split())
        elif self.strip:
            text = text.strip()
        if self.casefold:
            text = text.casefold()
        return text


@dataclass(frozen=True)
class Piece:
    """A segment as the segmenter produced it, before hashing."""

    text: str
    key: str | None = None


@dataclass(frozen=True)
class Segment:
    """A hashed segment: identity plus its text."""

    id: str
    text: str
    key: str | None = None


def segment_id(normalised: str, key: str | None = None, occurrence: int = 1) -> str:
    raw = f"{key or ''}\x1f{normalised}\x1f{occurrence}"
    return hashlib.blake2b(raw.encode(), digest_size=16).hexdigest()


class Segmenter(Protocol):
    name: str

    def split(self, source: Any) -> list[Piece]: ...


_BLOCK = re.compile(
    r"^\s*(#{1,6}\s|[-*+>|]\s?|\d+[.)]\s|```|~~~|[A-Za-z_][\w.\[\]-]*:\s)"
)


@dataclass(frozen=True)
class Lines:
    """One segment per line.

    With `unwrap`, soft-wrapped prose is joined into one logical line: a
    non-empty line continues the previous one unless it starts a block
    (heading, list item, quote, table row, fence or a `key: value` line).
    Re-wrapping a paragraph then changes nothing.
    """

    unwrap: bool = False
    name: str = "lines"

    def split(self, source: str) -> list[Piece]:
        out: list[str] = []
        joinable = False
        fenced = False
        for raw in source.splitlines():
            line = raw.rstrip()
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                out.append(line)
                joinable = False
                continue
            if not line.strip():
                joinable = False
                continue
            if self.unwrap and joinable and not fenced and not _BLOCK.match(line):
                out[-1] = f"{out[-1]} {line.strip()}"
                continue
            out.append(line)
            # Prose, list items and key lines may wrap; headings and rows do not.
            joinable = (
                self.unwrap and not fenced and not line.lstrip().startswith(("#", "|"))
            )
        return [Piece(text) for text in out]


@dataclass(frozen=True)
class Paragraphs:
    """One segment per blank-line separated block, its lines joined."""

    name: str = "paragraphs"

    def split(self, source: str) -> list[Piece]:
        blocks = re.split(r"\n\s*\n", source)
        return [Piece(" ".join(b.split())) for b in blocks if b.strip()]


@dataclass(frozen=True)
class ExternalChunks:
    """The host's own chunks define the units: `(text, key)` pairs or dicts.

    Use it on top of an existing RAG: your chunker decides, the ledger versions.
    A stable `key` lets an edited chunk be recognised as an edit of the same
    unit rather than an unrelated removal and addition.
    """

    name: str = "external"

    def split(self, source: Iterable[Any]) -> list[Piece]:
        pieces: list[Piece] = []
        for chunk in source:
            if isinstance(chunk, Piece):
                pieces.append(chunk)
            elif isinstance(chunk, str):
                pieces.append(Piece(chunk))
            elif isinstance(chunk, dict):
                pieces.append(Piece(chunk["text"], chunk.get("key")))
            else:
                text, key = chunk
                pieces.append(Piece(text, key))
        return pieces


def hash_pieces(pieces: Sequence[Piece], normaliser: Normaliser) -> list[Segment]:
    """Hash pieces into segments. Empty pieces are dropped; repeats get an occurrence."""
    seen: dict[tuple[str | None, str], int] = {}
    segments: list[Segment] = []
    for piece in pieces:
        normalised = normaliser(piece.text)
        if not normalised:
            continue
        occurrence = seen.get((piece.key, normalised), 0) + 1
        seen[(piece.key, normalised)] = occurrence
        segments.append(
            Segment(
                segment_id(normalised, piece.key, occurrence), piece.text, piece.key
            )
        )
    return segments
