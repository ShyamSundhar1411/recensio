"""Writes to a ledger until it is killed; used by test_crash_safety.py.

    python crash_worker.py URL PREFIX SEED JOURNAL

Each write appends an `intent` line to JOURNAL (flushed and fsynced) with the
text the new version must have, then a `done` line once the call returned.
Writes: create a document, revise the head (ingest stores only the set
difference), revise against an older version (`since`, a three-way merge),
and branch then merge.
"""

import asyncio
import json
import os
import random
import sys
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ledger_integrity import D0, open_ledger, paragraphs, text_of  # noqa: E402

from recensio import MergeConflict  # noqa: E402


class Journal:
    def __init__(self, path: str) -> None:
        self.f = open(path, "a")  # noqa: SIM115 - open until the kill

    def write(self, **entry) -> None:
        self.f.write(json.dumps(entry) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())


async def texts(ledger, version_id: str) -> list[str]:
    return [s.text for s in await ledger.materialise(version_id)]


def changed(rng, paras: list[str], tag: str, avoid=()) -> tuple[list[str], int]:
    i = rng.choice([j for j in range(len(paras)) if j not in avoid])
    out = list(paras)
    out[i] = f"{tag} replaces paragraph {i}"
    return out, i


async def main(url: str, prefix: str, seed: int, journal_path: str) -> None:
    rng = random.Random(seed)
    store, ledger = await open_ledger(url, prefix)
    journal = Journal(journal_path)
    docs = [d.key for d in await store.list_documents()]
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    n = 0
    while True:
        n += 1
        tag = f"s{seed}n{n}"
        op = rng.choice(["create", "revise", "revise", "since", "branch"])
        if op == "create" or not docs:
            paras = paragraphs(tag, rng.randint(4, 40))
            key = f"doc-{tag}"
            journal.write(kind="intent", op="create", key=key, parents=[], paras=paras)
            doc, v = await ledger.create_document(
                key, key, text_of(paras), effective_from=D0
            )
            journal.write(kind="done", version=v.id)
            docs.append(key)
            continue
        key = rng.choice(docs)
        head = await ledger.head(key)
        head_paras = await texts(ledger, head.id)
        later = head.effective_from + timedelta(days=1)
        if op == "revise":
            paras, _ = changed(rng, head_paras, tag)
            journal.write(kind="intent", op=op, key=key, parents=[head.id], paras=paras)
            v = await ledger.ingest(
                key, text_of(paras), parent=head.id, effective_from=later
            )
            journal.write(kind="done", version=v.id)
            continue
        if not head.parents:
            continue
        base = head.parents[0]
        base_paras = await texts(ledger, base)
        if len(base_paras) != len(head_paras):
            continue
        touched = [i for i, (a, b) in enumerate(zip(base_paras, head_paras)) if a != b]
        if len(touched) == len(head_paras):
            continue
        if op == "since":
            # revise the base on a paragraph the head left alone: the merged
            # result is the head with that paragraph replaced
            revised, i = changed(rng, base_paras, tag, avoid=touched)
            paras = list(head_paras)
            paras[i] = revised[i]
            journal.write(kind="intent", op=op, key=key, parents=[head.id], paras=paras)
            v = await ledger.ingest(
                key, text_of(revised), since=base, effective_from=later
            )
            journal.write(kind="done", version=v.id)
            continue
        # branch from the head's parent, then merge the branch into the head
        branched, i = changed(rng, base_paras, tag, avoid=touched)
        journal.write(
            kind="intent", op="branch", key=key, parents=[base], paras=branched
        )
        b = await ledger.ingest(
            key,
            text_of(branched),
            parent=base,
            branch=True,
            effective_from=head.effective_from,
        )
        journal.write(kind="done", version=b.id)
        merged = list(head_paras)
        merged[i] = branched[i]
        journal.write(
            kind="intent", op="merge", key=key, parents=[head.id, b.id], paras=merged
        )
        try:
            m = await ledger.merge(key, [head.id, b.id], effective_from=later)
        except MergeConflict:
            journal.write(kind="skipped")
            continue
        journal.write(kind="done", version=m.id)


if __name__ == "__main__":
    url, prefix, seed, journal_path = sys.argv[1:5]
    asyncio.run(main(url, prefix, int(seed), journal_path))
