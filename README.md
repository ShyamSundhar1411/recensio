<p align="center">
  <img src="docs/assets/banner.svg" alt="Recensio: versioned, point-in-time knowledge for agents" width="100%">
</p>

<p align="center">
  <a href="https://pypi.org/project/recensio/"><img alt="PyPI" src="https://img.shields.io/pypi/v/recensio?style=flat-square&color=10b981"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-34d399?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-2dd4bf?style=flat-square&logo=python&logoColor=white">
  <img alt="Status: alpha" src="https://img.shields.io/badge/status-alpha-a3e635?style=flat-square">
  <img alt="Core dependency: pydantic only" src="https://img.shields.io/badge/core%20deps-pydantic%20only-0f766e?style=flat-square">
  <img alt="MCP server included" src="https://img.shields.io/badge/MCP-server%20included-134e4a?style=flat-square">
</p>

<p align="center">
  <a href="https://shyamsundhar1411.github.io/recensio/"><b>Documentation</b></a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#hybrid-retrieval">Retrieval</a> ·
  <a href="#for-agents">For agents</a> ·
  <a href="#how-it-compares">Compare</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

---

**Recensio** is a temporal knowledge base for AI agents. Every document keeps
its full history as a chain of small changes, and any question can be asked
**as of any date**: what something said then, what changed since, what you
knew at the time, and which version an answer relied on. It runs **on top of
the RAG you already have**.

**Time is settled before the agent sees anything.** Instead of a mix of old and
new versions, superseded text and corrections it has to untangle, the agent
receives only what was valid at the requested time, from one consistent
snapshot, each passage tagged with its version and why it was found. It gets
less context, all of it grounded, and nothing to reconcile.

[![The same question to a plain RAG index and to Recensio: mixed versions versus one snapshot as of the date](docs/assets/scenes/grounded-context.gif)](https://topple.shyamsundhar.com/embed/#z=hVbbbttGEH3nVwz40gaQBV1i11GRBvJL0BRt0tioH4M1uSIXprgsZyVFf98ze6FE2UgBX6TdmdmZM2fOrjOu0Sv62NtdW-qSCts6_d2tyJmtJsPE2sGipCe9sb0mV2tSlW4d9VqVnPFuu1X9cUUP2GAFn393mp2xLVVWMzlLirpGmZa-rj-SwSHfSbWlbHzVhW7Z2Cl9bjXVWOWz-Hqv-yPhD0sw5ci2hf7VG1j86aODkQ0c3aqOa-tIMdmNtyqVQyx-RvLqye7cNHs2KMxH58z1arMxxQrWm6zc9UpyXtHiHWdZa0tNHQyZ8i-9KUxb-a85GeDzfmMaHWyGWvO_46dosmPdZ1kFVLtYff4lgbCKpe26xqoyQKLLPCPyMQNE-T-6cLYP32JQFKSeFOtk6Wz3TPmD7a6e0SbVF3U0DF-SmS94Tfla_keLJ-tSen3sAuWPxtVDU4Z80PwKaOfDRohQGZcsOvQgX_MVcP-_NO5eSSMAffVbqnw_n9B-gd9lftpLWZxvBntsChDZ0Iu4IK2z1KF9IExLc_q0A08Ws8X1h3xk7NNX_A3py-7V7OZqNs8zHwPbCb6tQZcSHznPYkYpAHqLASlkQsDVUh2RPNZTABR-TtM8y4padQ4BZiDZQ91rPcQWAouxpxzgk9HqzmhIcG0rJOMOKG5Kd5gH4iM7vWXfTrPX4_GZSgxEijkzmAVYtSpqfxBmhreqaWJgntBBqJCGyA-Z6rrG6HKaZShvNr3mFV00jnUr-rFr3fvluFEvPVIiP3JZwCHaHWz_LNXn95J5KQmPU_Vpeq-3Jy9TYk4HnK89zpciBRkCCWuBed1G5YFmMB2kjYKAZ1GjWuTJ7oJJolyp4U5L9nRQjFiJDQGua1_8C4L66vMhvqfq5Dx8_rqz8Cr43p_XMqGXJB6qv-VXFOhCXAWEe7M1jeqNO8ZZhswyBhg__njRVtwMnlBUNJZxNtrK7DtbWOSz6e0WkUZHrIJuN2Wq0kVOx3mJ7JrEqwHj8xMn0oamVNoxCUednxWxk8zQvwr1S79MZDMurd5UtQvY33r4PN6RRafVkYCMyCg281lyPKnAmLDzBf28n79Bz67xYSEfbvFh-SYf-3siysqcVymSq00bOB2G34OBmh-HOiImH0KwtyfXjTJyI-frlg-ANw5rAC3EeeHS2ArM7HENxQueao1mLEea49J0xH6e0Wd-w6cbYPWjG1dIlAzj44HDY2JjenYyMc2RfAqDZI6Hyh-PyUYgoZI_DFmzgcCBCOncSdCvmCs5VYkkeiwMqDJwGw071EeZSSfDiSPx0pnSX1Y6UAlbGr1xQiRIJ8YA2AbmzG-CZolf0p8_tO6CNEio8wLOp06cfznp0GhkIREWCASj2-GE0z0RzObXUQtVY0r6U_UBGmT5SfnDbi4jDCR755ditEQzL6jz03opqA4MktMK46TE_SK_tBXymHaDF0ItD6h0FQ3pffNtCgAsx7KzWII3j4KXAFDbA6cLLUz14fzJgRejA2bM6RU68QMPcsE5ACGKnZ52_gFy_r6j30FGXxGWfE5VetZ6vgkVCqDH6hjlIpHEh-q1jBuOCO1fLE84rkX-9It72j8JVnToLeAIJ-eXrnfR9fPZyKwu0hTM_wM)

*The name: Latin* recensio, *a critically revised version of a text.*

## The problem

Knowledge changes. Policies get revised, docs get rewritten, prices move,
specs evolve, facts get corrected. A typical RAG index keeps only the latest
text: each upload overwrites the last, and the past is gone.

```mermaid
gantt
    title One document over time
    dateFormat YYYY-MM-DD
    axisFormat %b %Y
    section Versions
    v1                          :done,   v1, 2025-01-01, 2025-09-01
    v2 (revision)               :done,   v2, 2025-09-01, 2026-04-01
    v3 (current)                :active, v3, 2026-04-01, 2026-10-01
    v4 (scheduled)              :        v4, 2026-10-01, 2026-12-31
    section Corrections
    fix to v2, learned later    :crit,   c1, 2026-02-01, 2026-04-01
```

These are the questions a latest-text index can't answer, and Recensio can:

| Question | Latest-text RAG | **Recensio** |
|---|---|---|
| What did this say on 1 March last year? | ❌ only today's text | ✅ `as_of` any date |
| What changed since last week, and where? | ❌ | ✅ history, diffs, what-changed |
| What applies from next month? | ❌ | ✅ scheduled versions resolve on their date |
| What did we know at the time we decided? | ❌ corrections overwrite the past | ✅ `known_at`, bitemporal |
| Which exact text did this answer rely on? | ❌ | ✅ version and provenance on every hit, pins, evidence bundles |
| Re-uploading a lightly edited file | ❌ re-embeds everything | ✅ stores only what changed |

### Where it fits

Anything an agent reads that changes over time:

| | |
|---|---|
| **Policies, regulations, compliance** | Judge a record by the rules in force on its own date |
| **Contracts and terms** | Read clauses as they stood when signed, renewed or amended |
| **Product, API and technical docs** | Answer for the version a user is actually on |
| **Prices, catalogues, specs** | What a figure or spec was on any day |
| **Runbooks, SOPs, internal wikis** | What the procedure said during an incident |
| **Research notes and knowledge graphs** | Entities and links that appear, change and expire |

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <h4>Point in time, bitemporal</h4>
      <code>resolve(doc, as_of, known_at)</code> answers "what applied on date X?" and
      "what did we believe on date Y about date X?". Different parts of a record can
      follow different dates, such as a contract's signing and renewal dates.
    </td>
    <td width="50%" valign="top">
      <h4>Revisions as differences</h4>
      Each version stores only added, removed and moved segments, in a version DAG
      with branches and three-way merges. Segments are normalised and
      content-addressed, so a re-wrapped copy stores nothing.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>On top of any RAG</h4>
      Keep your chunker, vector store and retriever. Recensio mirrors records into
      your index with validity metadata, and either pushes date filters down to
      Chroma, Qdrant, LanceDB, pgvector, SQL or Elasticsearch, or wraps any retriever.
    </td>
    <td valign="top">
      <h4>Hybrid linear + graph retrieval</h4>
      Exact entities, BM25, dense vectors and a <b>versioned</b> link graph, fused
      with RRF. The graph only follows edges that were valid on the date asked
      about.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Provenance, evidence, impact</h4>
      Every hit says <i>why</i> it was found and which version it came from.
      <code>attest()</code> exports a signed evidence bundle, and <code>impact()</code>
      shows what a draft change would touch before you publish it.
    </td>
    <td valign="top">
      <h4>Built for agents</h4>
      An MCP server exposes search as of a date, resolve, history, diff,
      what-changed, impact and attest as tools, read-only by default. There are also
      LangChain and LlamaIndex retrievers and an optional FastAPI router.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>History that stays affordable</h4>
      Snapshots bound rebuild cost and pins protect what decisions relied on.
      Compaction archives the rest to a hash-chained file that can be restored.
    </td>
    <td valign="top">
      <h4>Deterministic by default</h4>
      The default normaliser, diff, BM25 and hashing embedder are deterministic, so
      tests and audits reproduce. The core depends only on <code>pydantic</code>.
    </td>
  </tr>
</table>

## Quickstart

Install from [PyPI](https://pypi.org/project/recensio/):

```bash
# core
pip install recensio
# SQL storage, MCP server
pip install "recensio[sqlalchemy,mcp]"
# only if you use the Chroma adapter
pip install chromadb

# or with uv
uv add "recensio[sqlalchemy,mcp]"

# the development version, from GitHub
pip install "recensio @ git+https://github.com/ShyamSundhar1411/recensio"
```

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore


async def main():
    ledger = Ledger(MemoryStore())

    # v1 of a policy, in force from 1 Jan 2025
    doc, _ = await ledger.create_document(
        "refund-policy", "Refund policy",
        "Refunds are accepted within 30 days.\nReceipts are required.",
        effective_from=date(2025, 1, 1),
    )
    # a revision from 1 Mar 2026: only the changed line is stored
    await ledger.ingest(
        doc.id,
        "Refunds are accepted within 14 days.\nReceipts are required.",
        effective_from=date(2026, 3, 1),
    )

    # the same question, asked as of two dates
    for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
        hits = await ledger.search("how many days are refunds accepted", k=1, as_of=as_of)
        print(f"{as_of}  v{hits[0].version_number}  {hits[0].text}")


asyncio.run(main())
```

```text
2026-02-28  v1  Refunds are accepted within 30 days. Receipts are required.
2026-03-02  v2  Refunds are accepted within 14 days. Receipts are required.
```

Already have a vector store? Keep your retriever and wrap it. Any object with
`async search(query, k, where=None)` works:

```python
pit = ledger.wrap(my_retriever)  # filter mode, the default since 0.3.0
hits = await pit.search("how many days do I have to return an item", k=5, as_of=date(2026, 2, 28))
pit.describe()["filter"]         # how the date filter runs: pushed into the store, or after it
```

By default your ranking is kept and only versions in force on the date come
back: the filter is pushed into your store when Recensio knows its filter
language (the bundled Qdrant, LanceDB and pgvector retrievers say so; for your
own retriever pass `translate=to_chroma`, `to_qdrant` or `to_sql` from
`recensio.filters`), otherwise applied after the search; searches with
`known_at` are always filtered after. `with_ledger=True` turns on fusion
with Recensio's own channels, which is opt-in because it can hurt ranking when
many versions share near-identical text. See
[Integrating with your RAG](docs/integration.md),
[Integrations](docs/integrations.md) (Qdrant, LanceDB, pgvector, LangChain,
LlamaIndex) and [Performance](docs/performance.md).

## How it works

```mermaid
flowchart LR
    subgraph Sources
        A[Policies · contracts<br/>manuals · rulebooks]
    end
    subgraph Recensio["Recensio ledger (source of truth)"]
        S[Segmenter<br/>+ normaliser] --> D[Diff against<br/>parent version]
        D --> V[(Version DAG<br/>valid time · transaction time)]
        V --> C[Change sets]
    end
    subgraph Indexes["Your indexes (derived)"]
        VS[(Vector store<br/>Chroma · pgvector · …)]
        G[(Graph store<br/>SQL · Neo4j · …)]
    end
    A --> S
    C -->|records with<br/>validity metadata| VS
    C -->|edges with<br/>validity| G
    Q[Agent query<br/>+ as_of date] --> R[Point-in-time<br/>hybrid retrieval]
    VS --> R
    G --> R
    V --> R
    R --> H[Hits with version,<br/>why and paths]
```

- **The ledger is the source of truth.** Vector and graph indexes are derived
  from it and can be rebuilt with `replay`.
- **A record is one segment over one validity interval.** When a version
  supersedes a segment, the old record's `valid_to` is closed rather than the
  record being deleted, so history stays queryable.
- **Every publish emits change sets** to your sinks. Sinks are idempotent.

Versions form a DAG, so backdated fixes and scope overlays are branches:

```mermaid
gitGraph
    commit id: "v1 · Jan 2025"
    commit id: "v2 · Mar 2026"
    branch backdated-fix
    commit id: "fix effective Feb 2026"
    checkout main
    commit id: "v3 · Sep 2026"
    merge backdated-fix id: "3-way merge"
```

## Hybrid retrieval

```mermaid
flowchart LR
    Q[query + as_of] --> E[Exact<br/>entities, codes, keys]
    Q --> B[BM25<br/>code-aware tokens]
    Q --> D[Dense<br/>any embedder or index]
    E --> G[Graph<br/>decayed walk over edges<br/>valid at as_of]
    B --> G
    E --> F[RRF fusion<br/>weighted]
    B --> F
    D --> F
    G --> F
    F --> P[Point-in-time filter<br/>+ adaptive oversampling]
    P --> H[Hits<br/>version · why · paths]
```

```python
from recensio import Pipeline, Exact, BM25, Dense, Graph, RRF, PointInTime, HashingEmbedder

pipe = Pipeline(
    channels=[Exact(), BM25(), Dense(HashingEmbedder()), Graph(hops=2, decay=0.5)],
    fuse=RRF(k=60, weights={"exact": 2.0, "lexical": 1.0, "dense": 1.0, "graph": 0.7}),
    filter=PointInTime(),
)
hits = await ledger.search("clause 7.2", as_of=date(2025, 6, 1), pipeline=pipe)
```

The presets are `linear()` and `hybrid_graph()`; `hybrid_graph()` is the
default. See [Retrieval](docs/retrieval.md).

## For agents

Expose a ledger to any MCP client. The server is read-only unless you pass
`--write`.

```bash
python -m recensio.mcp --store sqlite:///kb.sqlite
claude mcp add recensio -- python -m recensio.mcp --store sqlite:////abs/path/kb.sqlite
```

Configs for Claude Code, Claude Desktop, Cursor and VS Code, every tool with
an example, `--prefix` for a store inside an application database, and
testing with the MCP Inspector: [the MCP guide](docs/mcp.md).

<details>
<summary><b>MCP client config</b></summary>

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

</details>

| Tool | What an agent uses it for |
|---|---|
| `search(query, as_of)` | Passages in force on a given date, with version and why; or over a date range with `start_date` and `end_date` |
| `resolve_document(document, as_of, known_at)` | The whole text as it stood |
| `document_history` · `diff_versions` | How a document changed |
| `what_changed(since, until)` | Everything that changed in a window |
| `bisect_answer(contains, document or query)` | When an answer changed, and which version or late correction did it |
| `lint_timeline(document?)` | Same-date versions where neither corrects the other, versions that never applied, pins on withdrawn versions, stale drafts |
| `impact(document, version)` | What a draft would touch, before publishing |
| `attest(query, as_of)` | A verifiable evidence bundle for an answer |

Using `impact()` and `attest()` from Python is covered in
[For agents](docs/agents.md).

## How it compares

| Approach | Point-in-time answers | Stores only changes | Audit of what an answer relied on | Works with your existing RAG |
|---|:---:|:---:|:---:|:---:|
| Re-ingest the whole document | ❌ latest only | ❌ | ❌ | ✅ |
| Every revision as a separate document | ➖ hand-written filters | ❌ full copies | ➖ | ✅ |
| Temporal tables / bitemporal databases | ✅ rows | ❌ row versions | ✅ | ❌ no retrieval layer |
| Git for the source files | ➖ not at retrieval time | ✅ | ✅ | ❌ |
| **Recensio** | ✅ **any date, bitemporal** | ✅ **segment differences** | ✅ **pins + provenance** | ✅ **filter, post-filter or wrap** |

## Design principles

- **Content is the source of truth; indexes are derived.**
- **Never silently wrong.** Compaction never changes what `resolve(date)`
  returns. If something can't be answered exactly, the result says so.
- **No lock-in.** Storage, vectors, HTTP, LangChain, LlamaIndex and MCP are optional extras
  behind small protocols.
- **Explainable.** Every hit carries its version, why it was found and the path
  that led to it.
- **Deterministic by default.** Learned components are opt-in.

## Documentation

| Guide | What's inside |
|---|---|
| [Quickstart in 5 minutes](docs/quickstart.md) | Install, two versions, search as of two dates, `known_at`, wrap a Chroma retriever |
| [When do you need Recensio?](docs/when-to-use.md) | When a date filter in your store is enough and when it is not, from the VersionQA benchmark |
| [Recipes](docs/recipes.md) | Withdraw a wrong version, record a backdated correction, attest an answer |
| [History and integrity](docs/history.md) | Verify the hash chain, bisect where an answer changed, changes over a date range, timeline lint |
| [Expiry and links](docs/expiry-and-links.md) | Versions that end on a date of their own, links between documents, stale pins |
| [Fact slots](docs/slots.md) | Exact values on versions, read at any date, diffed, and used to answer questions about a value |
| [Concepts](docs/concepts.md) | Documents, segments, versions, the DAG, resolution, the metadata schema |
| [Integrating with your RAG](docs/integration.md) | Filter, post-filter or wrap; change sets and sinks; stores; HTTP; LangChain; customising |
| [Syncing sources](docs/sources.md) | Folders, Git history, web pages, S3 and Notion kept in step, with policies, a CLI and a webhook |
| [Integrations](docs/integrations.md) | Qdrant, LanceDB, pgvector, LangChain and LlamaIndex: sinks, retrievers, filters |
| [Performance](docs/performance.md) | Measured latency and ingest speed from 1k to 100k records; pushdown against post-filtering |
| [Retrieval](docs/retrieval.md) | Channels, fusion, presets, entities and the graph |
| [Storage growth](docs/storage.md) | Snapshots, pins, compaction, archive, tiers, stats |
| [For agents](docs/agents.md) | Impact analysis, evidence bundles, the MCP server |
| [MCP](docs/mcp.md) | Use Recensio from Claude Code, Claude Desktop, Cursor or VS Code: setup, tools, testing |
| [Evaluating retrieval](docs/evaluation.md) | Golden sets, temporal probes, metrics, the CI regression gate |
| [Query understanding](docs/query.md) | Dates, entities, intent and expansions parsed from a question |
| [Studio](docs/studio.md) | A web console: version graphs, as-of views, the retrieval playground |
| [Tracing](docs/tracing.md) | OpenTelemetry spans with semantic conventions, for any OTLP backend, LangSmith and Langfuse; pluggable telemetry backends |
| [Logging](docs/logging.md) | Structured, silent-by-default library logging, trace correlation, Sentry and custom log sinks |
| [Extending Recensio](docs/extending.md) | The seams: clock and timer, the version lifecycle, defaults, adapters |
| [API reference](https://shyamsundhar1411.github.io/recensio/docs/reference/ledger/) | Generated from the code's docstrings |
| [Optimizers and EXPLAIN](docs/optimizers.md) | Planned searches: rule, cost, tuned, presets, EXPLAIN ANALYZE |
| [Development](docs/development.md) | Tests, tooling, releases |
| [Roadmap](ROADMAP.md) | What is planned next, phase by phase |
| [Changelog](CHANGELOG.md) | What changed in each release |

## Roadmap

- [x] Versioned, bitemporal ledger with a version DAG and three-way merge
- [x] Hybrid retrieval (exact · BM25 · dense · versioned graph) with point-in-time filtering
- [x] Sinks and filters for Chroma, SQL, Elasticsearch and Qdrant; LangChain; HTTP
- [x] Sinks, retrievers and filters for Qdrant, LanceDB and pgvector; a LlamaIndex retriever
- [x] Storage growth: snapshots, pins, compaction, hash-chained archive
- [x] Impact analysis, evidence bundles, MCP server
- [x] Retrieval quality harness: golden sets, recall@k / MRR / nDCG, temporal correctness, CI gate
- [x] Query understanding: dates, entities, intent, expansions
- [x] Studio: a console to browse versions, scrub through time and debug retrieval
- [x] Tracing: OpenTelemetry spans that LangSmith and Langfuse show as retriever runs
- [x] A query planner with `EXPLAIN`: rule, cost and tuned optimizers, presets, filter pushdown, boundary-keyed validity masks, epoch caches, fusion settings tuned on a dev split
- [x] Integrity and history: a version and event hash chain, bisect over valid and knowledge time, range queries, an adapter conformance suite

Next, in phases: facts and links (typed slots, document links, expiry), source
connectors, agent branches and deterministic merge, scale and portability,
and more sources. See [ROADMAP.md](ROADMAP.md) for every item and its status.

## Security

The core depends only on `pydantic`. Recensio does not depend on `chromadb`:
the Chroma adapter works with any collection object you pass it, so you choose
and upgrade the Chroma version yourself. Chroma's open advisories concern its
HTTP server; if you run one, follow those advisories.

## License

MIT. See [LICENSE](LICENSE).
