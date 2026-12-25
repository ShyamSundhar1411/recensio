# Recipes

> Short, runnable answers to common jobs: withdraw a version published by mistake, record a backdated correction, and attest what an answer relied on.
>
> [← Home](index.md)

Each recipe starts from a fresh ledger and runs as written, with top-level
`await` (`python -m asyncio` or a notebook). The test suite runs this page
(`tests/test_docs_snippets.py`) and checks each output shown. If you are new
to Recensio, start with the [Quickstart](quickstart.md).

## Withdraw a version published by mistake

Someone ingested the wrong file. Withdrawing a version stops it from
resolving from now on, without deleting it: asked "as known at" a moment
before the withdrawal, the ledger still returns it, so you can see what an
agent was shown at the time.

```python
from datetime import date

from recensio import Ledger, MemoryStore

ledger = Ledger(MemoryStore())
doc, v1 = await ledger.create_document(
    "leave-policy", "Leave policy",
    "Employees receive 25 days of paid leave per year.",
    effective_from=date(2025, 1, 1),
)
wrong = await ledger.ingest(
    doc.id, "Employees receive 52 days of paid leave per year.",
    effective_from=date(2026, 1, 1),
)
before = wrong.published_at

await ledger.withdraw(wrong.id, reason="wrong file uploaded")

question = "how many days of paid leave"
now = await ledger.search(question, k=1, as_of=date(2026, 6, 1))
then = await ledger.search(question, k=1, as_of=date(2026, 6, 1), known_at=before)
print(f"now:    v{now[0].version_number}  {now[0].text}")
print(f"before: v{then[0].version_number}  {then[0].text}")
```

```text
now:    v1  Employees receive 25 days of paid leave per year.
before: v2  Employees receive 52 days of paid leave per year.
```

A version that later versions build on is refused unless you pass
`cascade=True`, which withdraws those too.

## Record a backdated correction

In April you learn that a price rise took effect on 1 February, before the
March revision you already recorded. Put the fix on a branch from the version
it corrects, with the date it really took effect, then merge it into the
current line so later versions carry it too.

```python
ledger = Ledger(MemoryStore())
doc, v1 = await ledger.create_document(
    "pricing", "Pricing",
    "Standard plan: 10 EUR per month.\n\nSupport: email only.",
    effective_from=date(2025, 1, 1),
)
v2 = await ledger.ingest(
    doc.id,
    "Standard plan: 10 EUR per month.\n\nSupport: email and chat.",
    effective_from=date(2026, 3, 1),
)
known_in_march = v2.published_at

# the fix: from v1, in force from 1 February
fix = await ledger.ingest(
    doc.id,
    "Standard plan: 12 EUR per month.\n\nSupport: email only.",
    effective_from=date(2026, 2, 1),
    parent=v1.id,
    branch=True,
    note="price rise from 1 Feb, recorded late",
)
# carry it into the March version and everything after
await ledger.merge(doc.id, [v2.id, fix.id])

for as_of in (date(2026, 1, 15), date(2026, 2, 15), date(2026, 3, 15)):
    res = await ledger.resolve(doc.id, as_of=as_of)
    print(as_of, f"v{res.version.number}", " | ".join(s.text for s in res.segments))

old = await ledger.resolve(doc.id, as_of=date(2026, 2, 15), known_at=known_in_march)
print("as known in March:", " | ".join(s.text for s in old.segments))
```

```text
2026-01-15 v1 Standard plan: 10 EUR per month. | Support: email only.
2026-02-15 v3 Standard plan: 12 EUR per month. | Support: email only.
2026-03-15 v4 Standard plan: 12 EUR per month. | Support: email and chat.
as known in March: Standard plan: 10 EUR per month. | Support: email only.
```

A merge is refused (`MergeConflict`) when both sides changed the same
passage; resolve it by passing explicit `resolution` ops. See
[Concepts](concepts.md) for the DAG and how resolution picks a version.

## Attest what an answer relied on

When an answer may be questioned later, save an evidence bundle: the exact
passages, their versions and validity dates, the `as_of` and `known_at` used,
a sha256 digest and, with a key, an HMAC signature. Verifying it later
re-checks the digest and signature and, given the ledger, whether the
document still resolves the same way.

```python
from recensio.attest import EvidenceBundle, attest, verify_bundle

key = "a-secret-only-you-hold"
hits = await ledger.search("price of the standard plan", k=1, as_of=date(2026, 2, 15))
bundle = await attest(
    hits, ledger, subject="ticket-1042", query="price of the standard plan",
    as_of=date(2026, 2, 15), key=key,
)
saved = bundle.to_json()  # store it with the answer

result = await verify_bundle(EvidenceBundle.from_json(saved), ledger, key=key)
print(result.ok, [s.text for s in bundle.segments])
```

```text
True ['Standard plan: 12 EUR per month.']
```

More on bundles, and on `impact()` for checking a draft before you publish
it, in [For agents](agents.md).
