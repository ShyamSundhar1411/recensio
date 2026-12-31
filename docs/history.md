# History and integrity

> Prove the history was not rewritten, find where an answer changed, and see how a document changed over a period, and check the timeline for problems.

[← Home](index.md)

Every page here runs as written, with top-level `await` (`python -m asyncio`
or a notebook), and the test suite checks each output shown. It uses one
small ledger: a pricing page with a revision, a late correction and a mistake
that was withdrawn.

```python
from datetime import date, datetime, timedelta, timezone

from recensio import Ledger, MemoryStore


class Clock:  # a fixed clock, so the times below are the same on every run
    t = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        Clock.t += timedelta(days=1)
        return Clock.t


ledger = Ledger(MemoryStore(), clock=Clock())
doc, v1 = await ledger.create_document(
    "pricing", "Pricing",
    "Standard plan: 10 EUR per month.\n\nSupport: email only.",
    effective_from=date(2026, 1, 1),
)
v2 = await ledger.ingest(
    doc.id,
    "Standard plan: 10 EUR per month.\n\nSupport: email and chat.",
    effective_from=date(2026, 3, 1),
)
# learned later: the price rose on 1 February
fix = await ledger.ingest(
    doc.id,
    "Standard plan: 12 EUR per month.\n\nSupport: email only.",
    effective_from=date(2026, 2, 1),
    parent=v1.id, branch=True, author="finance", note="price rise from 1 Feb",
)
v4 = await ledger.merge(doc.id, [v2.id, fix.id])
oops = await ledger.ingest(
    doc.id,
    "Standard plan: 1 EUR per month.\n\nSupport: email and chat.",
    effective_from=date(2026, 4, 1),
)
await ledger.withdraw(oops.id, "typo in the price", by="finance")
```

## Verify the chain

Every version has a hash over its parents' hashes, its text and everything
recorded about it. Publishing and withdrawing are events, chained per
document. `verify_chain` recomputes both and names every break.

```python
report = await ledger.verify_chain()
print(report.summary())
```

```text
ok: 1 documents, 5 versions checked, 6 events
```

Change anything after the fact, here the note on the correction, and the
chain says which version no longer matches:

```python
stored = await ledger.store.get_version(fix.id)
await ledger.store.update_version(stored.model_copy(update={"note": "always 12"}))
report = await ledger.verify_chain()
print(report.first_break.kind.value, "|", report.first_break.detail)
await ledger.store.update_version(stored)  # put it back
```

```text
version hash | v3 differs from what was hashed
```

A ledger written before 0.5.0 has no hashes: `verify_chain` reports those
versions as `unsealed`, and `await ledger.seal_history()` hashes them once.
Events are never invented for the past; versions published before a
document's first event are counted as `before_chain`. Compacted versions are
reported as not checked unless you pass the compaction archive:
`verify_chain(archive="archive.jsonl")`.

Evidence bundles made with a ledger (see [Recipes](recipes.md)) record each
version's hash and the document's latest event, so verifying a bundle later
also checks that the history it came from is still the same.

## Find where an answer changed

`bisect` takes a check over an answer and finds the first point where its
result flips. Over valid time it walks the dates the text in force changes:

```python
result = await ledger.bisect(
    lambda res: "10 EUR" in res.text, document="pricing", start=date(2026, 1, 1)
)
flip = result.flip
print(flip.before, "->", flip.after, f"in {result.steps} of {result.points} points")
print([s.text for s in flip.diff.added])
print(flip.versions_after[0].author, "|", flip.versions_after[0].note)
```

```text
2026-01-01 -> 2026-02-01 in 3 of 3 points
['Standard plan: 12 EUR per month.']
finance | price rise from 1 Feb
```

Over knowledge time it walks the moments versions were published or
withdrawn, for the text in force on one date. That finds the late correction
that changed an old answer:

```python
result = await ledger.bisect(
    lambda res: "10 EUR" in res.text,
    document="pricing", over="known", as_of=date(2026, 2, 15),
)
print(result.flip.after.isoformat(), "|", result.flip.versions_after[0].note)
```

```text
2026-01-08T09:00:00+00:00 | price rise from 1 Feb
```

Pass `query=` instead of `document=` to check a search's hits. Binary search
assumes the result flips once in the range; `exhaustive=True` checks every
point and returns every flip. Agents get the same as the MCP tool
`bisect_answer`.

## See how a document changed over a period

`history_range` gives what was in force on the start date, then each change
up to the end date (exclusive), on the date it took effect:

```python
h = await ledger.history_range("pricing", date(2026, 1, 15), date(2026, 6, 1))
print([s.text for s in h.initial.segments])
for t in h.transitions:
    print(t.on, t.kind.value, f"v{t.version_number}", "|", t.after.text if t.after else t.before.text)
```

```text
['Standard plan: 10 EUR per month.', 'Support: email only.']
2026-02-01 changed v3 | Standard plan: 12 EUR per month.
2026-03-01 changed v4 | Support: email and chat.
```

The withdrawn April price never took effect, so it is not there. Pass
`known_at=` to see the period as the ledger knew it at a time.

`search_range` searches everything in force at some point in a range and
groups it by lineage, a passage and what took its place, oldest first:

```python
(top, *_) = await ledger.search_range("standard plan price", date(2026, 1, 1), date(2026, 6, 1), k=1)
for r in top.records:
    print(r.valid_from, r.valid_to, "|", r.text)
```

```text
2026-01-01 2026-02-01 | Standard plan: 10 EUR per month.
2026-02-01 None | Standard plan: 12 EUR per month.
```

## Check the timeline

`lint` checks the timeline of every document a scope sees for problems that
resolve answers around without a word. Say an invoice run pinned the April
price before it was withdrawn, and a support change in force from 1 March
was recorded from v2 instead of from the merge, the head:

```python
await ledger.pin(oops.id, "April invoices used it", ref="inv-2026-04")
v6 = await ledger.ingest(
    doc.id,
    "Standard plan: 10 EUR per month.\n\nSupport: email, chat and phone.",
    effective_from=date(2026, 3, 1), parent=v2.id, branch=True,
)
for f in await ledger.lint():
    print(f.severity.value, f.rule.value, "|", f.message)
    print("  fix:", f.hint)
```

```text
error pin_on_withdrawn | The pin 'April invoices used it' (inv-2026-04) relies on v5 of 'pricing', withdrawn on 2026-01-11: typo in the price.
  fix: Re-check the decision against the version in force now on the same date, and pin that version.
warning same_effective_date | v4 and v6 of 'pricing' are both in force from 2026-03-01 and neither descends from the other. v6 wins (published later), so v4 does not apply on any date from 2026-03-01, as known now.
  fix: If v6 replaces v4, record it as an edit of it (parent=v4); if both should apply, merge them; if one is a mistake, withdraw it.
```

The second finding matters: v6 was built on v2, so from 1 March the
February price rise is gone again.

```python
print((await ledger.resolve("pricing", date(2026, 3, 15))).text)
```

```text
Standard plan: 10 EUR per month.
Support: email, chat and phone.
```

Each `Finding` carries its `rule` (a `LintRule`), a `severity` (a
`Severity`: error, warning or info), the document keys and version ids
involved, a `message` and a fix `hint`. Errors come first. The rules:

| Rule | Severity | Finds |
|---|---|---|
| `same_effective_date` | warning | Two live versions of one line (global, or one scope's overlay) in force from the same date, where neither descends from the other. Resolve takes the one published later (then the higher number), so the other never applies from that date on |
| `never_in_force` | warning | A live version resolve never chooses, on any date, at any moment since it was published. A ledger never writes one itself (a later publish always wins on its own date), so this finds histories that were imported, or written by processes whose clocks disagree |
| `pin_on_withdrawn` | error | A pin on a version that was later withdrawn: a decision rests on text that should never have applied |
| `stale_draft` | info | A draft older than the retention policy keeps drafts (`RetentionPolicy.drafts_after_days`, 30 by default), which compaction removes; pinned drafts are left out |
| `stale_link` | warning | A link pinned to a version of its target that is no longer the one in force today: the document was written against text that has since changed ([Expiry and links](expiry-and-links.md)) |
| `slot_conflict` | warning | A document and a document it links to give different values for the same slot today ([Fact slots](slots.md)) |
| `ended_in_use` | warning | A document with nothing in force since it expired, that documents in force still link to |

The last three read the timeline as it stands today, by the ledger's clock.

`lint(scope)` checks the global documents and lines plus that scope's own;
`document=` checks one document, `rules=` runs only the rules named (or
given as instances or classes), and `policy=` sets the retention policy.

Rules are a registry, like telemetry backends. Subclass `TimelineRule`, set
a `name` and a `severity`, and yield findings from `check`. Pass it in
`rules=`, or register it with `register_rule(NoteRequired)`, after which its
name works too and `lint` runs it with the others by default:

```python
from recensio.lint import Severity, TimelineRule


class NoteRequired(TimelineRule):
    name = "note_required"
    severity = Severity.INFO

    async def check(self, ctx):
        for v in ctx.versions.values():
            if v.is_live and not v.note:
                yield ctx.finding(self, [v], f"v{v.number} of {ctx.document.key!r} has no note", "Say why it changed.")


for f in await ledger.lint(rules=[NoteRequired]):
    print(f.message)
```

```text
v2 of 'pricing' has no note
v6 of 'pricing' has no note
```

Agents get the same as the MCP tool `lint_timeline`.
