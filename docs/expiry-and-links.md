# Expiry and links

> Let a version end on a date of its own, and link documents so a change upstream flags what depends on it.

[← Home](index.md)

Every example here runs as written, with top-level `await` (`python -m
asyncio` or a notebook), and the test suite checks each output shown.

## Expiry

A version can end on a date of its own: a promotion, a waiver, a temporary
rule. `expires_on` is exclusive, so the version is in force on
`[effective_from, expires_on)`, and nothing has to be deleted when it ends.

```python
from datetime import date, datetime, timedelta, timezone

from recensio import Ledger, Link, MemoryStore


class Clock:  # a fixed clock, so the times below are the same on every run
    t = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        Clock.t += timedelta(days=1)
        return Clock.t


ledger = Ledger(MemoryStore(), clock=Clock())
doc, v1 = await ledger.create_document(
    "shipping", "Shipping", "Shipping costs 5 EUR.", effective_from=date(2026, 1, 1)
)
promo = await ledger.ingest(
    doc.id,
    "Shipping is free.",
    effective_from=date(2026, 3, 1),
    expires_on=date(2026, 4, 1),
)


async def text(on, **kw):
    res = await ledger.resolve("shipping", as_of=on, **kw)
    return res.segments[0].text if res else None


for on in (date(2026, 2, 15), date(2026, 3, 15), date(2026, 4, 1)):
    print(on, await text(on))
```

```text
2026-02-15 Shipping costs 5 EUR.
2026-03-15 Shipping is free.
2026-04-01 Shipping costs 5 EUR.
```

What is in force after the expiry is set on each version with `on_expiry`:

- `"previous"` (the default): the version in force before it shows through,
  as above. A correction that shares the expired version's effective date was
  replaced by it, so it does not come back; only versions from an earlier date
  do.
- `"none"`: nothing is in force from the expiry until a later version takes
  effect. `resolve` returns None and search finds nothing from the document.

A new version keeps its parent's expiry while that is still ahead of it, so a
typo fix to a promotion ends with the promotion. Pass `expires_on` to set a
different one.

Changing an expiry is a new version, with the same text and effective date,
known from the moment it was set. What was known before stays readable with
`known_at`:

```python
learned = ledger.now()
ended = await ledger.set_expiry("shipping", date(2026, 3, 15), on_expiry="none")
print(ended.number, ended.note, ended.added, ended.removed)
print(await text(date(2026, 3, 20)))
print(await text(date(2026, 3, 20), known_at=learned))
```

```text
3 expires on 2026-03-15 0 0
None
Shipping is free.
```

`set_expiry(document, None)` removes an expiry. Search, records (their
`valid_to` is the earlier of the next change and the expiry), range queries,
bisect and `impact()` all follow expiry dates, as they follow effective dates.

## Links

A `Link` on a version points at another document by key, with a relation
(`depends_on`, `implements`, `supersedes`, `references`, `cites`, or any
string) and, optionally, the version of the target it was written against.
Links are versioned like the text: a new version keeps its parent's links
unless it sets its own (`links=[]` clears them).

```python
spec, s1 = await ledger.create_document(
    "api-spec", "API spec", "Rate limit: 100 requests a minute.",
    effective_from=date(2026, 1, 1),
)
book, b1 = await ledger.create_document(
    "runbook", "Runbook", "Page on-call above 100 requests a minute.",
    effective_from=date(2026, 1, 1),
    links=[Link(target="api-spec", relation="depends_on", pinned_version=s1.id)],
)
for b in await ledger.backlinks("api-spec"):
    print(b.document_key, b.link.relation, b.version_number)
```

```text
runbook depends_on 1
```

`links(document, as_of=)` reads a document's links on a date, and
`backlinks(document, as_of=)` the documents whose version in force then links
to it. Both take `known_at` and `scope` like every other read.

### Stale links

A link pinned to a version of its target is stale once another version of the
target is in force (or none is). `impact()` shows which documents a draft
would make stale before it is published, and `stale(as_of=)` lists them after:

```python
from recensio.impact import impact

draft = await ledger.ingest(
    spec.id, "Rate limit: 120 requests a minute.",
    effective_from=date(2026, 5, 1), draft=True,
)
report = await impact(ledger, spec.id, draft.id)
print([(d.document_key, d.stale) for d in report.dependents])

await ledger.publish(draft.id)
for s in await ledger.stale(as_of=date(2026, 5, 1)):
    print(s.document_key, "pinned v1, now", f"v{s.target_version_number}")
print(await ledger.stale(as_of=date(2026, 4, 30)))
```

```text
[('runbook', True)]
runbook pinned v1, now v2
[]
```

Updating the pin is a new version of the runbook with the same text, from
`set_links` (or `links=` on the next ingest):

```python
await ledger.set_links(
    "runbook",
    [Link(target="api-spec", relation="depends_on", pinned_version=draft.id)],
)
print(await ledger.stale(as_of=date(2026, 5, 1)))
```

```text
[]
```

## The hash chain

A version's hash covers its expiry and its links. Both are hashed only when
set, so every hash computed before they existed stays valid and
`verify_chain()` passes on older ledgers unchanged.

## HTTP

The FastAPI router takes `expires_on` and `on_expiry` on create, ingest and
new versions, and `POST /documents/{ref}/expiry` sets or clears the head's
expiry (`{"expires_on": null}` removes it).
