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
from typing import Any, Iterable, Protocol, Sequence, runtime_checkable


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


@runtime_checkable
class Segmenter(Protocol):
    name: str

    def split(self, source: Any) -> list[Piece]:
        ...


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


_SENTENCE_END = re.compile(r"[.!?;:](?=\s)")


@dataclass(frozen=True)
class Windows:
    """Bounded, overlapping windows over a long text, as `(start, end)` offsets.

    A segment is the unit of change, so it stays whole in the ledger. For
    retrieval, a text longer than `max_chars` (a document whose text does not
    split, say one line of many thousand characters) is cut into windows of
    at most `max_chars`, each starting about `overlap` characters (a tenth
    of `max_chars` by default) before the previous one ended. A cut falls at the end of a sentence in the second
    half of the window if there is one, else at whitespace, else at the
    limit; a window starts at a word. `text[start:end]` is exactly the
    window's text.
    """

    max_chars: int = 1000
    overlap: int | None = None

    def __post_init__(self) -> None:
        if self.max_chars < 2 or not 0 <= self.step_back < self.max_chars // 2:
            raise ValueError("need max_chars >= 2 and 0 <= overlap < max_chars / 2")

    @property
    def step_back(self) -> int:
        return self.max_chars // 10 if self.overlap is None else self.overlap

    def spans(self, text: str) -> list[tuple[int, int]]:
        n = len(text)
        if n <= self.max_chars:
            return [(0, n)]
        out: list[tuple[int, int]] = []
        start = _skip_space(text, 0, n)
        while start < n:
            if n - start <= self.max_chars:
                out.append((start, _trim(text, start, n)))
                break
            end = self._cut(text, start)
            out.append((start, _trim(text, start, end)))
            nxt = end - self.step_back
            if 0 < nxt < end and not text[nxt - 1].isspace():
                space = next((i for i in range(nxt, end) if text[i].isspace()), nxt)
                nxt = space
            start = _skip_space(text, max(nxt, start + 1), n)
        return out

    def _cut(self, text: str, start: int) -> int:
        hard = start + self.max_chars
        lo = start + self.max_chars // 2
        window = text[lo : hard + 1]
        ends = [m.end() for m in _SENTENCE_END.finditer(window)]
        if ends:
            return lo + ends[-1]
        for i in range(hard, lo, -1):
            if text[i].isspace():
                return i
        return hard


def _skip_space(text: str, i: int, n: int) -> int:
    while i < n and text[i].isspace():
        i += 1
    return i


def _trim(text: str, start: int, end: int) -> int:
    while end > start and text[end - 1].isspace():
        end -= 1
    return end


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
