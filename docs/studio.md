# Studio

> A console for looking at a knowledge base and improving its retrieval.
>
> [← Home](index.md)

Recensio Studio is a web console over any Recensio ledger. It shows what the
knowledge base said **as of any date** and as it was known at any time, how
each document changed, and why a query returned what it returned. It is
read-only unless you start it with `--write`.

![Studio: a document's version history on the as-of rail, with a backdated fix in force](assets/studio-documents.png)

## The as-of rail

The bar at the top of every page holds one date and one switch, shared by
all views and kept in the URL (`?as_of=…&known_at=…`), so any view on any
date is a link:

- **as_of** (valid time). Drag the rail, or focus it with `[` and use the
  arrow keys; `.` returns to today. The rail runs from the ledger's earliest
  to its latest effective date, and each tick is a version coming into force.
  Moving it re-resolves the current page through the API's `as_of`.
- **known_at** (transaction time). `now` counts every correction recorded
  since; `then` asks as known at the end of the as-of day, so a backdated fix
  recorded later is hidden. A link can also carry an exact instant
  (`known_at=2026-03-02T09:00`).

Overview, Documents, Timeline, Audit and Retrieval follow both; Graph follows
the date (edges carry validity, not recording times); Impact and Quality do
not depend on the date.

## Views

- **Overview.** How many versions are in force, superseded, scheduled, not
  learned yet, withdrawn or draft on the rail's date; counts (documents, versions, segments, edges, pins, drafts,
  withdrawn and future-dated versions), storage and its growth over the last
  weeks, recent publishes and withdrawals, and three lists to act on:
  documents that need attention, documents with no text in force, and
  segments no version references. "Needs attention" is a regular expression
  over version notes, sources and document metadata, `confirm|placeholder` by
  default (`--attention` to change it).
- **Documents.** A filterable list (kind, scope, key, flags) with the version
  in force on the rail's date. A document page draws its version history as
  lanes on a date axis: each version's in-force span, branches and scope
  overlays in their own lanes, scheduled versions hatched, a backdated fix
  marked with the day it was learned, and every version named in force,
  superseded, scheduled or not learned yet on the rail's date. Below it, the
  resolved text with, on every line, the version that introduced it and its
  effective date (lines that arrive when the date moves are highlighted in),
  and a diff of any two versions, side by side or inline, removals struck
  through and additions highlighted.
- **Timeline.** One lane per document with its effective dates, future-dated
  versions highlighted, and a month-by-month list of what changed. Clicking a
  version opens its diff.
- **Graph.** The entity graph on a date: search an entity, expand it by one to
  three hops, filter edge types, highlight a path to another entity, and scrub
  the date to see edges come into and go out of force. The graph is either
  derived from the text with the ledger's extractor or read from a stored edge
  table (`SqlEdgeSink`) when the store has one.
- **Retrieval.** The playground. Run a query with a query date, a known-at
  date, a scope, `k` and a pipeline preset, and see for every hit its rank and
  score in each channel (exact, lexical, dense, graph), the fused score, why it
  was found, its graph path, its version and validity. Candidates the
  point-in-time filter dropped are listed with the reason (not yet valid,
  superseded, overlaid, wrong scope). Near-duplicate hits are flagged. Compare
  two query dates or two presets side by side, open the **Explain** panel for
  the pipeline's configuration, rounds and timings, and save the query as a
  golden query (below).
- **Quality.** Reads evaluation reports from the reports folder
  ([Evaluation](evaluation.md)): metric cards, the diff against a baseline
  with regressions in red, results per tag and per channel, and the failing
  queries, each one link away from the playground.
- **Audit.** What applications kept for audit. When an answer relies on a
  version, the application records a pin (`ledger.pin(version_id, reason,
  ref)`); this page lists every pin newest first with the document, the
  version relied on and its effective date, when it was recorded, and what is
  in force on the rail's date instead (in force, superseded by a later
  version, withdrawn). Each row links to the version, its diff, the diff to
  what is in force now, and the document **as it was** at the moment it was
  relied on. Pins that share a `ref` are grouped, and a ref written as
  `label:value` parts (`run:4821/answer:1`) is shown part by part; Studio
  assumes nothing else about it. Filter by document or by free text over the
  reason and ref. With `known_at`, pins recorded later are hidden. Compaction
  tombstones are listed below: which versions were folded, into which, and
  over which recording range. `GET /api/audit` serves the same data.
- **Impact.** Pick a document and a draft or version, add saved queries, and
  read its impact report: changed segments, entities redefined or mentioned,
  graph neighbours on its effective date, pins it would supersede, and how each
  saved query's top results change.

Keys: `g` then `o d t a g r i q` switches view, `[` focuses the as-of rail,
`.` returns to today, `/` focuses search, `j`/`k` move in lists, `\` toggles
the theme, `?` lists the shortcuts.

## Run it

Not on PyPI yet; install from GitHub.

```bash
pip install "recensio[studio] @ git+https://github.com/ShyamSundhar1411/recensio"
# or: uv add "recensio[studio] @ git+https://github.com/ShyamSundhar1411/recensio"

python -m recensio.studio --demo                         # a built-in demo store
python -m recensio.studio --store sqlite:///kb.sqlite    # your store, read-only
```

Then open <http://127.0.0.1:8765/studio/>.

| Option | Meaning |
|---|---|
| `--store URL` | SQLAlchemy URL of the store (or `RECENSIO_STORE`). SQLite files are opened read-only unless `--write` is given. |
| `--prefix` | Table prefix the store was created with (default `rc_`). If no table matches, Studio lists the prefixes it found. |
| `--demo` | A small in-memory store with policies, pricing, a contract, a runbook and API docs: branches, a merge, a scope overlay, a withdrawn version, a draft, a future-dated version and a pin. Always read-only. |
| `--reports DIR` | Folder of evaluation reports (`*.json`) for Quality and of `golden.jsonl` for the playground. |
| `--chroma PATH --collection NAME` | Use a persistent Chroma collection for the dense channel (or `RECENSIO_CHROMA`, `RECENSIO_COLLECTION`). Pass `--embedder module:factory` (or `RECENSIO_EMBEDDER`) for the embedder it was filled with. Without them, an in-memory index with the default embedder is built on first use. The MCP server takes the same options; see [Dense search over Chroma](mcp.md#dense-search-over-chroma). |
| `--extractor module:attr` | Entity extractor (or a factory returning one) for the derived graph and the playground's graph channel. |
| `--attention REGEX` | The "needs attention" rule. |
| `--host`, `--port`, `--mount` | Address (default `127.0.0.1:8765`) and URL prefix (default `/studio`). |
| `--write` | Allow publishing a draft and withdrawing a version. Every action asks for confirmation. |
| `--read-only`, `--auth module:dependency` | See [Hosting](#hosting). |

### Golden queries from the playground

With `--reports DIR`, **Save as golden** in the playground appends a line to
`DIR/golden.jsonl` in the format of `recensio.eval` (`GoldenQuery`): the
query, query date, known-at date, scope, `k`, the hits you marked as expected
or as must-not (by record, segment, document, version or text) and the tag
`studio`. Run `python -m recensio.eval run` over the file and the report shows
up in Quality. The demo never writes, so saving is off there.

## Mount it in your app

```python
from fastapi import FastAPI
from recensio.studio import mount_studio

app = FastAPI()
mount_studio(app, ledger, prefix="/studio", reports_dir="eval/", read_only=True)
```

The console is served at `/studio/` and its JSON API at `/studio/api/`. The
API also includes the ledger's own router (`build_router`) under
`/studio/api/kb/`, read-only in Studio. Other parameters: `attention`,
`embedder` and `index` (dense channel), `edge_sink` (stored graph), `title`.

### Debug traces

The playground uses an additive hook in the retrieval pipeline:

```python
from recensio.retrieval import SearchTrace

trace = SearchTrace()
hits = await pipeline.search(query, 8, corpus=corpus, as_of="2026-01-01", trace=trace)
for run in trace.last.channels:
    print(run.name, len(run.hits), run.ms)
for dropped in trace.last.dropped:
    print(dropped.hit.id, dropped.reason)
```

Without `trace` (the default) the pipeline runs exactly as before; with it the
results are the same and the trace records each round's channel runs, the
fused list, the kept and dropped candidates with the reason, and the timings.

## Hosting

Studio binds to `127.0.0.1` by default. Its API never returns store URLs,
file paths or secrets, and it sends no CORS headers: the console and the API
share one origin.

**Locally.** `python -m recensio.studio --store ...` on your machine. Add
`--write` to publish drafts and withdraw versions.

**A public demo.** `--demo` is always read-only and holds only the built-in
demo data, so it is safe to expose. A non-loopback `--host` is refused unless
the server is read-only (`--read-only` or `--demo`) or protected (`--auth`),
and `--write` on a non-loopback host needs `--auth`.

```dockerfile
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "recensio[studio] @ git+https://github.com/ShyamSundhar1411/recensio"
EXPOSE 8765
CMD ["python", "-m", "recensio.studio", "--demo", "--host", "0.0.0.0", "--port", "8765"]
```

**Embedded behind sign-in.** Mount Studio in your own app and pass three
hooks:

```python
async def current_user(request: Request) -> User:      # a FastAPI dependency
    ...                                                 # raise 401 if not signed in

mount_studio(
    app, ledger, read_only=False,
    auth_dependency=current_user,                       # runs on every API route
    scope_resolver=lambda user, requested: user.team,   # the scope they may see
    roles=lambda user: "editor" if user.is_admin else "viewer",
)
```

- `auth_dependency` returns the principal and guards every API route,
  including the embedded `kb` router.
- `scope_resolver(principal, requested_scope)` returns the scope to use (or
  raises `HTTPException`); every view and search is filtered to it.
- `roles(principal)` returns `"viewer"` or `"editor"`; only editors may
  publish or withdraw, and only when `read_only=False`.

From the command line, `--auth module:dependency` sets `auth_dependency`.

## Changing the console

The console is a static Next.js app (App Router, TypeScript, Tailwind) in
`studio-ui/`, built with [Bun](https://bun.sh). The Python package ships the
built files, so **using** Studio needs only the install above (no Bun, no
Node).
To **change** it:

```bash
cd studio-ui
bun install
python -m recensio.studio --demo --port 8765    # the API, in another terminal
bun dev                                         # http://localhost:3100/studio/
```

`bun dev` proxies `/studio/api/*` and `/studio/config.json` to
`STUDIO_API` (default `http://127.0.0.1:8765`). When you are done:

```bash
bun run typecheck
bun run build:package    # next build, then copies out/ into src/recensio/studio/static/
```

The export is built once with a placeholder base path that the Python server
replaces with the mount prefix, so the same build works under any `--mount`
or `prefix=`. The console reads the API location from `{prefix}/config.json`
at start-up; all data is fetched in the browser.

## Limits

- The derived graph and the graph channel use the ledger's extractor; pass
  `--extractor` when your app uses its own. A stored edge table is used as
  is.
- Without `--chroma`, the dense channel is an in-memory index over the
  default embedder, so dense scores can differ from your app's.
- Comparing two dates matches hits by record id: a line whose text changed
  shows as new on one side.
- Read-only is enforced at the connection for SQLite files only; other
  databases rely on Studio's own read-only mode, so give it a read-only
  database user.
