"""Fractional order keys: insert between any two segments without renumbering.

A key is a string of base-62 digits read as the fractional part of a number in
[0, 1), compared as plain strings. A key never ends in the zero digit, so
there is always room for another key between any two.
"""

DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_BASE = len(DIGITS)
_INDEX = {c: i for i, c in enumerate(DIGITS)}


def _mid(a: str, b: str | None) -> str:
    if b is not None:
        n = 0
        while n < len(b) and (a[n] if n < len(a) else "0") == b[n]:
            n += 1
        if n:
            return b[:n] + _mid(a[n:], b[n:])
    da = _INDEX[a[0]] if a else 0
    db = _INDEX[b[0]] if b else _BASE
    if db - da > 1:
        return DIGITS[(da + db) // 2]
    if b is not None and len(b) > 1:
        return b[0]
    return DIGITS[da] + _mid(a[1:], None)


def key_between(lo: str | None, hi: str | None) -> str:
    """A key strictly between `lo` (None: the start) and `hi` (None: the end)."""
    lo = lo or ""
    if hi is not None and lo >= hi:
        raise ValueError(f"order keys out of order: {lo!r} >= {hi!r}")
    for key in (lo, hi or ""):
        if key and key[-1] == "0":
            raise ValueError(f"invalid order key {key!r}")
    return _mid(lo, hi)


def spread(lo: str | None, hi: str | None, n: int) -> list[str]:
    """`n` increasing keys strictly between `lo` and `hi`, evenly by bisection.

    Bisection keeps keys short: n keys need about log62(n) extra digits.
    """
    if n <= 0:
        return []
    middle = key_between(lo, hi)
    left = (n - 1) // 2
    return spread(lo, middle, left) + [middle] + spread(middle, hi, n - 1 - left)
