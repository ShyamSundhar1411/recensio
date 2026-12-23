<p align="center">
  <img src="docs/assets/banner.svg" alt="Recensio: versioned, point-in-time knowledge for agents" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-34d399?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-2dd4bf?style=flat-square&logo=python&logoColor=white">
  <img alt="Status: alpha" src="https://img.shields.io/badge/status-alpha-a3e635?style=flat-square">
  <img alt="Core dependency: pydantic only" src="https://img.shields.io/badge/core%20deps-pydantic%20only-0f766e?style=flat-square">
  <img alt="MCP server included" src="https://img.shields.io/badge/MCP-server%20included-134e4a?style=flat-square">
</p>

<p align="center">
  <a href="#-quickstart">Quickstart</a> ·
  <a href="#-how-it-works">How it works</a> ·
  <a href="#-hybrid-retrieval">Retrieval</a> ·
  <a href="#-for-agents">For agents</a> ·
  <a href="#-how-it-compares">Compare</a> ·
  <a href="#-documentation">Docs</a> ·
  <a href="#%EF%B8%8F-roadmap">Roadmap</a>
</p>

---

**Recensio** gives AI agents the version of a document that was **in force on
the date that matters**, not just the latest text. It stores every revision of
a policy, contract or manual as a small set of changes, knows when each version
applied and when you learned about it, and filters retrieval to the version in
force on each case's own date. It runs **on top of the RAG you already have**.

*The name: Latin* recensio, *a critically revised version of a text.*

## 🧩 The problem

A policy changes on 1 March. On 2 March your agent handles two cases: one dated
28 February, one dated 2 March.

```mermaid
gantt
    title Refund policy: which version applies?
    dateFormat YYYY-MM-DD
    axisFormat %d %b
    section Policy
    v1 · 30-day refunds          :done,   v1, 2026-02-20, 2026-03-01
    v2 · 14-day refunds          :active, v2, 2026-03-01, 2026-03-08
    section Cases
    Case A dated 28 Feb → v1     :milestone, a, 2026-02-28, 0d
    Case B dated 2 Mar → v2      :milestone, b, 2026-03-02, 0d
```

| | Re-ingested RAG index | **Recensio** |
|---|---|---|
| Case A (28 Feb) | ❌ judged by v2, a rule that did not apply yet | ✅ judged by v1 |
| Case B (2 Mar) | ✅ v2 | ✅ v2 |
| Six months later: "what did the agent rely on?" | ❌ overwritten | ✅ the exact version, pinned |
| Re-uploading a lightly edited PDF | ❌ re-embeds everything | ✅ stores only the changed lines |
| A correction published today, effective last month | ❌ one timeline lost | ✅ both timelines kept (bitemporal) |

## ✨ Features

<table>
  <tr>
    <td width="50%" valign="top">
      <h4>🕰️ Point in time, bitemporal</h4>
      <code>resolve(doc, as_of, known_at)</code> answers "what applied on date X?" and
      "what did we believe on date Y about date X?". Different clauses can follow
      different dates of one case, such as a signing date and a renewal date.
    </td>
    <td width="50%" valign="top">
      <h4>🧬 Revisions as differences</h4>
      Each version stores only added, removed and moved segments, in a version DAG
      with branches and three-way merges. Segments are normalised and
      content-addressed, so a re-wrapped copy stores nothing.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>🔌 On top of any RAG</h4>
      Keep your chunker, vector store and retriever. Recensio mirrors records into
      your index with validity metadata, and either pushes date filters down to
      Chroma, SQL, Elasticsearch or Qdrant, or wraps any retriever.
    </td>
    <td valign="top">
      <h4>🔀 Hybrid linear + graph retrieval</h4>
      Exact entities, BM25, dense vectors and a <b>versioned</b> link graph, fused
      with RRF. The graph only follows edges that were valid on the date asked
      about.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>🧾 Provenance, evidence, impact</h4>
      Every hit says <i>why</i> it was found and which version it came from.
      <code>attest()</code> exports a signed evidence bundle, and <code>impact()</code>
      shows what a draft change would touch before you publish it.
    </td>
    <td valign="top">
      <h4>🤖 Built for agents</h4>
      An MCP server exposes search as of a date, resolve, history, diff,
      what-changed, impact and attest as tools, read-only by default. There is also
      a LangChain retriever and an optional FastAPI router.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>🗄️ History that stays affordable</h4>
      Snapshots bound rebuild cost and pins protect what decisions relied on.
      Compaction archives the rest to a hash-chained file that can be restored.
    </td>
    <td valign="top">
      <h4>🧪 Deterministic by default</h4>
      The default normaliser, diff, BM25 and hashing embedder are deterministic, so
      tests and audits reproduce. The core depends only on <code>pydantic</code>.
    </td>
  </tr>
</table>

## 🚀 Quickstart

```bash
pip install recensio                              # core
pip install "recensio[sqlalchemy,chroma,mcp]"     # storage, vectors, MCP server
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

    # two cases, handled on the same day, each judged by its own date
    for case_date in (date(2026, 2, 28), date(2026, 3, 2)):
        hits = await ledger.search("how many days are refunds accepted", k=1, as_of=case_date)
        print(f"{case_date}  v{hits[0].version_number}  {hits[0].text}")


asyncio.run(main())
```

```text
2026-02-28  v1  Refunds are accepted within 30 days. Receipts are required.
2026-03-02  v2  Refunds are accepted within 14 days. Receipts are required.
```

Already have a vector store? See [Integrating with your RAG](docs/integration.md).

## 🧭 How it works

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
    Q[Agent query<br/>+ case date] --> R[Point-in-time<br/>hybrid retrieval]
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

## 🔀 Hybrid retrieval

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
hits = await ledger.search("clause 7.2", as_of=case_date, pipeline=pipe)
```

The presets are `linear()` and `hybrid_graph()`; `hybrid_graph()` is the
default. See [Retrieval](docs/retrieval.md).

## 🤖 For agents

Expose a ledger to any MCP client. The server is read-only unless you pass
`--write`.

```bash
python -m recensio.mcp --store sqlite:///kb.sqlite
```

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
| `search(query, as_of)` | Passages in force on the case's date, with version and why |
| `resolve_document(document, as_of, known_at)` | The whole text as it stood |
| `document_history` · `diff_versions` | How a document changed |
| `what_changed(since, until)` | Everything that changed in a window |
| `impact(document, version)` | What a draft would touch, before publishing |
| `attest(query, as_of)` | A verifiable evidence bundle for an answer |

Using `impact()` and `attest()` from Python is covered in
[For agents](docs/agents.md).

## 📊 How it compares

| Approach | Point-in-time answers | Stores only changes | Audit of what an answer relied on | Works with your existing RAG |
|---|:---:|:---:|:---:|:---:|
| Re-ingest the whole document | ❌ latest only | ❌ | ❌ | ✅ |
| Every revision as a separate document | ➖ hand-written filters | ❌ full copies | ➖ | ✅ |
| Temporal tables / bitemporal databases | ✅ rows | ❌ row versions | ✅ | ❌ no retrieval layer |
| Git for the source files | ➖ not at retrieval time | ✅ | ✅ | ❌ |
| **Recensio** | ✅ **per case date, bitemporal** | ✅ **segment differences** | ✅ **pins + provenance** | ✅ **filter, post-filter or wrap** |

## 🧱 Design principles

- **Content is the source of truth; indexes are derived.**
- **Never silently wrong.** Compaction never changes what `resolve(date)`
  returns. If something can't be answered exactly, the result says so.
- **No lock-in.** Storage, vectors, HTTP, LangChain and MCP are optional extras
  behind small protocols.
- **Explainable.** Every hit carries its version, why it was found and the path
  that led to it.
- **Deterministic by default.** Learned components are opt-in.

## 📚 Documentation

| Guide | What's inside |
|---|---|
| [Concepts](docs/concepts.md) | Documents, segments, versions, the DAG, resolution, the metadata schema |
| [Integrating with your RAG](docs/integration.md) | Filter, post-filter or wrap; change sets and sinks; stores; HTTP; LangChain; customising |
| [Retrieval](docs/retrieval.md) | Channels, fusion, presets, entities and the graph |
| [Storage growth](docs/storage.md) | Snapshots, pins, compaction, archive, tiers, stats |
| [For agents](docs/agents.md) | Impact analysis, evidence bundles, the MCP server |
| [API reference](docs/api-reference.md) | Public classes and functions |
| [Development](docs/development.md) | Tests, tooling, releases |
| [Changelog](CHANGELOG.md) | What changed in each release |

## 🗺️ Roadmap

- [x] Versioned, bitemporal ledger with a version DAG and three-way merge
- [x] Hybrid retrieval (exact · BM25 · dense · versioned graph) with point-in-time filtering
- [x] Sinks and filters for Chroma, SQL, Elasticsearch and Qdrant; LangChain; HTTP
- [x] Storage growth: snapshots, pins, compaction, hash-chained archive
- [x] Impact analysis, evidence bundles, MCP server
- [ ] Retrieval quality harness: golden sets, recall@k / MRR / nDCG, temporal correctness, CI gate
- [ ] Query understanding and a cost-based planner with `EXPLAIN`, filter pushdown, validity-aware indexes, epoch caches, learned fusion weights
- [ ] Epochs, a hash chain across versions, and publish subscriptions
- [ ] Studio: a console to browse versions, scrub through time and debug retrieval
- [ ] Loaders: scheduled source sync with change detection

## 🔒 Security

The core depends only on `pydantic`. The optional `chroma` extra pulls in
`chromadb`, and through it `orjson`. Both currently have open advisories with
no patched release. If you use the Chroma adapter, follow those advisories and
upgrade when fixes ship.

## 📄 License

MIT. See [LICENSE](LICENSE).
