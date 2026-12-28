"""Kill a writing process with SIGKILL at random points, then check the ledger.

Each iteration starts `crash_worker.py` on the same database, lets it write
for a random time (seeded), kills it, reopens the database and checks that
every completed write reads back whole, the interrupted write is either
fully present or fully absent, no row is orphaned, version numbers have no
gaps, and attest/verify passes. RECENSIO_CRASH_ITERATIONS sets the number of
kills per backend (default 50). Skip with `-m "not crash"`.
"""

import json
import os
import random
import signal
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("aiosqlite")

from ledger_integrity import (  # noqa: E402
    backend_params,
    check_readable,
    check_storage,
    drop_tables,
    new_prefix,
    open_ledger,
    url_for,
)

pytestmark = [
    pytest.mark.crash,
    pytest.mark.skipif(sys.platform == "win32", reason="needs SIGKILL"),
]

ITERATIONS = int(os.environ.get("RECENSIO_CRASH_ITERATIONS", "50"))
WORKER = Path(__file__).with_name("crash_worker.py")


def _run_and_kill(url, prefix, seed, journal, delay) -> None:
    proc = subprocess.Popen(
        [sys.executable, str(WORKER), url, prefix, str(seed), str(journal)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = proc.stdout.readline()
        assert line.strip() == "ready", proc.stderr.read()
        try:
            proc.wait(timeout=delay)
        except subprocess.TimeoutExpired:
            proc.send_signal(signal.SIGKILL)
            proc.wait()
        else:  # it stopped by itself: a failure in the worker
            pytest.fail(f"worker exited {proc.returncode}: {proc.stderr.read()}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


def _entries(journal: Path) -> tuple[list[tuple[dict, str]], dict | None]:
    """(intent, version id) for each completed write, and the interrupted one."""
    done, pending = [], None
    if not journal.exists():
        return done, pending
    for line in journal.read_text().splitlines():
        e = json.loads(line)
        if e["kind"] == "intent":
            pending = e
        elif e["kind"] == "done":
            done.append((pending, e["version"]))
            pending = None
        else:
            pending = None
    return done, pending


async def _matches(ledger, version, intent) -> list[str]:
    doc = await ledger.get_document_by_id(version.document_id)
    texts = [s.text for s in await ledger.materialise(version.id)]
    problems = []
    if doc.key != intent["key"]:
        problems.append(f"{version.id}: in {doc.key}, meant for {intent['key']}")
    if version.parents != intent["parents"]:
        problems.append(f"{version.id}: parents {version.parents}")
    if texts != intent["paras"]:
        problems.append(f"{version.id}: text differs from the {intent['op']} write")
    return problems


@pytest.mark.parametrize("backend", backend_params())
async def test_killed_writers_leave_a_consistent_ledger(backend, tmp_path):
    url, prefix = url_for(backend, tmp_path), new_prefix()
    store, ledger = await open_ledger(url, prefix, create=True)
    await store.engine.dispose()
    rng = random.Random(1234)
    known: set[str] = set()
    tally = {"kills": 0, "writes": 0, "interrupted": 0, "present": 0, "absent": 0}
    try:
        for i in range(ITERATIONS):
            journal = tmp_path / f"journal-{i}.jsonl"
            _run_and_kill(url, prefix, i, journal, rng.uniform(0.05, 0.6))
            tally["kills"] += 1
            store, ledger = await open_ledger(url, prefix)
            try:
                done, pending = _entries(journal)
                versions = {v.id: v for v in await store.list_all_versions()}
                new = set(versions) - known
                problems = []
                for intent, vid in done:
                    if vid not in versions:
                        problems.append(f"completed {intent['op']} {vid} is missing")
                    else:
                        problems += await _matches(ledger, versions[vid], intent)
                extra = new - {vid for _, vid in done}
                if pending is not None:
                    tally["interrupted"] += 1
                    tally["present" if extra else "absent"] += 1
                if len(extra) > 1 or (extra and pending is None):
                    problems.append(f"{len(extra)} versions nobody wrote")
                elif extra:
                    problems += await _matches(
                        ledger, versions[next(iter(extra))], pending
                    )
                problems += await check_storage(store)
                touched = {versions[v].document_id for v in new}
                problems += await check_readable(ledger, new, touched)
                assert problems == [], f"after kill {i}: {problems}"
                known |= new
                tally["writes"] += len(done)
            finally:
                await store.engine.dispose()
    finally:
        sys.stdout.write(  # summary, shown with -s
            f"\n{backend} crash tally: {tally}, versions: {len(known)}\n"
        )
        if backend == "postgres":
            await drop_tables(url, prefix)
    assert tally["interrupted"] > 0
