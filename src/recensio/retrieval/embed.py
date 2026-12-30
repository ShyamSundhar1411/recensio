"""Embedders: the protocol, a deterministic offline default, and a cache."""

import hashlib
import math
import re
from typing import Protocol, Sequence, runtime_checkable


@runtime_checkable
class Embedder(Protocol):
    name: str

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        ...


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


_WORD = re.compile(r"[a-z0-9]+")


class HashingEmbedder:
    """Feature hashing over words, word stems and word pairs.

    Deterministic, offline, no model: good for tests, demos and as a fallback.
    Stems (the first five letters) let "attesting" meet "attestation", which
    is about as semantic as hashing gets; use a real model in production.
    """

    def __init__(self, dimensions: int = 512, name: str = "hashing") -> None:
        self.dimensions = dimensions
        self.name = name

    def _vector(self, text: str) -> list[float]:
        words = _WORD.findall(text.lower())
        feats = words + [w[:5] for w in words if len(w) > 5]
        feats += [f"{a}_{b}" for a, b in zip(words, words[1:])]
        vec = [0.0] * self.dimensions
        for f in feats:
            d = hashlib.blake2b(f.encode(), digest_size=8).digest()
            vec[int.from_bytes(d[:4], "big") % self.dimensions] += (
                1.0 if d[4] & 1 else -1.0
            )
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class CachedEmbedder:
    """Caches vectors by text, so re-indexing unchanged segments costs nothing."""

    def __init__(self, inner: Embedder, max_items: int = 100_000) -> None:
        self.inner = inner
        self.name = inner.name
        self.max_items = max_items
        self._cache: dict[str, list[float]] = {}

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        keys = [hashlib.blake2b(t.encode(), digest_size=16).hexdigest() for t in texts]
        missing = list(
            {k: t for k, t in zip(keys, texts) if k not in self._cache}.items()
        )
        if missing:
            vectors = await self.inner.embed([t for _, t in missing])
            if len(self._cache) + len(missing) > self.max_items:
                self._cache.clear()
            for (k, _), v in zip(missing, vectors):
                self._cache[k] = v
        return [self._cache[k] for k in keys]
