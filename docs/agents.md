# For agents: impact, evidence, MCP and agent tools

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

Every version is hashed over its parents' hashes, its text and what was
recorded about it, and publishing and withdrawing are chained per document.
A bundle made with a ledger records each version's hash and the document's
latest event, so `verify_bundle` also reports a history that was rewritten
after the bundle was made. See [History and integrity](history.md).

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
| `search(query, as_of?, known_at?, k?, scope?, start_date?, end_date?)` | find passages in force on a date, with version, dates, why and paths; or, with both range dates, everything in force within the range, grouped by lineage |
| `resolve_document(document, as_of?, known_at?)` | read a whole document as it stood on a date, with its slots |
| `get_slots(document, names?, as_of?, known_at?)` | read exact values (slots) in force on a date |
| `document_links(document?, as_of?)` | a document's links and backlinks, or every stale link |
| `document_history(document)` | list versions, dates, statuses and pins |
| `diff_versions(document, from_version, to_version)` | see what changed between two versions (ids or numbers) |
| `what_changed(since_date, until_date?, scope?, by?)` | list changes in force (or published) in a date range |
| `bisect_answer(contains, document? or query?, over?, since?, until?)` | find when an answer started or stopped containing a text, and which version did it |
| `lint_timeline(document?, scope?, rules?)` | check timelines for same-date versions where neither corrects the other, versions that never applied, pins on withdrawn versions and stale drafts |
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

## Use from any agent loop (no MCP)

`recensio.agent_tools` gives the same tools without MCP or an agent
framework: tool specs in the OpenAI function format (also OpenRouter, vLLM,
Ollama, LiteLLM) and the Anthropic tool format, and one async dispatcher
that runs a tool call on a ledger. The handlers and the descriptions are
the MCP server's, so an agent sees the same tools either way. It needs only
the core install (no extra).

| Name | What it is |
|---|---|
| `openai_tools(names=None, *, read_only=True)` | `[{"type": "function", "function": {"name", "description", "parameters"}}]` |
| `anthropic_tools(names=None, *, read_only=True)` | `[{"name", "description", "input_schema"}]` |
| `await call(ledger, name, arguments, *, read_only=True, raise_errors=False, **options)` | runs one tool call and returns a JSON-ready dict |
| `AgentTools(ledger, *, names=None, read_only=True, **options)` | the same for many calls: `.openai()`, `.anthropic()`, `await .call(name, arguments)` |
| `SYSTEM_PROMPT` | the MCP server's instructions, for the agent's system prompt |

The tools are the read tools by default (`search`, `list_scopes`,
`list_documents`, `resolve_document`, `get_slots`, `document_links`,
`document_history`, `diff_versions`, `what_changed`, `bisect_answer`,
`lint_timeline`, `impact`, `attest`); pass `names` to offer fewer, and
`read_only=False` to add `ingest`, `publish_ops` and `withdraw`. Every tool
that takes `as_of` or `known_at` tells the model to pass `as_of` as the date
the question is about, not today. `options` go to `RecensioTools`
(`scope_resolver`, `attest_key`, `pipeline`, ...), as for `build_server`.

`arguments` is a dict or the JSON string the model returned. An unknown
tool, an invalid argument or a ledger error (a malformed date, an unknown
document) comes back as `{"error": "ToolInputError: as_of: expected
YYYY-MM-DD, got '10 Aug'"}`, so the loop can hand it back to the model and
let it correct the call; `raise_errors=True` raises instead.

A minimal loop with the OpenAI SDK, at most four tool calls per question:

```python
import json

from openai import AsyncOpenAI

from recensio.agent_tools import SYSTEM_PROMPT, AgentTools

client = AsyncOpenAI()
tools = AgentTools(
    ledger, names=["search", "resolve_document", "document_history", "diff_versions"]
)


async def ask(question: str, max_calls: int = 4) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    calls = 0
    while True:
        reply = await client.chat.completions.create(
            model="your-model",
            messages=messages,
            tools=tools.openai(),
            tool_choice="auto" if calls < max_calls else "none",
        )
        msg = reply.choices[0].message
        if not msg.tool_calls:
            return msg.content
        messages.append(msg.model_dump(exclude_none=True))
        for tc in msg.tool_calls:
            calls += 1
            result = await tools.call(tc.function.name, tc.function.arguments)
            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)}
            )


answer = await ask("What was the refund window on 10 Aug 2025?")
# -> search(query="refund window", as_of="2025-08-10")
#    30 days (Refund policy, v1, in force 1 Jan to 1 Sep 2025).
```

With the Anthropic SDK, pass `tools.anthropic()` as `tools=` and answer each
`tool_use` block with a `tool_result` block whose content is
`json.dumps(await tools.call(block.name, block.input))`.
