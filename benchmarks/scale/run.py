"""Recensio at 1M versions: ingest, size and read latency on SQLite and Postgres.

    python benchmarks/scale/run.py build    --backend sqlite   --work DIR
    python benchmarks/scale/run.py measure  --backend sqlite   --work DIR
    python benchmarks/scale/run.py pushdown --pg-url URL       --work DIR
    python benchmarks/scale/run.py history  --backend sqlite   --work DIR
    python benchmarks/scale/run.py seal     --backend sqlite   --work DIR

A seeded synthetic corpus: `--docs` documents (default 100,000) with
`--versions` versions each (default 10), so 1,000,000 versions. A first
version has 4 to 8 paragraphs of 50 to 110 words from a Zipf-weighted
vocabulary of 6,000 words; each later version replaces one paragraph (70%),
two (20%) or appends one (10%), and comes into force 30 to 365 days after
the one before. Writes go in passes: pass 0 creates every document, pass k
writes version k+1 of every document, so each pass is one tenth of the
versions and a `known_at` between passes sees every document part-way.

`build` is resumable: the next write is found from the number of versions
already stored (every write is atomic), so a killed build picks up where it
stopped. Write times are appended per pass to DIR and the results JSON is
written from them by `measure`.

`pushdown` (Postgres + pgvector) turns every document's records (a segment
over one validity interval) into rows of a pgvector table, with vectors
from Recensio's `HashingEmbedder` at 64 dimensions, a cheap deterministic
hash of the words, so the numbers measure Recensio and Postgres, not an
embedding model. It then times `PgVectorIndex.query` with and without the
point-in-time filter pushed into SQL.

`history` times the hash chain and the history reads: `verify_chain` over
the whole ledger and per document, `history_range` over two years, and
`bisect` over valid and knowledge time, binary and exhaustive.

`seal` measures upgrading a ledger written before the hash chain: it clears
every version's hash in SQL (a pre-0.5.0 ledger has none), times
`seal_history()` hashing them all again, and checks the chain verifies with
the same hashes as before.

Results are merged into benchmarks/scale/results/results.json.
"""

import argparse
import array
import asyncio
import json
import os
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results" / "results.json"
PREFIX = "rc_"
D2015 = date(2015, 1, 1)


# -- corpus ------------------------------------------------------------------------


class Vocabulary:
    def __init__(self, seed: int, size: int = 6000) -> None:
        rng = random.Random(seed)
        letters = "abcdefghijklmnopqrstuvwxyz"
        words: set[str] = set()
        while len(words) < size:
            words.add("".join(rng.choices(letters, k=rng.randint(2, 11))))
        self.words = sorted(words)
        rng.shuffle(self.words)
        acc, self.cum = 0.0, []
        for rank in range(1, size + 1):
            acc += 1 / rank
            self.cum.append(acc)

    def paragraph(self, rng: random.Random) -> str:
        n = rng.randint(50, 110)
        return " ".join(rng.choices(self.words, cum_weights=self.cum, k=n)) + "."


def history(vocab: Vocabulary, seed: int, doc: int, versions: int):
    """[(effective_from, paragraphs)] for every version of document `doc`."""
    rng = random.Random(seed * 1_000_003 + doc)
    paras = [vocab.paragraph(rng) for _ in range(rng.randint(4, 8))]
    eff = D2015 + timedelta(days=rng.randrange(0, 6 * 365))
    out = [(eff, list(paras))]
    for _ in range(1, versions):
        r = rng.random()
        if r < 0.7:
            paras[rng.randrange(len(paras))] = vocab.paragraph(rng)
        elif r < 0.9:
            for i in rng.sample(range(len(paras)), 2):
                paras[i] = vocab.paragraph(rng)
        else:
            paras.append(vocab.paragraph(rng))
        eff += timedelta(days=rng.randint(30, 365))
        out.append((eff, list(paras)))
    return out


def key(doc: int) -> str:
    return f"doc-{doc:06d}"


# -- helpers -----------------------------------------------------------------------


def url_for(args) -> str:
    if args.backend == "sqlite":
        return f"sqlite+aiosqlite:///{Path(args.work) / 'ledger.sqlite'}"
    return args.pg_url


async def open_ledger(url: str):
    from recensio import Ledger
    from recensio.store.sqlalchemy import SqlAlchemyStore

    store = SqlAlchemyStore(url, prefix=PREFIX)
    await store.create_all()
    return store, Ledger(store)


def pct(values, q: float) -> float:
    values = sorted(values)
    if not values:
        return float("nan")
    i = min(len(values) - 1, max(0, round(q * (len(values) - 1))))
    return values[i]


def summary_ms(seconds) -> dict:
    ms = [s * 1000 for s in seconds]
    return {
        "n": len(ms),
        "p50_ms": round(pct(ms, 0.50), 3),
        "p95_ms": round(pct(ms, 0.95), 3),
        "p99_ms": round(pct(ms, 0.99), 3),
        "mean_ms": round(statistics.fmean(ms), 3),
    }


def load_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def save_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str) + "\n")
    tmp.replace(path)


def log(msg: str) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {msg}", flush=True)  # noqa: T201 - progress log


# -- build -------------------------------------------------------------------------


async def build(args) -> None:
    from sqlalchemy import func, select

    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    store, ledger = await open_ledger(url_for(args))
    progress_path = work / f"{args.backend}-progress.json"
    progress = load_json(progress_path) or {
        "docs": args.docs,
        "versions": args.versions,
        "seed": args.seed,
        "passes": {},
    }
    assert (progress["docs"], progress["versions"], progress["seed"]) == (
        args.docs,
        args.versions,
        args.seed,
    ), "the work directory holds a build with other parameters"
    async with store.engine.connect() as conn:
        done = (
            await conn.execute(select(func.count()).select_from(store.versions))
        ).scalar()
    assert done == 0 or progress["passes"], (
        f"{done:,} versions are stored but {progress_path} is missing: "
        "use an empty database"
    )
    total = args.docs * args.versions
    vocab = Vocabulary(args.seed)
    log(f"{args.backend}: {done:,} of {total:,} versions stored, resuming")
    n = done
    while n < total:
        p, start = divmod(n, args.docs)
        stats = progress["passes"].setdefault(str(p), {"seconds": 0.0, "writes": 0})
        times = array.array("d")
        t_chunk = time.perf_counter()
        end = min((p + 1) * args.docs, n + args.chunk)
        for doc in range(start, start + (end - n)):
            eff, paras = history(vocab, args.seed, doc, args.versions)[p]
            text = "\n\n".join(paras)
            t0 = time.perf_counter()
            if p == 0:
                _, v = await ledger.create_document(
                    key(doc), key(doc), text, effective_from=eff
                )
            else:
                v = await ledger.ingest(key(doc), text, effective_from=eff)
            times.append(time.perf_counter() - t0)
        stats["seconds"] += time.perf_counter() - t_chunk
        stats["writes"] += len(times)
        stats["last_published_at"] = v.published_at.isoformat()
        with open(work / f"{args.backend}-pass{p}.f64", "ab") as f:
            times.tofile(f)
        n = end
        save_json(progress_path, progress)
        rate = len(times) / max(1e-9, sum(times))
        log(f"{args.backend}: {n:,}/{total:,} versions (pass {p}, {rate:,.0f}/s)")
    await store.engine.dispose()
    log(f"{args.backend}: build complete")


# -- measure -----------------------------------------------------------------------


async def db_size(args, store) -> dict:
    from sqlalchemy import text

    if args.backend == "sqlite":
        path = Path(args.work) / "ledger.sqlite"
        extra = sum(
            Path(str(path) + s).stat().st_size
            for s in ("-wal", "-journal")
            if Path(str(path) + s).exists()
        )
        return {"bytes": path.stat().st_size + extra}
    async with store.engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT relname, pg_total_relation_size(c.oid) FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = 'public' AND c.relkind = 'r'"
                    " AND relname LIKE :p"
                ),
                {"p": PREFIX + "%"},
            )
        ).all()
    return {"bytes": sum(r[1] for r in rows), "tables": {r[0]: r[1] for r in rows}}


async def counts(store) -> dict:
    from sqlalchemy import func, select

    out = {}
    async with store.engine.connect() as conn:
        for name in ("documents", "versions", "ops", "segments", "snapshots"):
            t = getattr(store, name)
            out[name] = (
                await conn.execute(select(func.count()).select_from(t))
            ).scalar()
    return out


async def timed(fn, items, warmup: int) -> list[float]:
    for item in items[:warmup]:
        await fn(item)
    out = []
    for item in items[warmup:]:
        t0 = time.perf_counter()
        await fn(item)
        out.append(time.perf_counter() - t0)
    return out


async def measure(args) -> None:
    work = Path(args.work)
    progress = load_json(work / f"{args.backend}-progress.json")
    total = progress["docs"] * progress["versions"]
    store, ledger = await open_ledger(url_for(args))
    c = await counts(store)
    assert c["versions"] == total, f"build incomplete: {c['versions']:,} of {total:,}"
    rng = random.Random(args.seed + 1)
    n = args.queries + args.warmup
    docs = [key(rng.randrange(progress["docs"])) for _ in range(n)]
    dates = [D2015 + timedelta(days=rng.randrange(0, 16 * 365)) for _ in range(n)]
    mid = progress["versions"] // 2 - 1
    known_at = datetime.fromisoformat(progress["passes"][str(mid)]["last_published_at"])

    out: dict = {"counts": c}
    log(f"{args.backend}: reads")

    async def as_of(i):
        await ledger.resolve(docs[i], as_of=dates[i])

    async def latest(i):
        await ledger.resolve(docs[i])

    async def known(i):
        await ledger.resolve(docs[i], as_of=dates[i], known_at=known_at)

    async def hist(i):
        await ledger.versions(docs[i])

    pairs = []
    for i in range(n):
        vs = await ledger.versions(docs[i])
        a, b = sorted(rng.sample(range(len(vs)), 2))
        pairs.append((vs[a].id, vs[b].id))

    async def diff(i):
        await ledger.diff(*pairs[i])

    idx = list(range(n))
    out["resolve_as_of"] = summary_ms(await timed(as_of, idx, args.warmup))
    out["resolve_latest"] = summary_ms(await timed(latest, idx, args.warmup))
    out["resolve_known_at"] = summary_ms(await timed(known, idx, args.warmup))
    out["known_at"] = known_at.isoformat()
    out["history"] = summary_ms(await timed(hist, idx, args.warmup))
    out["diff"] = summary_ms(await timed(diff, idx, args.warmup))
    out["size"] = await db_size(args, store)

    passes = {}
    all_times = array.array("d")
    for p in range(progress["versions"]):
        times = array.array("d")
        path = work / f"{args.backend}-pass{p}.f64"
        with open(path, "rb") as f:
            times.frombytes(f.read())
        all_times.extend(times)
        s = progress["passes"][str(p)]
        passes[p] = {
            "versions_after": (p + 1) * progress["docs"],
            "writes": s["writes"],
            "wall_seconds": round(s["seconds"], 1),
            "versions_per_second": round(s["writes"] / s["seconds"], 1),
            **summary_ms(times),
        }
    wall = sum(progress["passes"][str(p)]["seconds"] for p in passes)
    out["ingest"] = {
        "versions": len(all_times),
        "wall_seconds": round(wall, 1),
        "versions_per_second": round(len(all_times) / wall, 1),
        "write": summary_ms(all_times),
        "passes": passes,
    }
    await store.engine.dispose()
    await record(args.backend, out, args, progress)
    log(f"{args.backend}: measured")


# -- pushdown (Postgres + pgvector) ------------------------------------------------


async def pushdown(args) -> None:
    import psycopg

    from recensio import HashingEmbedder
    from recensio.adapters.pgvector import PgVectorIndex
    from recensio.filters import point_in_time

    work = Path(args.work)
    progress = load_json(work / "postgres-progress.json")
    store, ledger = await open_ledger(args.pg_url)
    conninfo = args.pg_url.replace("postgresql+psycopg://", "postgresql://")
    embedder = HashingEmbedder(dimensions=args.dims)
    state_path = work / "pushdown-progress.json"
    state = load_json(state_path) or {"docs_done": 0, "records": 0, "seconds": 0.0}
    async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
        index = PgVectorIndex(conn, table="rc_records")
        await index.create_table(args.dims)
        docs = sorted(await store.list_documents(), key=lambda d: d.key)
        log(f"pushdown: {state['docs_done']:,} of {len(docs):,} documents mirrored")
        batch: list = []
        t0 = time.perf_counter()
        for i in range(state["docs_done"], len(docs)):
            vmap = await ledger._vmap(docs[i].id)
            recs, _ = await ledger._doc_records(docs[i], vmap, None, None)
            batch.extend(recs)
            if len(batch) >= 2000 or i == len(docs) - 1:
                texts = [r.text for r in batch]
                vectors = await embedder.embed(texts)
                await index.upsert(
                    [r.id for r in batch], vectors, texts, [r.flat() for r in batch]
                )
                state["records"] += len(batch)
                state["docs_done"] = i + 1
                state["seconds"] += time.perf_counter() - t0
                t0 = time.perf_counter()
                save_json(state_path, state)
                batch = []
                if (i + 1) % 10_000 < 100:
                    log(f"pushdown: {i + 1:,} documents, {state['records']:,} records")
        if "index_seconds" not in state:
            log("pushdown: building the HNSW index")
            t0 = time.perf_counter()
            await conn.execute(
                "CREATE INDEX IF NOT EXISTS rc_records_hnsw ON rc_records"
                " USING hnsw (embedding vector_cosine_ops)"
            )
            await conn.execute("ANALYZE rc_records")
            state["index_seconds"] = round(time.perf_counter() - t0, 1)
            save_json(state_path, state)
        rng = random.Random(args.seed + 2)
        vocab = Vocabulary(args.seed)
        n = args.queries + args.warmup
        queries = [
            " ".join(rng.choices(vocab.words, cum_weights=vocab.cum, k=7))
            for _ in range(n)
        ]
        vectors = await embedder.embed(queries)
        dates = [D2015 + timedelta(days=rng.randrange(0, 16 * 365)) for _ in range(n)]
        hits = {"filtered": [], "unfiltered": []}

        async def filtered(i):
            f = point_in_time(dates[i], None, set(), ledger.basis_field)
            hits["filtered"].append(len(await index.query(vectors[i], 10, f)))

        async def unfiltered(i):
            hits["unfiltered"].append(len(await index.query(vectors[i], 10, None)))

        idx = list(range(n))
        log("pushdown: queries")
        out = {
            "records": state["records"],
            "mirror_seconds": round(state["seconds"], 1),
            "index_seconds": state["index_seconds"],
            "dimensions": args.dims,
            "index": "hnsw (m=16, ef_construction=64, ef_search=40: pgvector defaults)",
            "k": 10,
            "unfiltered": summary_ms(await timed(unfiltered, idx, args.warmup)),
            "filtered": summary_ms(await timed(filtered, idx, args.warmup)),
        }
        for name in ("filtered", "unfiltered"):
            got = hits[name][args.warmup :]
            out[name]["mean_hits"] = round(statistics.fmean(got), 2)
        cur = await conn.execute("SELECT pg_total_relation_size('rc_records')")
        out["table_bytes"] = (await cur.fetchone())[0]
        cur = await conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        out["pgvector"] = (await cur.fetchone())[0]
    await store.engine.dispose()
    await record("pushdown", out, args, progress)
    log("pushdown: measured")


# -- history (hash chain, ranges, bisect) -----------------------------------------


async def history_reads(args) -> None:
    work = Path(args.work)
    progress = load_json(work / f"{args.backend}-progress.json")
    store, ledger = await open_ledger(url_for(args))
    rng = random.Random(args.seed + 3)
    n = args.queries + args.warmup
    nv = progress["versions"]
    docs = [key(rng.randrange(progress["docs"])) for _ in range(n)]
    starts = [D2015 + timedelta(days=rng.randrange(0, 14 * 365)) for _ in range(n)]
    # a check that flips once: the version in force is at most number m
    limits = [rng.randint(1, nv - 1) for _ in range(n)]
    out: dict = {}

    log(f"{args.backend}: verify_chain over the ledger")
    t0 = time.perf_counter()
    report = await ledger.verify_chain()
    out["verify_chain_all"] = {
        "seconds": round(time.perf_counter() - t0, 1),
        "documents": len(report.documents),
        "versions_checked": report.total("checked"),
        "events": report.total("events"),
        "breaks": len(report.breaks),
    }
    assert report.ok, report.summary()
    del report
    log(f"{args.backend}: {out['verify_chain_all']}")

    async def verify_one(i):
        r = await ledger.verify_chain(docs[i])
        assert r.ok

    transitions = []

    async def history_range(i):
        h = await ledger.history_range(
            docs[i], starts[i], starts[i] + timedelta(days=730)
        )
        transitions.append(len(h.transitions))

    def check(i):
        return lambda res: res is not None and res.version.number <= limits[i]

    steps: dict[str, list[int]] = {}
    flips: dict[str, list] = {}

    def bisect(name, exhaustive, **kw):
        async def run(i):
            r = await ledger.bisect(
                check(i), document=docs[i], exhaustive=exhaustive, **kw
            )
            steps.setdefault(name, []).append(r.steps)
            flips.setdefault(name, []).append(r.flip.after if r.flip else None)

        return run

    far = date(2040, 1, 1)  # every version in force: knowledge time decides
    runs = {
        "verify_chain_document": verify_one,
        "history_range_2y": history_range,
        "bisect_valid": bisect("bisect_valid", False),
        "bisect_valid_exhaustive": bisect("bisect_valid_exhaustive", True),
        "bisect_known": bisect("bisect_known", False, over="known", as_of=far),
        "bisect_known_exhaustive": bisect(
            "bisect_known_exhaustive", True, over="known", as_of=far
        ),
    }
    idx = list(range(n))
    for name, fn in runs.items():
        log(f"{args.backend}: {name}")
        out[name] = summary_ms(await timed(fn, idx, args.warmup))
        if name in steps:
            got = steps[name][args.warmup :]
            out[name]["mean_steps"] = round(statistics.fmean(got), 2)
    out["history_range_2y"]["mean_transitions"] = round(
        statistics.fmean(transitions[args.warmup :]), 2
    )
    for axis in ("valid", "known"):
        a = flips[f"bisect_{axis}"][args.warmup :]
        b = flips[f"bisect_{axis}_exhaustive"][args.warmup :]
        out[f"bisect_{axis}"]["agrees_with_exhaustive"] = sum(
            x == y for x, y in zip(a, b)
        )
    await store.engine.dispose()
    await record(f"{args.backend}-history", out, args, progress)
    log(f"{args.backend}: history measured")


async def seal(args) -> None:
    from sqlalchemy import JSON, cast, func, update
    from sqlalchemy.dialects.postgresql import JSONB, array

    work = Path(args.work)
    progress = load_json(work / f"{args.backend}-progress.json")
    store, ledger = await open_ledger(url_for(args))
    payload = store.versions.c.payload
    rng = random.Random(args.seed + 4)
    sample = sorted({key(rng.randrange(progress["docs"])) for _ in range(200)})
    before = {}
    for k in sample:
        for v in await ledger.versions(k):
            before[v.id] = v.hash
    assert all(before.values()), "the ledger is not sealed: build it with 0.5.0"
    log(f"{args.backend}: clearing every version's hash")
    t0 = time.perf_counter()
    async with store.engine.begin() as conn:
        if args.backend == "sqlite":
            cleared_payload = func.json_set(payload, "$.hash", func.json("null"))
        else:
            cleared_payload = cast(
                func.jsonb_set(
                    cast(payload, JSONB), array(["hash"]), cast("null", JSONB)
                ),
                JSON,
            )
        stmt = update(store.versions).values(payload=cleared_payload)
        cleared = (await conn.execute(stmt)).rowcount
    clear_seconds = time.perf_counter() - t0
    unsealed = (await ledger.verify_chain(sample[0])).total("unsealed")
    assert unsealed == len(await ledger.versions(sample[0])), unsealed
    log(f"{args.backend}: seal_history over {cleared:,} versions")
    t0 = time.perf_counter()
    sealed = await ledger.seal_history()
    seconds = time.perf_counter() - t0
    same = 0
    for k in sample:
        for v in await ledger.versions(k):
            same += v.hash == before[v.id]
    assert same == len(before), f"{same} of {len(before)} hashes match"
    out = {
        "cleared": cleared,
        "clear_seconds": round(clear_seconds, 1),
        "sealed": sealed,
        "seconds": round(seconds, 1),
        "versions_per_second": round(sealed / seconds, 1),
        "sample_hashes_identical": same,
    }
    await store.engine.dispose()
    await record(f"{args.backend}-seal", out, args, progress)
    log(f"{args.backend}: sealed {out}")


# -- results -----------------------------------------------------------------------


def _sh(cmd) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def _niceness():
    try:
        return os.getpriority(os.PRIO_PROCESS, 0)
    except OSError:
        return None


def machine() -> dict:
    cpu, ram = platform.processor() or platform.machine(), 0
    if sys.platform == "darwin":
        cpu = _sh(["sysctl", "-n", "machdep.cpu.brand_string"]) or cpu
        ram = int(_sh(["sysctl", "-n", "hw.memsize"]) or 0)
    elif Path("/proc/meminfo").exists():
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                ram = int(line.split()[1]) * 1024
    sha = _sh(["git", "-C", str(HERE), "rev-parse", "--short", "HEAD"])
    dirty = bool(
        _sh(["git", "-C", str(HERE), "status", "--porcelain", "--", "../../src"])
    )

    def version(pkg):
        try:
            return importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            return None

    return {
        "cpu": cpu,
        "cpu_count": os.cpu_count(),
        "ram_gb": round(ram / 2**30, 1),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": platform.python_version(),
        "recensio_git": sha + ("-dirty" if dirty else ""),
        "sqlalchemy": version("sqlalchemy"),
        "aiosqlite": version("aiosqlite"),
        "psycopg": version("psycopg"),
        "sqlite": sqlite3.sqlite_version,
        "niceness": _niceness(),
    }


async def pg_version(url: str) -> str:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(url)
    async with engine.connect() as conn:
        v = (await conn.execute(text("SHOW server_version"))).scalar()
    await engine.dispose()
    return v


async def record(name: str, out: dict, args, progress: dict) -> None:
    data = load_json(RESULTS)
    m = machine()
    if args.backend == "postgres":
        m["postgres"] = await pg_version(args.pg_url)
    out["machine"] = m
    out["date"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out["corpus"] = {
        "documents": progress["docs"],
        "versions_per_document": progress["versions"],
        "seed": progress["seed"],
    }
    data.setdefault("runs", {})[name] = out
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    save_json(RESULTS, data)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "stage", choices=["build", "measure", "pushdown", "history", "seal"]
    )
    ap.add_argument("--backend", choices=["sqlite", "postgres"], default="sqlite")
    ap.add_argument("--pg-url", default=os.environ.get("RECENSIO_SCALE_PG_URL"))
    ap.add_argument("--work", required=True, help="scratch directory for the DB")
    ap.add_argument("--docs", type=int, default=100_000)
    ap.add_argument("--versions", type=int, default=10)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--chunk", type=int, default=5000)
    ap.add_argument("--queries", type=int, default=1000)
    ap.add_argument("--warmup", type=int, default=50)
    ap.add_argument("--dims", type=int, default=64)
    args = ap.parse_args()
    if args.stage == "pushdown":
        args.backend = "postgres"
    if args.backend == "postgres" and not args.pg_url:
        ap.error("Postgres needs --pg-url or RECENSIO_SCALE_PG_URL")
    asyncio.run(
        {
            "build": build,
            "measure": measure,
            "pushdown": pushdown,
            "history": history_reads,
            "seal": seal,
        }[args.stage](args)
    )


if __name__ == "__main__":
    main()
