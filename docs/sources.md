# Syncing sources

> Keep the ledger in step with where documents live: folders, Git repositories, web pages, S3 and Notion, with change detection, kept ledger edits and full history.

[← Home](index.md)

A connector lists what a source holds and fetches an item's text. The sync
engine, `Syncer`, decides what that does to the ledger, in one place for
every source:

- **A new item** creates a document, keyed `<connector name>/<item id>`.
- **An unchanged item** (the same revision as last time) is skipped
  without being fetched, so a second sync with nothing new writes nothing.
- **A changed item** is merged against the version last synced from the
  source, so an edit made in the ledger since is kept. A clash follows the
  conflict policy.
- **A deleted item** retires its document from the day it went: a new,
  empty version from that date, so asked about any earlier date, the
  document still says what it said.
- **One failing item** is reported, and the rest of the sync goes on.

The code below runs with top-level `await` (`python -m asyncio` or a
notebook).

| Source | Module | Revision | Needs |
|---|---|---|---|
| A folder | `recensio.connectors.files` | sha256 of the bytes | nothing |
| A Git repository, commit by commit | `recensio.connectors.git` | blob id | the `git` command |
| Web pages | `recensio.connectors.web` | sha256 of the extracted text | nothing |
| S3 (or any S3-compatible store) | `recensio.connectors.s3` | ETag, or version id | your S3 client (boto3) |
| Notion pages and databases | `recensio.connectors.notion` | `last_edited_time` | a Notion token |

## A folder

```python
from recensio import Ledger, MemoryStore
from recensio.connectors import FilesConnector, Syncer

ledger = Ledger(MemoryStore())
syncer = Syncer(ledger, FilesConnector("handbook/", include=["**/*.md"]))
report = await syncer.sync()
print(report.summary())       # e.g. files: 3 created
```

Run it again whenever you like: files that did not change are not read
again. A file's modification date is the date its text takes effect,
unless the policy says otherwise (below). Hidden files and folders are left
out unless `include` names them.

## A Git repository

```python
from recensio.connectors.git import GitConnector

syncer = Syncer(ledger, GitConnector("path/to/repo", include=["docs/**/*.md"]))
report = await syncer.sync()            # replays the whole history, oldest first
cursor = report.cursor                  # the last commit synced: keep it
report = await syncer.sync(cursor)      # later: only the commits since
```

Each commit is applied in order along the first-parent line, so the
ledger holds every revision of every file, each in force from its commit's
author date. The commit's author and subject become the version's author
and note, so `ledger.bisect(...)` names the commit that changed an answer,
and the commit id is in the version's metadata. The author's email is not
kept. The ledger learned of all of it when you synced (`published_at`),
never on a date taken from the repository.

It runs `git` (2.24 or later) with fixed arguments and no shell; a ref or
cursor that looks like an option is refused.

## Web pages

```python
from recensio.connectors.web import WebConnector

pages = WebConnector(["https://example.com/terms", "https://example.com/pricing"])
report = await Syncer(ledger, pages).sync()
```

The text is extracted from the HTML (scripts, styles and navigation
dropped; only `<main>` or `<article>` when the page has one), and a version
is recorded only when that text changes, not when markup, ads or tracking
ids do. A page that answers 404 or 410 is retired; any other error fails
that page for this sync only. Only `http` and `https` URLs are accepted.
Pass `fetch=` to use your own HTTP client.

## S3

```python
import boto3
from recensio.connectors.s3 import S3Connector

bucket = S3Connector(boto3.client("s3"), "my-bucket", prefix="policies/")
report = await Syncer(ledger, bucket).sync()
```

Recensio does not depend on boto3: it uses the client you pass, sync or
async, with its own credentials. With `versions=True`, a versioned
bucket's whole history is replayed oldest first, delete markers retiring.
An object's `effective-from` user metadata (YYYY-MM-DD) sets the date its
text takes effect.

## Notion

```python
import os
from recensio.connectors.notion import NotionConnector

notion = NotionConnector(
    os.environ["NOTION_TOKEN"],
    databases=["<database id>"],
    effective_property="Effective",     # a date property, optional
)
report = await Syncer(ledger, notion).sync()
```

Each top-level block is a unit with a stable key (its block id), so an
edited paragraph is recorded as an edit of that paragraph. A page's other
properties are kept in the version's metadata; typed slots come with a
later release. Archived pages are retired. The cursor (the latest edit
time seen) makes the next sync ask only for what changed.

## Policies

Every choice the engine makes is in `SyncPolicy`:

```python
from recensio.connectors import EffectiveFrom, OnConflict, OnDelete, Publish, SyncPolicy

policy = SyncPolicy(
    effective_from=EffectiveFrom.FIELD,   # a date the content states, else modified
    on_delete=OnDelete.RETIRE,            # or WITHDRAW, or KEEP
    on_conflict=OnConflict.REPORT,        # or SOURCE_WINS, or LEDGER_WINS
    publish=Publish.AUTO,                 # or DRAFT, to review changes with impact()
    scope="team-a",                       # or a function of the item
    key=lambda item: f"kb/{item.external_id}",
)
syncer = Syncer(ledger, FilesConnector("handbook/"), policy)
```

- `EffectiveFrom.FIELD` (default): the date the content states (an S3
  object's `effective-from`, a Notion date property), else the item's
  modified date. `SOURCE_MODIFIED`: the modified date. `SYNC_DATE`: the
  day of the sync. A date before the document's current version is
  recorded from that version's date, and the report says so.
- `OnDelete.RETIRE` (default) keeps the history; `WITHDRAW` withdraws every
  synced version, as if it never applied; `KEEP` leaves the document.
- `OnConflict.REPORT` (default) leaves the ledger's text and reports the
  clash; `SOURCE_WINS` records the source's text over it; `LEDGER_WINS`
  skips that revision.

The report lists every item with its outcome (`created`, `updated`,
`unchanged`, `deleted`, `conflicted`, `failed`), the version written, and
any error. `report.ok` is False when an item failed or conflicted.

## From the command line

```bash
python -m recensio.sync --config sync.toml --once
python -m recensio.sync --config sync.toml --every 10m
```

```toml
store = "sqlite:///kb.sqlite"
state = "sync-state.json"

[[source]]
type = "git"
name = "handbook"
path = "handbook-repo"
include = ["**/*.md"]

[[source]]
type = "notion"
token_env = "NOTION_TOKEN"          # the variable that holds the token
databases = ["<database id>"]

[source.policy]
scope = "team-a"
on_delete = "retire"
```

Sources are `files`, `git`, `web`, `s3` (with a `client` table passed to
`boto3.client`) and `notion`. Cursors are kept in the state file after each
source, so a stopped run resumes where it was. Credentials are read only
from the environment variables the config names.

## From a webhook

```python
from fastapi import FastAPI
from recensio.connectors.router import build_sync_router

app = FastAPI()
app.include_router(build_sync_router({"handbook": syncer}, auth_dependency=check_secret))
```

`POST /sync/handbook` runs that source's sync from its last cursor. The
request body is never read: a webhook only says that something changed,
and the connector fetches what, so a forged payload cannot put text in the
ledger. Check the caller with `auth_dependency`.

## Writing your own connector

Subclass `SourceConnector` and implement two methods:

```python
from recensio.connectors import Listing, SourceConnector, SourceContent, SourceItem


class Wiki(SourceConnector):
    name = "wiki"
    system = "mywiki"

    def __init__(self, client):
        self.client = client

    async def _list(self, cursor):
        pages = await self.client.pages(changed_since=cursor)
        return Listing(
            items=[SourceItem(p.id, p.etag, title=p.title, modified_at=p.updated) for p in pages],
            cursor=max((p.updated.isoformat() for p in pages), default=cursor),
            complete=cursor is None,       # a full listing: missing means deleted
        )

    async def _fetch(self, item):
        page = await self.client.page(item.external_id)
        return SourceContent(text=page.text, author=page.editor, note=page.summary)
```

The base class adds retries with backoff on the errors `retryable(exc)`
accepts (connection errors and timeouts by default), a limit on concurrent
fetches, and a `recensio.source.list` or `recensio.source.fetch` span per
call, with ids and counts, never text. `Listing.deleted` reports deletions
a source knows of; `Listing.more` returns another listing straight away,
for a source read in pages or a history read one revision at a time.
