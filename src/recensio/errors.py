"""The ledger's base errors, in a module with no imports of its own.

`recensio.dag` and `recensio.lifecycle` both raise them, and `recensio.model`
uses the lifecycle enums, so they sit below all three. They are still
importable from `recensio.dag` and `recensio`.
"""


class LedgerError(Exception):
    """Base class of the ledger's errors."""


class InvalidOps(LedgerError):
    pass
