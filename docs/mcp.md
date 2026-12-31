# Use Recensio from an AI assistant (MCP)

> Connect Claude Code, Claude Desktop, Cursor, VS Code or any MCP client to a knowledge base, and let it answer as of a date.
>
> [← Home](index.md)

Recensio ships a [Model Context Protocol](https://modelcontextprotocol.io)
server. An AI assistant that speaks MCP gets tools to search the knowledge
base **as of a date**, read a document as it stood then, list its versions,
diff two of them, see what changed in a period, check timelines for
problems, and take a signed evidence bundle of the passages it relied on.

The server runs locally over stdio: the assistant starts it as a subprocess,
the server opens your store, and nothing listens on a port. It is
**read-only by default**: the write tools exist only when you start it with
`--write`, and without `--write` a SQLite store is opened with a read-only
connection.

```text
you      What was the refund window on 10 Aug 2025?
tool     search(query="refund window", as_of="2025-08-10")
         → "Refunds are accepted within 30 days of purchase."
           refunds v1, valid 2025-01-01 to 2025-09-01
answer   30 days (Refund policy, v1, in force 1 Jan to 1 Sep 2025;
         v2 shortened it to 14 days from 1 Sep 2025).
```

## Install

Install Recensio from [PyPI](https://pypi.org/project/recensio/) with the
`sqlalchemy` (SQL stores) and `mcp` (the official MCP Python SDK) extras:

```bash
pip install "recensio[sqlalchemy,mcp]"
```

Then check that the server starts:

```bash
python -m recensio.mcp --help
```

With [uv](https://docs.astral.sh/uv/) you can skip the install: `uv run`
builds a cached environment the first time and reuses it after. Every
config below can use this form as its command:

```bash
uv run --no-project \
  --with "recensio[sqlalchemy,mcp]" \
  python -m recensio.mcp --store sqlite:////absolute/path/kb.sqlite
```

## Options

```bash
python -m recensio.mcp --store URL [--prefix P] [--scope S] [--key-env VAR] [--write] [--name N]
                       [--chroma PATH --collection NAME] [--embedder MODULE:FACTORY]
```

| Option | Environment | Default | What it does |
|---|---|---|---|
| `--store URL` | `RECENSIO_STORE` | `memory` | The store: a SQLAlchemy URL (`sqlite:///kb.sqlite`, `postgresql://...`; the async driver is picked for you) or `memory` for an empty in-memory ledger |
| `--prefix P` | `RECENSIO_PREFIX` | `rc_` | Table prefix of the store, for one that lives in an application database (`SqlAlchemyStore(..., prefix="kb_")`) |
| `--scope S` | | none | Pin every call to one scope (tenant, team); the assistant's own `scope` argument is ignored |
| `--key-env VAR` | | none | Sign evidence bundles (HMAC-SHA256) with the key in environment variable `VAR`; the server refuses to start if it is unset |
| `--write` | | off | Also expose `ingest`, `publish_ops` and `withdraw`, and open the store read-write |
| `--name N` | | `recensio` | The server name shown to clients |
| `--chroma PATH` | `RECENSIO_CHROMA` | none | A persistent Chroma directory whose collection `search` uses as its dense channel; see [Dense search over Chroma](#dense-search-over-chroma) |
| `--collection NAME` | `RECENSIO_COLLECTION` | none | The collection in `--chroma`; it must exist |
| `--embedder MODULE:FACTORY` | `RECENSIO_EMBEDDER` | built-in hashing embedder | A callable returning the embedder queries are embedded with: the one the collection was filled with |

**Use absolute paths.** The assistant starts the server from a directory you
do not control, so a relative `sqlite:///kb.sqlite` may open (or create) a
different file. An absolute SQLite path has four slashes:
`sqlite:////Users/me/kb.sqlite`.

**Opening a store.** An existing store is opened as it is. If there are no
Recensio tables at all, an empty store is created under the prefix. If
there are Recensio tables under another prefix, the server exits and names
them, instead of creating an empty store beside yours:

```text
no rc_documents table in that store. Found prefixes: kb_
```

## Add it to your assistant

Each example points at a store whose tables carry the prefix `kb_`. Drop
`--prefix` for the default `rc_`. Replace `python` with the full path of the
interpreter you installed into (for a virtualenv, `.venv/bin/python`), or
use the `uv run` form above as the command.

### Claude Code

```bash
claude mcp add recensio -- python -m recensio.mcp \
  --store sqlite:////absolute/path/app.sqlite --prefix kb_
```

Everything after `--` is the server's command line. With uv:

```bash
claude mcp add recensio -- uv run --no-project \
  --with "recensio[sqlalchemy,mcp]" \
  python -m recensio.mcp --store sqlite:////absolute/path/app.sqlite --prefix kb_
```

`--scope project` writes it to `.mcp.json` in the repository for your team
(`local`, the default, keeps it to you in this project; `user` makes it
available in all your projects). Pass the signing key with `-e`:
`claude mcp add recensio -e RECENSIO_KEY=... -- python -m recensio.mcp ... --key-env RECENSIO_KEY`.
`claude mcp list` shows whether it connected, and `/mcp` inside a session
lists its tools.

### Claude Desktop

Settings → Developer → Edit Config opens `claude_desktop_config.json`
(`~/Library/Application Support/Claude/` on macOS, `%APPDATA%\Claude\` on
Windows). Add the server and restart Claude Desktop:

```json
{
  "mcpServers": {
    "recensio": {
      "command": "/absolute/path/.venv/bin/python",
      "args": [
        "-m", "recensio.mcp",
        "--store", "sqlite:////absolute/path/app.sqlite",
        "--prefix", "kb_"
      ]
    }
  }
}
```

### Cursor

`.cursor/mcp.json` in the project, or `~/.cursor/mcp.json` for every
project:

```json
{
  "mcpServers": {
    "recensio": {
      "command": "/absolute/path/.venv/bin/python",
      "args": ["-m", "recensio.mcp", "--store", "sqlite:////absolute/path/app.sqlite"],
      "env": { "RECENSIO_PREFIX": "kb_" }
    }
  }
}
```

### VS Code

`.vscode/mcp.json` in the workspace (the key is `servers`, and each entry
has a `type`):

```json
{
  "servers": {
    "recensio": {
      "type": "stdio",
      "command": "/absolute/path/.venv/bin/python",
      "args": [
        "-m", "recensio.mcp",
        "--store", "sqlite:////absolute/path/app.sqlite",
        "--prefix", "kb_"
      ]
    }
  }
}
```

Or add it to your user profile from a shell:

```bash
code --add-mcp '{"name":"recensio","type":"stdio","command":"/absolute/path/.venv/bin/python","args":["-m","recensio.mcp","--store","sqlite:////absolute/path/app.sqlite","--prefix","kb_"]}'
```

Newer VS Code releases also read a workspace-root `.mcp.json` with the
`mcpServers` shape used by Cursor and Claude Desktop above.

### Any other client

The server is a plain stdio MCP server: command `python`, arguments
`-m recensio.mcp --store URL [options]`. Logs go to stderr; stdout carries
only the protocol.

No MCP client? Your own agent loop can call the same tools directly with
`recensio.agent_tools` (OpenAI and Anthropic tool specs and a dispatcher):
see [Use from any agent loop](agents.md#use-from-any-agent-loop-no-mcp).

## Tools

The server tells the assistant, in its instructions and in the description
of every `as_of` parameter, that `as_of` is the date of the case or event in
question, not today; the instructions also ask it to cite the version and
validity dates of what it quotes. The schemas below are what `tools/list` returns; `?` marks an optional
parameter.

Dates: `as_of`, `effective_from`, `since_date`, `until_date`, `start_date` and `end_date` are
`YYYY-MM-DD` (valid time, when a text is in force). `known_at` is an ISO
datetime, or a date meaning the end of that day in UTC (transaction time,
what the knowledge base knew then). A malformed date comes back as a tool
error the assistant can correct: `as_of: expected YYYY-MM-DD, got '10 Aug'`.

The examples use a refund policy whose v1 (30 days) was in force from 1 Jan
2025 and whose v2 (14 days) took over on 1 Sep 2025. Responses are trimmed
(`…`); ids are shortened.

### Read tools (always available)

| Tool | Answers | Parameters |
|---|---|---|
| `search` | Which passages were in force on a date, or at some point in a date range? Each hit carries its document, version, validity dates and why it was found (exact, lexical, dense, graph) | `query`, `as_of?`, `known_at?`, `k?` (8), `scope?`, `start_date?` and `end_date?` (both or neither) |
| `list_scopes` | Which scopes do documents belong to, and how many documents does each hold? | none |
| `list_documents` | Which documents are there: key, title, kind, number of versions, date the latest came into force | `scope?`, `kind?`, `key_prefix?`, `effective_since?`, `effective_until?`, `limit?` (50), `offset?` (0) |
| `resolve_document` | What did this document say on a date, in full, and what were its exact values (slots)? | `document` (id or key), `as_of?`, `known_at?`, `scope?` |
| `get_slots` | What was this exact value (a fee, a limit, a window in days) on a date? | `document`, `names?` (all when omitted), `as_of?`, `known_at?`, `scope?` |
| `document_links` | What does this document link to, what links to it, and which pinned links are stale? | `document?` (every stale link when omitted), `as_of?`, `known_at?`, `scope?` |
| `document_history` | Which versions exist, when did each come into force, and which decisions pinned one? | `document`, `scope?` |
| `diff_versions` | What changed between two versions, text and slots? | `document`, `from_version`, `to_version` (number, `v3`, or id), `scope?` |
| `what_changed` | What came into force (or was recorded) in a period? | `since_date`, `until_date?`, `by?` (`effective` or `published`), `include_text?` (true), `scope?` |
| `bisect_answer` | When did this answer change, and which version (or late correction) changed it? | `contains`, `document?` or `query?`, `over?` (`valid` or `known`), `since?`, `until?`, `as_of?`, `known_at?`, `every_flip?`, `k?` (8), `scope?` |
| `lint_timeline` | Is anything wrong with these timelines: same-date versions where neither corrects the other, versions that never applied, pins on withdrawn versions, stale drafts? | `document?` (all when omitted), `scope?`, `rules?` |
| `impact` | What would this draft affect: entities, related rules, pinned decisions, saved queries whose results change? | `document`, `version`, `saved_queries?`, `hops?` (2), `k?` (5), `scope?` |
| `attest` | Search, and return an evidence bundle of the exact passages with hashes and a digest (signed with `--key-env`) | `query`, `as_of?`, `known_at?`, `k?` (5), `scope?`, `subject?` |

### Write tools (only with `--write`)

| Tool | Does | Parameters |
|---|---|---|
| `ingest` | Records a revised full text as a new version, in force from a date; identical text records nothing | `document`, `text`, `effective_from`, `title?` (creates the document), `note?`, `source?`, `draft?`, `scope?` |
| `publish_ops` | Applies segment edits (add, remove, edit by segment id) as a new version, or publishes a draft | `document`, `ops?`, `effective_from?`, `parent_version?`, `draft_version?`, `note?`, `draft?`, `scope?` |
| `withdraw` | Withdraws a version that should never have applied (history is kept; marked destructive) | `version`, `reason`, `document?`, `cascade?`, `scope?` |

Read tools carry the MCP `readOnlyHint`; `withdraw` carries
`destructiveHint`, so clients that ask before destructive calls will ask.

### search

```json
{"query": "refund window", "as_of": "2025-08-10", "k": 1}
```

```json
{
  "query": "refund window",
  "as_of": "2025-08-10",
  "hits": [
    {
      "text": "Refunds are accepted within 30 days of purchase.",
      "document_key": "refunds",
      "version_number": 1,
      "valid_from": "2025-01-01",
      "valid_to": "2025-09-01",
      "why": ["dense"],
      "paths": [],
      "score": 0.016393,
      "document_id": "0151cf…", "segment_id": "00badc…", "version_id": "87af91…"
    }
  ]
}
```

`valid_to: null` means still in force. With `as_of: "2025-10-01"` the same
query returns v2's "within 14 days".

With `start_date` and `end_date` (both inclusive, and no `as_of`) it
searches everything in force at some point in the range, and returns
lineages instead of hits: a passage and what took its place, oldest first.
Giving only one of the two is an error.

```json
{"query": "refund window", "start_date": "2025-08-01", "end_date": "2025-09-30", "k": 1}
```

```json
{
  "query": "refund window",
  "start_date": "2025-08-01",
  "end_date": "2025-09-30",
  "lineages": [
    {
      "document_key": "refunds",
      "score": 0.016393,
      "records": [
        {"text": "Refunds are accepted within 30 days of purchase.", "version_number": 1,
         "valid_from": "2025-01-01", "valid_to": "2025-09-01", "…": "…"},
        {"text": "Refunds are accepted within 14 days of purchase.", "version_number": 2,
         "valid_from": "2025-09-01", "valid_to": null, "…": "…"}
      ]
    }
  ]
}
```

### resolve_document

```json
{"document": "refunds", "as_of": "2025-08-10"}
```

```json
{
  "found": true,
  "document": {"key": "refunds", "title": "Refund policy", "…": "…"},
  "version": {"number": 1, "effective_from": "2025-01-01", "status": "published", "…": "…"},
  "segments": [
    {"segment_id": "00badc…", "text": "Refunds are accepted within 30 days of purchase.",
     "since_version": 1, "since_effective_from": "2025-01-01"},
    {"segment_id": "1248e3…", "text": "Refunds go back to the original payment method.",
     "since_version": 1, "since_effective_from": "2025-01-01"}
  ],
  "text": "Refunds are accepted within 30 days of purchase.\nRefunds go back to the original payment method."
}
```

`found: false` means no version was in force yet on that date.

### get_slots

```json
{"document": "refunds", "as_of": "2025-08-10"}
```

```json
{
  "document": {"key": "refunds", "title": "Refund policy", "…": "…"},
  "as_of": "2025-08-10",
  "slots": [
    {"name": "refund_window_days", "value": 30, "type": "int", "unit": null,
     "source": null, "expires_on": null}
  ],
  "missing": []
}
```

A name that is not in force on that date comes back in `missing`, with a
`hint` naming the slots that are. A search hit that answered from a slot
carries it in `slot` ([Fact slots](slots.md)).

### document_links

```json
{"as_of": "2025-10-01"}
```

```json
{
  "as_of": "2025-10-01",
  "stale": [
    {"document_key": "support-macros", "version_number": 1,
     "link": {"target": "refunds", "relation": "depends_on", "pinned_version": "930efb…"},
     "target_version_number": 2, "…": "…"}
  ]
}
```

The support macros were written against v1 of the refund policy; from 1 Sep
v2 is in force, so the link is stale. With `document`, the response also
lists that document's `links` and `backlinks`
([Expiry and links](expiry-and-links.md)).

### document_history

```json
{"document": "refunds"}
```

```json
{
  "head_version": 2,
  "versions": [
    {"number": 1, "effective_from": "2025-01-01", "status": "published", "note": "created", "added": 2, "removed": 0},
    {"number": 2, "effective_from": "2025-09-01", "status": "published", "note": "shorter window", "added": 1, "removed": 1}
  ],
  "pins": []
}
```

### diff_versions

```json
{"document": "refunds", "from_version": "1", "to_version": "2"}
```

```json
{
  "added":   [{"text": "Refunds are accepted within 14 days of purchase.", "since_version": 2}],
  "removed": [{"text": "Refunds are accepted within 30 days of purchase.", "since_version": 1}],
  "moved": [],
  "unchanged": 1
}
```

### what_changed

```json
{"since_date": "2025-08-01", "until_date": "2025-09-30"}
```

```json
{
  "by": "effective",
  "changes": [
    {
      "event": "in_force",
      "date": "2025-09-01",
      "document": {"key": "refunds", "title": "Refund policy"},
      "version": {"number": 2, "note": "shorter window"},
      "added_text": ["Refunds are accepted within 14 days of purchase."],
      "removed_text": ["Refunds are accepted within 30 days of purchase."]
    }
  ]
}
```

`by: "published"` lists versions recorded or withdrawn in the range
instead, which catches late and backdated corrections.

### bisect_answer

```json
{"document": "refunds", "contains": "30 days"}
```

```json
{
  "over": "valid",
  "contains_at_start": true,
  "change_points": 2,
  "probes": 2,
  "flips": [
    {
      "before": "2025-01-01",
      "after": "2025-09-01",
      "contains_after": false,
      "versions_after": [{"number": 2, "note": "shorter window"}],
      "added": [{"text": "Refunds are accepted within 14 days of purchase."}],
      "removed": [{"text": "Refunds are accepted within 30 days of purchase."}]
    }
  ]
}
```

`over: "known"` walks the moments the ledger learned of changes instead,
for the text in force on `as_of`, which finds the late correction that
changed an old answer. Pass `query` instead of `document` to check search
hits, and `every_flip: true` for an answer that changed more than once.

### lint_timeline

Checks timelines for problems that resolve answers around without a word.
Here a store-credit change in force from 1 Sep 2025 was recorded from v1
instead of v2, so from that date the window is 30 days again:

```json
{"document": "refunds"}
```

```json
{
  "document": {"key": "refunds", "title": "Refund policy", "…": "…"},
  "rules": ["same_effective_date", "never_in_force", "pin_on_withdrawn", "stale_draft"],
  "counts": {"error": 0, "warning": 1, "info": 0},
  "findings": [
    {
      "rule": "same_effective_date",
      "severity": "warning",
      "documents": ["refunds"],
      "versions": [{"id": "33bda7…", "number": 2}, {"id": "1ee942…", "number": 3}],
      "message": "v2 and v3 of 'refunds' are both in force from 2025-09-01 and neither descends from the other. v3 wins (published later), so v2 does not apply on any date from 2025-09-01, as known now.",
      "hint": "If v3 replaces v2, record it as an edit of it (parent=v2); if both should apply, merge them; if one is a mistake, withdraw it."
    }
  ]
}
```

Leave out `document` to check every document the scope sees, and pass
`rules` to run only some. The rules are described in
[History and integrity](history.md#check-the-timeline).

### list_scopes and list_documents

```json
{}
```

```json
{
  "scopes": [
    {"scope": "sdk-openai-python", "documents": 335},
    {"scope": "us-drones", "documents": 61}
  ],
  "unscoped_documents": 0
}
```

`list_documents` browses by name and date rather than content. With
`effective_since` and `effective_until` it keeps documents with a version
that came into force in that range (inclusive), such as the release notes
of a quarter:

```json
{"scope": "sdk", "key_prefix": "release/", "effective_since": "2023-06-01", "effective_until": "2024-06-01"}
```

```json
{
  "scope": "sdk",
  "total": 1,
  "offset": 0,
  "limit": 50,
  "documents": [
    {
      "key": "release/2.0", "title": "SDK release/2.0", "kind": "release-notes",
      "scope": "sdk", "id": "5c1e…", "versions": 1, "latest_effective_from": "2024-02-01"
    }
  ]
}
```

`versions` counts every version the scope sees (drafts and withdrawn ones
included); `latest_effective_from` is the latest date a live version came
into force. `total` is the number of matches before paging.

### Scopes

A document that belongs to a scope is found only when that scope is passed;
unscoped documents are visible from every scope. So that an assistant does
not take "nothing found" for an answer when every document is scoped:

- The server's instructions name the scopes and their document counts at
  startup.
- `search` without a scope, when every document is scoped, searches every
  scope and merges the hits. Each scope is searched on its own in-force
  snapshot; fusion scores do not compare across scopes, so the merged hits
  are ranked by the server's embedder (the `--embedder`, else the hashing
  embedder) by similarity to the query. Each hit carries its `scope`, and
  the result says which scopes were searched:

  ```json
  {"scope": null, "scopes_searched": ["sdk-openai-python", "us-drones"],
   "hits_per_scope": {"us-drones": 4, "sdk-openai-python": 1}, "hits": [...]}
  ```

  Pass `scope` to search one.
- `what_changed` and `list_documents` called without a scope that come back
  empty for that reason carry a `hint`, and `resolve_document`,
  `document_history`, `diff_versions` and `impact` add it to their "no
  document" error:

  ```json
  {"changes": [], "hint": "no unscoped documents; pass scope= one of [sdk-openai-python, us-drones]"}
  ```

  Results with a scope, or in a store with unscoped documents, are
  unchanged.
- With `--scope` (or a `scope_resolver`), only that scope is named, in the
  instructions and by `list_scopes`, and no hint is given: the server
  decides the scope, not the assistant.

### attest

```json
{"query": "refund window", "as_of": "2025-08-10", "k": 1, "subject": "case-17"}
```

```json
{
  "format": "recensio.evidence/1",
  "subject": "case-17",
  "as_of": "2025-08-10",
  "segments": [
    {
      "document_key": "refunds",
      "text": "Refunds are accepted within 30 days of purchase.",
      "content_hash": "865b0a…",
      "version_number": 1,
      "valid_from": "2025-01-01",
      "valid_to": "2025-09-01"
    }
  ],
  "digest": "52ff39…",
  "signature": "89aaa8…",
  "signature_alg": "hmac-sha256"
}
```

## Evidence bundles

When an answer must hold up later (a refund decision, a claim, an audit),
ask the assistant to use `attest` and store the bundle with the decision. It
records the exact text relied on, its version and validity dates, the
`as_of` and `known_at` used, and a digest over all of it. Started with
`--key-env VAR`, the server signs the digest with the key in `VAR`; the key
is read once at start and held in memory only.

Verify a stored bundle against the knowledge base with the same key:

```python
from recensio.attest import EvidenceBundle, verify_bundle

result = await verify_bundle(EvidenceBundle.from_json(raw), ledger, key=key)
assert result.ok, result.problems
```

See [For agents](agents.md#evidence-bundles) for what verification checks.

## Dense search over Chroma

By default the dense channel of `search` embeds the store's passages in
memory with a built-in hashing embedder (no model, no download). If you
already keep the passages in a Chroma collection, embedded by a real model,
point the server at it:

```bash
python -m recensio.mcp --store sqlite:////absolute/path/kb.sqlite \
  --chroma /absolute/path/chroma --collection kb_chunks --embedder my_embed:factory
```

This is the same dense channel as [Studio](studio.md)'s `--chroma`, opened
by the same code. `search` embeds the query with the embedder, asks Chroma
for the nearest passages with the point-in-time filter pushed down as a
`where` clause (in force on `as_of`, in the scope, as known at `known_at`),
and fuses them with the exact, lexical and graph channels. Hits found this
way carry `"dense"` in `why`.

- **The collection is filled by Recensio.** Each passage needs the `rc_*`
  metadata (`rc_valid_from`, `rc_valid_to`, `rc_scope`, ...) that
  `recensio.adapters.chroma.ChromaSink` writes. Backfill a collection from
  an existing store with `await ledger.replay(ChromaSink(collection,
  embedder))`, created with `metadata={"hnsw:space": "cosine"}` (scores are
  `1 - distance`).
- **`--embedder` is `module:factory`.** The factory is called with no
  arguments and returns an object with a `name` and an `async embed(texts)
  -> list[list[float]]` (`recensio.retrieval.embed.Embedder`). The module
  must be importable: install it, or put its directory on `PYTHONPATH` (for
  Claude Code, `claude mcp add -e PYTHONPATH=/absolute/dir ...`). Without
  `--embedder` queries use the hashing embedder, which only matches a
  collection filled by it.
- **Checks before serving.** The directory and the collection must exist
  (nothing is created; a missing collection stops the server and lists the
  ones found). If the collection's metadata records an `embedder` name that
  differs from the query embedder's `name`, a warning is printed on stderr,
  since vectors from different models do not compare. On start the server
  prints the collection, its record count and the embedder on stderr.
- **With `--write`**, versions written through the server are also added to
  the collection (and closed ones get their `rc_valid_to`), with the
  `--embedder`. Without `--embedder` they are not, and a warning says so.
- Needs `chromadb` installed beside Recensio (`pip install chromadb`, or
  `uv run --with chromadb ...`).

## Security

- **Read-only unless you say otherwise.** Without `--write` the write tools
  are not registered at all (a call to `ingest` fails as an unknown tool),
  and a SQLite file is opened with a read-only connection, so the server
  cannot change it even through a bug.
- **`--write` lets the assistant change the knowledge base.** Every change
  is a new version (nothing is deleted, and `withdraw` keeps history), but
  an assistant could still record a wrong text in force from a wrong date.
  Prefer `draft=true` and review with `impact` before publishing, and keep
  `--write` for stores you can restore.
- **Scope pinning is enforced by the server.** With `--scope`, every call
  uses that scope whatever the assistant asks for. For one server per
  tenant, start one per tenant.
- **Keys stay out of arguments.** `--key-env` takes a variable *name*; put
  the key in the client's `env` (or `-e` for Claude Code), not on the
  command line where `ps` shows it.
- **What the assistant reads, its model provider sees.** Tool results go
  into the conversation. Point the server only at text you are allowed to
  send there.
- **Local only.** The server speaks stdio to the process that started it;
  there is no network listener to protect. To serve a ledger over HTTP, see
  [Integrating](integration.md) and [Studio](studio.md), which have their own
  auth hooks.

## Test it with the MCP Inspector

The [MCP Inspector](https://github.com/modelcontextprotocol/inspector) runs
the server and calls its tools without an assistant. Headless, from a shell
(needs Node.js):

```bash
npx @modelcontextprotocol/inspector --cli python -m recensio.mcp \
  --store sqlite:////absolute/path/app.sqlite --prefix kb_ --method tools/list

npx @modelcontextprotocol/inspector --cli python -m recensio.mcp \
  --store sqlite:////absolute/path/app.sqlite --prefix kb_ \
  --method tools/call --tool-name search \
  --tool-arg query="refund window" --tool-arg as_of=2025-08-10
```

Without `--cli` it opens a web UI where you can browse the tools and fill in
their arguments.

The repository's own tests do the same with the official Python client
(`tests/test_mcp_stdio.py`): they start `python -m recensio.mcp` as a
subprocess and drive it over stdio. To build the server into your own
process instead, `recensio.mcp.build_server(ledger, ...)` returns it; see
[For agents](agents.md#use-from-agents-mcp).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The client shows the server as failed, or no tools | Run the exact command from the config in a terminal. It should wait silently on stdin; any error is printed to stderr. Clients also keep server logs (Claude Code: `claude mcp list`, `/mcp`; Claude Desktop: `mcp*.log` in its logs folder) |
| `No module named recensio` | The `command` is a different Python. Use the full path of the interpreter you installed into, or the `uv run --with ...` form |
| `ModuleNotFoundError: mcp` or `sqlalchemy` | Install the extras: `recensio[sqlalchemy,mcp]` |
| `no rc_documents table in that store. Found prefixes: kb_` | The store's tables carry a prefix: add `--prefix kb_` (or `RECENSIO_PREFIX=kb_`) |
| The assistant finds nothing, and a new empty file appeared | A relative SQLite path resolved against the client's working directory. Use `sqlite:////absolute/path` |
| Answers quote today's text for a past case | The assistant left out `as_of`. Ask with the date ("on 10 Aug 2025"); the server instructions and the `as_of` parameter already ask it to pass the case's date |
| `--key-env VAR: that variable is not set` | Set `VAR` in the client's `env` block (or `claude mcp add -e VAR=...`) |
| `ingest` is an unknown tool | The server runs read-only. Add `--write` if you mean it |
| `no collection 'kb' in /path/chroma. Found: ...` | Use one of the collection names listed, or fill the collection first (see [Dense search over Chroma](#dense-search-over-chroma)) |
| `warning: the collection was filled by 'X', queries use 'Y'` | `--embedder` returns another model than the one that filled the collection. Pass the same embedder, or refill the collection |
| `--chroma needs chromadb` | `pip install chromadb`, or add `--with chromadb` to the `uv run` command |
