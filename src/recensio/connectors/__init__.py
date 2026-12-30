"""Source connectors: sync documents into the ledger from where they live.

- `SourceConnector` (`recensio.connectors.base`): the base class; a
  connector lists items and fetches one item's content.
- `Syncer` and `SyncPolicy` (`recensio.connectors.sync`): the one place the
  rules live (create, update with a three-way merge, delete, conflict).
- `FilesConnector` (`recensio.connectors.files`): a folder of text files.
- `GitConnector` (`.git`), `WebConnector` (`.web`), `S3Connector` (`.s3`)
  and `NotionConnector` (`.notion`), imported from their modules.
- `build_sync_router` (`.router`, extra `[fastapi]`): a webhook route.
- `python -m recensio.sync --config sync.toml`: the command line.

See docs/sources.md.
"""

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem
from recensio.connectors.files import FilesConnector
from recensio.connectors.sync import (
    EffectiveFrom,
    ItemResult,
    OnConflict,
    OnDelete,
    Outcome,
    Publish,
    Syncer,
    SyncPolicy,
    SyncReport,
)

__all__ = [
    "EffectiveFrom",
    "FilesConnector",
    "ItemResult",
    "Listing",
    "OnConflict",
    "OnDelete",
    "Outcome",
    "Publish",
    "SourceConnector",
    "SourceContent",
    "SourceItem",
    "SyncPolicy",
    "SyncReport",
    "Syncer",
]
