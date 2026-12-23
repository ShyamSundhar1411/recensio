# For agents: impact, evidence and MCP

> What a change touches, proof of what an answer relied on, and tools any agent can call.
>
> [← Home](index.md)

## Impact analysis

Before a draft is published, ask what it would touch. `impact` is read-only:

```python
from recensio.impact import impact, SavedQuery

draft = await ledger.ingest(doc.id, revised_text, effective_from=date(2026, 3, 1), draft=True)
report = await impact(ledger, "refund-policy", draft.id,
                      saved_queries=["refund window", SavedQuery(text="late returns", k=3)])
print(report.summary())
```

The `ImpactReport` holds:

- the segments the version adds, removes and moves against its first parent;
- the entities whose defining segments change (and those only mentioned);
- graph neighbours of those entities, one or two hops away (`hops=`), over
  edges in force on the version's `effective_from`, each with its path;
- pinned versions of the document it would supersede on or after
  `effective_from`, with each pin's reason and ref and the dates affected, so
  the decisions that relied on them can be re-checked;
- for each saved query (text, `k`, optional `offset_days`), the top-k the day
  before and the day of `effective_from`, and what entered or left.

A draft is analysed as if it were published now; nothing is written.

## Evidence bundles

`attest` turns what an answer relied on into a portable, verifiable record:

```python
from recensio.attest import attest, verify_bundle, EvidenceBundle

hits = await ledger.search("notice period", as_of=as_of)
bundle = await attest(hits, ledger, subject="ticket-1042", query="notice period",
                      as_of=as_of, key=signing_key)        # key is optional
save(bundle.to_json())
...
result = await verify_bundle(EvidenceBundle.from_json(raw), ledger, key=signing_key)
assert result.ok, result.problems
```

A bundle carries each segment's exact text and sha256, its document, version
id and number, `valid_from`/`valid_to`, why it was found and its graph path,
plus the `as_of`, `known_at` and scope used and the creation time. A
`Resolution` can be attested too. `to_json()` is canonical (sorted keys, no
whitespace) and `digest` is the sha256 of the content. With a key, an
HMAC-SHA256 `signature` covers the digest; the key is the caller's and is
never stored. `verify_bundle` re-checks the digest and signature and, given a
ledger, that each segment's text still matches the store and that the
document still resolves the same way (it reports a withdrawn version or a
backdated correction).

The bundle is tamper-evident; the stored history is not yet. A hash chain
across versions, so a verified bundle also proves the history it came from
was not rewritten, is a planned core change.

## Use from agents (MCP)

> To connect an AI assistant (Claude Code, Claude Desktop, Cursor, VS Code),
> see [Use Recensio from an AI assistant (MCP)](mcp.md): install, configs,
> every tool with an example, security notes and testing.

`recensio.mcp` (extra `[mcp]`, the official `mcp` Python SDK) exposes a
ledger as MCP tools:

```python
from recensio.mcp import build_server

server = build_server(ledger, scope_resolver=lambda requested: "team-a",
                      read_only=True, attest_key=None)
server.run()   # stdio
```

| Tool | Use it to |
|---|---|
| `search(query, as_of?, known_at?, k?, scope?)` | find passages in force on a date, with version, dates, why and paths |
| `resolve_document(document, as_of?, known_at?)` | read a whole document as it stood on a date |
| `document_history(document)` | list versions, dates, statuses and pins |
| `diff_versions(document, from_version, to_version)` | see what changed between two versions (ids or numbers) |
| `what_changed(since_date, until_date?, scope?, by?)` | list changes in force (or published) in a date range |
| `impact(document, version, saved_queries?)` | analyse a draft before publishing it |
| `attest(query, as_of?, ...)` | search and return a signed-if-keyed evidence bundle |
| `ingest`, `publish_ops`, `withdraw` | write tools, only with `read_only=False` |

The descriptions tell agents that `as_of` should be the date the question is
about, not today. `scope_resolver(requested)` (sync or async) decides the scope of every
call, for example to pin a server to one tenant. Without the SDK,
`recensio.mcp.RecensioTools` gives the same handlers as plain async methods.

Run one locally over stdio:

```bash
python -m recensio.mcp --store sqlite:///kb.sqlite            # read-only
python -m recensio.mcp --store sqlite:///kb.sqlite --write    # plus write tools
```

and point an MCP client at it:

```json
{
  "mcpServers": {
    "recensio": {
      "command": "uv",
      "args": ["run", "--extra", "mcp", "--extra", "sqlalchemy",
               "python", "-m", "recensio.mcp", "--store", "sqlite:///kb.sqlite"]
    }
  }
}
```

`examples/mcp_server.py` calls the tools through the SDK's in-process client:
`uv run --extra mcp python examples/mcp_server.py`.
