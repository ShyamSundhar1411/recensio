# Recensio

![Recensio: a temporal knowledge base for AI agents](assets/banner.svg)

**Recensio is a temporal knowledge base for AI agents.** Every document keeps
its full history as a chain of small changes, and any question can be asked
**as of any date**:

- what it said then;
- what changed since;
- what applies next;
- what was known at the time;
- which version an answer relied on.

It runs on top of the RAG you already have.

**Time is settled before the agent sees anything.** Instead of a mix of old and
new versions, superseded text and corrections it has to untangle, the agent
receives only what was valid at the requested time, from one consistent
snapshot, each passage tagged with its version and why it was found. It gets
less context, all of it grounded, and nothing to reconcile.

<iframe src="https://topple.shyamsundhar.com/embed/#z=jVfbjts2EH3XVwz0lCDeheW9xsAW2CRF0wJt0iYo0KeAlmibWJl0Scle_33PDKmLvZttXnYtijMcnjlzZtSYptZz-uj29JcutQ3G0d75h5CFdrNR_jCnD65sN9o2gRa6dBtNinbaY6OltQmN8wdySwobVddUrpVd6XBOv9pKP-pAymuqtDc7XdHSuw2ZZkLKVqTh40D_tjo07Mlgqw177bFPBXaoqFKNPs8eTDMnteIAssar5dKUc7xfZlXrFdvO6WIWsmzlXbul4Fpf4tz8S_yRZ0TWVQjClVj97F3Vlo085WRKZ--Wptb0eDelw92024x1HFXiyvn77ufT7bNpb7B1tSkNn_s5_Xq6_RLbU5S1rlbaU95DHhfm1Kx1ugJD0Pi2WdOrnapNRY1h6IHcg3V7K4-v-9tZ54G_CZryP7qfKQLDCWkQw-zqJOjKLJeUf8DftLXk1ce7q-nJxpRu3O7vlPiVV9t1sloZ9n5z6j1RAQjKDwq6xxBZb_mgYtqflIAxiTb5PwChf3qVGDTcd6dLEE8C4h_ENOwuDNqohQpyQLxzMUT1sKL8Fw7-yMTqhkk_WFxwSGKAWMHT_E_59wbc_OY6uDY6BBBzsLq6nUYjrxtvNPJG-cfDwiN7QStfdojFhwGA3o55px8bDtG1uDyyjsdjKt0cHyWVQfk9_0sbF67ps8j7MuH-2U8DS7KB4EfLPY2PVgdyYZlJkwlz8NARI-sZgsWU-KwjgOxL6fJQEF8FAMnFjeocbeLUcBmM3kbw8W4EqGQgqUOedZ7HezJ4OnoeRzfy5HVw9Y5FSpKaDa_4Fl0qUvWttc2zbhHvBfeM4982KOUpLncP5zvAVLG8iGRC_pi4okJf18yLJdIa1eLAmtdu-RrV-SC-ZYukoKKMbdyQAybQKoowJADeOAOBo9ogEmUsKpy1oxPmhV6C3ef0CcJsHqk2VocJOduVZTWBzNBuBk9SB0Heeb1xLNS8XaSGF1VVpSW4s_UB5zhQYVmjZSDEAwoVXlKpzsXE6j3FTEet58hcHd2VtePrQLrXgK1BNOgPtWYQskw1ND2_gpdniQgM4AyiOQJx0mGes3EhxoMBFzX0j1_NTl4lKkefJaqtubum_LrHOX_OyFS15vULrIr16IDLbm1UF2PvM8qLDuEJFRHX_Miyc38px_ZOarcCvksHLs5o2y4QylpXc3pT0FkxIb1coghAM5pNZ9dn04uzaSF-j5wMhXkUFO-7xr5nivU09nFWi5TH_Bl7VF9M1M8o5u7FhAyK1h7yoWRuuWQstTZREmdtDx0drWvWALYrnO2ob8tM0W5rp5iYwn5mwdkesr7FyqJtyDG79pwy6ahqg0GC6H7J53bplOEhzSEp67RWgDYwr4X6tdeqSjHFkmG_4EGQfiJZw7MtNbNEEEqAT_i57DvfpLsQB6o3C83Jj4S_lWQ_keiE4ReETqz8k5MrC_Jvv8_3YvpDhBf_8db5s2YdJ4tYW-KiYnAwaJzcP14wgpWf2gwkjgPJfASQepqXEU-KSyZK4Iul0bBWkLsDmijTAxSKPVCFh0D7tYpKeCy1QRmWH_D2d2m9qJQrFt1O8H1rOaUG-qof0Rcn9KAPe6F6LAfRMZl6JGira1CamwI26i3LJ5RRDt8jRmPhDArMY5xlkWviMCtcjtEys0TA6WJ6VqlDFF0ZkXcFu3btag2FjlwrWw-Ym8iY4olgFFExnmmXR5K5h0q7_ST2O8FgpBbFlfgYTMdkukqK9LTZjvl0gWEPOJnUvQfDk4YsNvL6-kSiTgPfFcAyIhn93ZwEOerU0eJiCqgPnBy1YlHZFc8b9tDF-jvt7MnbJ-QkWLUNa9fE_pmijU5j_UWDWBT38hETukSOaDwrZESAfnqWa5aIGhS23FyBV-QyZFW1XHUgdf8VIpTaewf-i1smDTPGxDfBrCyPEMytJZq9EKZvE9Ay3suiCHmsuaf2TtiSqypyEyWG7fi4ILVw2M5VBk-_tVYL1buvFmDYehu5m27D4i2Bd172Bh8u8qHyDTjFaQS-mhjihEPv3PRFg0qJ7UXq6pzeQVDkM0emF1H9B71NNQA0O-C7TM6KPpNPR9uUz_cR3huOghV96J0CSgIk9v6XJgbZcDGo25Oen79T5YPMdnxUdHg5JnuqLnzByHwpx3NFTtL3XUwS5y4Zf28m6FnCue_TfjIWoNCLs-KKXo1T_jp6fmlMiBsirt-ZECAue2-aBlKImVV7FFcanq5fFqWxCl13KjT73wL_-gztounty-dxq5sMpJSDi1l_8NsfOjjyB2xNX-HyWcAT4XSMImtB9h8" title="How Recensio works, as an interactive scene" width="100%" height="560" style="border:0;border-radius:14px" loading="lazy" allow="fullscreen"></iframe>

## Install

Install from [PyPI](https://pypi.org/project/recensio/):

```bash
# core: depends only on pydantic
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

## Sixty seconds

```python
import asyncio
from datetime import date

from recensio import Ledger, MemoryStore


async def main():
    ledger = Ledger(MemoryStore())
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

## Where to next

| Guide | What's inside |
|---|---|
| [Quickstart in 5 minutes](quickstart.md) | Install, two versions, search as of two dates, `known_at`, wrap a Chroma retriever |
| [When do you need Recensio?](when-to-use.md) | When a date filter in your store is enough and when it is not, from the VersionQA benchmark |
| [Recipes](recipes.md) | Withdraw a wrong version, record a backdated correction, attest an answer |
| [History and integrity](history.md) | Verify the hash chain, bisect where an answer changed, changes over a date range, timeline lint |
| [Expiry and links](expiry-and-links.md) | Versions that end on a date of their own, links between documents, stale pins |
| [Fact slots](slots.md) | Exact values on versions, read at any date, diffed, and used to answer questions about a value |
| [Concepts](concepts.md) | Documents, segments, versions, the DAG, resolution, the metadata schema |
| [Integrating with your RAG](integration.md) | Filter, post-filter or wrap; change sets and sinks; stores; HTTP; LangChain |
| [Syncing sources](sources.md) | Folders, Git history, web pages, S3 and Notion kept in step, with policies, a CLI and a webhook |
| [Integrations](integrations.md) | Qdrant, LanceDB, pgvector, LangChain and LlamaIndex |
| [Retrieval](retrieval.md) | Channels, fusion, presets, entities and the graph |
| [Optimizers and EXPLAIN](optimizers.md) | Planned searches: rule, cost, tuned, presets, EXPLAIN ANALYZE, tuned profiles |
| [Storage growth](storage.md) | Snapshots, pins, compaction, archive, tiers, stats |
| [For agents](agents.md) | Impact analysis, evidence bundles, the MCP server, tool specs for any agent loop |
| [MCP](mcp.md) | Use Recensio from Claude Code, Claude Desktop, Cursor or VS Code: setup, tools, testing |
| [API reference](https://shyamsundhar1411.github.io/recensio/docs/reference/ledger/) | Generated from the code's docstrings |
| [Development](development.md) | Tests, tooling, releases |
| [Roadmap](roadmap.md) | What is planned next, phase by phase |
