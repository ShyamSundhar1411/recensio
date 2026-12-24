"""A small, deterministic ledger for retrieval-quality checks.

It exercises three weak spots of passage retrieval over versioned text:

- duplicates: a boilerplate line repeated inside one document and across
  documents, and a paragraph that changed by one word between versions (both
  versions come back when no date is asked);
- a long document whose text does not split: one line of several thousand
  characters, revised once;
- grounding: every hit should say which document, version, effective date,
  segment and character span it came from.

Run the golden set with the evaluation CLI (from the repository root):

    PYTHONPATH=examples/quality python -m recensio.eval run \
        --golden examples/quality/golden.jsonl --pipeline fixture:build --k 5

and the two measures the report does not carry (mean characters returned
per query, and the share of hits whose citation verifies against the store):

    PYTHONPATH=examples/quality python examples/quality/fixture.py

Everything is in memory; the dense channel is the hashing embedder. Ids are
deterministic (a counter instead of random UUIDs) so that ties, which
break on record ids last, order the same on every run.
"""

import asyncio
import itertools
import json
import sys
import uuid
from datetime import date
from pathlib import Path
from unittest import mock

from recensio import Ledger, MemoryStore, hybrid_graph
from recensio.eval import LedgerRetriever, load_golden

HERE = Path(__file__).parent
GOLDEN = HERE / "golden.jsonl"

BOILERPLATE = "Contact support for exceptions."

REFUNDS_V1 = f"""# Refund policy

Refunds are issued to the original payment method within the refund window, which is thirty days from the date of delivery for every order placed through the online store or the mobile application.

{BOILERPLATE}

Opened items are refunded at the full price when they are returned unused and in the original packaging.

{BOILERPLATE}
"""

REFUNDS_V2 = REFUNDS_V1.replace("thirty days", "fourteen days")

SHIPPING = f"""# Shipping policy

Standard orders ship within two business days and arrive within a week.

Express orders placed before noon ship on the same day.

{BOILERPLATE}
"""

BACKUPS = """# Backups FAQ

Backups are taken every night and copied to a second region.

Restoring a backup is requested through the service desk.
"""

# One line of prose, as a document converted from a format with no line
# breaks would arrive. Each sentence states a distinct fact.
OPERATIONS = [
    "This handbook describes how the platform team runs production services.",
    "Every service has a named owner who is accountable for its availability.",
    "Owners review their service dashboards at the start of each working day.",
    "Alerts are routed to the on-call engineer through the paging system.",
    "The on-call rotation changes every Monday at ten in the morning.",
    "An engineer who is paged acknowledges the alert within five minutes.",
    "Incidents are declared when a customer-facing service is degraded.",
    "The incident commander coordinates the response and keeps a timeline.",
    "Status updates are posted to the public status page every thirty minutes.",
    "A post-incident review is written within five working days of resolution.",
    "Reviews describe contributing factors and never assign individual blame.",
    "Action items from reviews are tracked until they are closed.",
    "Changes to production are made through the deployment pipeline only.",
    "Each change is reviewed by a second engineer before it is merged.",
    "Deployments are paused during the end-of-year change freeze.",
    "Feature flags let a change be switched off without a new deployment.",
    "Database schema migrations are applied before the code that needs them.",
    "Capacity is planned each quarter from the growth forecast.",
    "Load tests are run against the staging environment before large launches.",
    "The backup retention period is thirty-five days for all production databases.",
    "Backups are encrypted at rest with keys held in the key management service.",
    "Restores are tested every month on a randomly chosen database.",
    "Failover drills run every quarter and switch traffic to the secondary region.",
    "The recovery time objective for tier one services is four hours.",
    "The recovery point objective for tier one services is fifteen minutes.",
    "Access to production requires a hardware security key.",
    "Access reviews are completed every month by each team lead.",
    "Accounts of people who leave the company are disabled on their last day.",
    "Secrets are rotated every ninety days or immediately after a suspected leak.",
    "Logs are kept for one year and then deleted.",
    "Personal data in logs is masked before the logs are written.",
    "Vulnerability scans run every night on all container images.",
    "Critical vulnerabilities are patched within seven days of disclosure.",
    "Third-party dependencies are updated at least once a month.",
    "Cost reports are sent to service owners at the end of each month.",
    "Unused resources are removed after the owner confirms they are not needed.",
    "Runbooks are stored next to the code of the service they describe.",
    "Every runbook names the dashboards and alerts it relies on.",
    "New engineers shadow the on-call rotation for two weeks before joining it.",
    "This handbook is reviewed every six months by the platform team.",
]
OPERATIONS_V1 = " ".join(OPERATIONS) + "\n"
OPERATIONS_V2 = OPERATIONS_V1.replace(
    "Logs are kept for one year", "Logs are kept for two years"
)


async def ledger() -> Ledger:
    counter = itertools.count(1)
    with mock.patch("uuid.uuid4", lambda: uuid.UUID(int=next(counter))):
        return await _build()


async def _build() -> Ledger:
    led = Ledger(MemoryStore())
    await led.create_document(
        "policy:refunds", "Refunds", REFUNDS_V1, effective_from=date(2025, 1, 1)
    )
    await led.ingest("policy:refunds", REFUNDS_V2, effective_from=date(2025, 7, 1))
    await led.create_document(
        "policy:shipping", "Shipping", SHIPPING, effective_from=date(2025, 1, 1)
    )
    await led.create_document(
        "faq:backups", "Backups FAQ", BACKUPS, effective_from=date(2025, 1, 1)
    )
    await led.create_document(
        "manual:operations",
        "Operations handbook",
        OPERATIONS_V1,
        effective_from=date(2025, 1, 1),
    )
    await led.ingest(
        "manual:operations", OPERATIONS_V2, effective_from=date(2025, 9, 1)
    )
    return led


async def build() -> LedgerRetriever:
    """The default ledger pipeline over the fixture (the CLI's factory)."""
    return LedgerRetriever(await ledger(), hybrid_graph(), cache_corpus=True)


async def grounding(k: int = 5) -> dict:
    """Mean characters returned per query, and the share of hits whose
    citation (document key, version number, effective date, segment and
    character span) verifies against the stored segment text."""
    led = await ledger()
    pipe = hybrid_graph()
    chars: list[int] = []
    hits_total = cited = 0
    for q in load_golden(GOLDEN):
        hits = await led.search(
            q.query, q.k or k, as_of=q.as_of, scope=q.scope, pipeline=pipe, track=False
        )
        chars.append(sum(len(h.text) for h in hits))
        segments = await led.store.get_segments({h.segment_id for h in hits})
        for h in hits:
            hits_total += 1
            start, end = getattr(h, "start", None), getattr(h, "end", None)
            seg = segments.get(h.segment_id)
            if (
                h.document_key
                and h.version_number is not None
                and h.valid_from is not None
                and seg is not None
                and start is not None
                and end is not None
                and seg.text[start:end] == h.text
            ):
                cited += 1
    return {
        "queries": len(chars),
        "hits": hits_total,
        "context_chars_mean": round(sum(chars) / len(chars), 1) if chars else 0.0,
        "context_chars_max": max(chars, default=0),
        "citable_rate": round(cited / hits_total, 6) if hits_total else 0.0,
    }


if __name__ == "__main__":
    sys.stdout.write(json.dumps(asyncio.run(grounding()), indent=1) + "\n")
