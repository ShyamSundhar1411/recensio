"""Recensio performance benchmark: search overhead, ingestion, scaling.

    uv run --all-extras --with chromadb python benchmarks/perf/run.py
    uv run --all-extras --with chromadb python benchmarks/perf/run.py --sizes 1000 10000
    uv run python benchmarks/perf/run.py --report-only   # rewrite the Markdown

A seeded synthetic corpus of versioned documents (paragraphs of 50 to 110
words, effective dates spread over 2015 to 2026, some backdated corrections
on branches) is ingested into a Ledger, mirrored into a persistent Chroma
collection through `ChromaSink`, then searched with the raw collection and
with `ledger.wrap(...)` in each mode, and with `Ledger.search`.

Embeddings are Recensio's `HashingEmbedder` (hashed bag of words, 512
dimensions), and query vectors are computed once before timing, so the
numbers measure Recensio and Chroma, not an embedding model.

Each size runs in its own child process (so peak RSS is per size). Results
are merged into `results/results.json` (one entry per size; re-running a
size replaces it) and `results/results.md` is regenerated from the JSON.
"""

import argparse
import asyncio
import gc
import json
import os
import platform
import random
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any, Awaitable, Callable

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
REPO = HERE.parent.parent


def say(*parts: Any) -> None:
    sys.stderr.write(" ".join(str(p) for p in parts) + "\n")
    sys.stderr.flush()


# -- corpus -----------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return text.split()


COMMON = _words(
    """
the of and to in a is that for it as with was on be by this are or from at
which an have not has but were all their one can been more if will would there
other when what so its also into only such any may must shall each should than
these under within after before where who during without between both upon
"""
)

DOMAIN = _words(
    """
policy customer refund payment invoice delivery contract supplier clause notice
period day days month months year annual quarterly fee fees charge rate tariff
amount limit threshold approval manager director board committee review audit
record records document documents version effective date dates schedule term
terms condition conditions obligation obligations party parties agreement
service services product products order orders shipment goods warehouse stock
inventory return returns exchange warranty claim claims damage loss liability
insurance coverage premium deductible employee employees staff leave holiday
salary overtime training safety incident report reports reporting compliance
regulation regulations authority license permit inspection standard standards
quality control process procedure procedures request requests form forms data
privacy personal information consent retention deletion access security
account accounts balance credit debit transfer bank currency exchange tax
taxes duty duties customs import export origin tariff classification code
codes heading chapter section article paragraph appendix annex table entry
written prior reasonable material breach termination renewal extension
"""
)


def _syllable_words(rng: random.Random, n: int) -> list[str]:
    onsets = _words("b c d f g h j k l m n p r s t v w z br cr dr fr gr pr tr st sp")
    vowels = _words("a e i o u ai ea io ou")
    codas = ["", "n", "r", "s", "t", "l", "nd", "st", "nt", "rk"]
    out: set[str] = set()
    while len(out) < n:
        k = rng.choice((2, 2, 3, 3, 4))
        w = "".join(rng.choice(onsets) + rng.choice(vowels) for _ in range(k))
        out.add(w + rng.choice(codas))
    return sorted(out)


class Vocabulary:
    """Function words, domain words and synthetic terms, Zipf-weighted."""

    def __init__(self, rng: random.Random, size: int = 6000) -> None:
        words = list(dict.fromkeys(COMMON + DOMAIN))
        words += _syllable_words(rng, size - len(words))
        self.words = words
        weights = [1.0 / (rank + 1) ** 1.05 for rank in range(len(words))]
        total = sum(weights)
        acc, self.cum = 0.0, []
        for w in weights:
            acc += w / total
            self.cum.append(acc)

    def sample(self, rng: random.Random, n: int) -> list[str]:
        return rng.choices(self.words, cum_weights=self.cum, k=n)


def paragraph(rng: random.Random, vocab: Vocabulary) -> str:
    words = vocab.sample(rng, rng.randint(50, 110))
    out, i = [], 0
    while i < len(words):
        n = rng.randint(8, 18)
        sentence = words[i : i + n]
        out.append(" ".join(sentence).capitalize() + ".")
        i += n
    return " ".join(out)


def build_plan(target_records: int, versions: int, paragraphs: int, seed: int):
    """The deterministic list of writes: documents with their versions, then
    backdated corrections (branches from a non-head version)."""
    rng = random.Random(seed)
    vocab = Vocabulary(rng)
    # records per document: the first version's paragraphs plus about 1.3
    # changed paragraphs per later version
    per_doc = paragraphs + (versions - 1) * 1.3
    n_docs = max(1, round(target_records / per_doc))
    docs = []
    for d in range(n_docs):
        paras = [paragraph(rng, vocab) for _ in range(paragraphs)]
        eff = date(2015, 1, 1) + timedelta(days=rng.randint(0, 7 * 365))
        vs = [("\n\n".join(paras), eff)]
        for _ in range(versions - 1):
            eff = eff + timedelta(days=rng.randint(60, 540))
            r = rng.random()
            if r < 0.7:
                paras[rng.randrange(len(paras))] = paragraph(rng, vocab)
            elif r < 0.9:
                for i in rng.sample(range(len(paras)), 2):
                    paras[i] = paragraph(rng, vocab)
            else:
                paras.append(paragraph(rng, vocab))
            vs.append(("\n\n".join(paras), eff))
        docs.append((f"doc-{d:06d}", vs))
    corrections = []
    if versions >= 2:
        for d in rng.sample(range(n_docs), max(1, n_docs // 10)):
            k = rng.randrange(versions - 1)  # never the head
            text, eff = docs[d][1][k]
            nxt = docs[d][1][k + 1][1]
            paras = text.split("\n\n")
            paras[rng.randrange(len(paras))] = paragraph(rng, vocab)
            corrections.append((d, k, "\n\n".join(paras), eff + (nxt - eff) // 2))
    queries = []
    for _ in range(4000):
        _, vs = docs[rng.randrange(n_docs)]
        text = rng.choice(vs[rng.randrange(len(vs))][0].split("\n\n"))
        words = text.lower().replace(".", "").split()
        start = rng.randrange(max(1, len(words) - 8))
        q = words[start : start + 8]
        if len(q) > 4:
            q.pop(rng.randrange(len(q)))
        as_of = date(2015, 1, 1) + timedelta(days=rng.randint(0, 12 * 365))
        queries.append((" ".join(q), as_of))
    return docs, corrections, queries


async def apply_plan(ledger, docs, corrections, on_write=None):
    """Write the plan; returns (latencies in seconds, version count, known_at),
    where known_at is a moment after the documents and before the corrections."""
    lat: list[float] = []
    heads: list[list[Any]] = []
    for key, vs in docs:
        t = time.perf_counter()
        doc, v = await ledger.create_document(
            key, key, vs[0][0], effective_from=vs[0][1]
        )
        lat.append(time.perf_counter() - t)
        ids = [v]
        for text, eff in vs[1:]:
            t = time.perf_counter()
            v = await ledger.ingest(doc.id, text, effective_from=eff)
            lat.append(time.perf_counter() - t)
            ids.append(v)
        heads.append([doc, ids])
    known_at = ledger.now()
    for d, k, text, eff in corrections:
        doc, ids = heads[d]
        t = time.perf_counter()
        await ledger.ingest(
            doc.id, text, effective_from=eff, parent=ids[k].id, branch=True
        )
        lat.append(time.perf_counter() - t)
    return lat, len(lat), known_at


# -- measuring --------------------------------------------------------------------


def summary(samples: list[float]) -> dict[str, Any]:
    ms = sorted(s * 1000 for s in samples)
    if not ms:
        return {"n": 0}
    p95 = ms[min(len(ms) - 1, max(0, round(0.95 * len(ms)) - 1))]
    return {
        "n": len(ms),
        "p50_ms": round(statistics.median(ms), 3),
        "p95_ms": round(p95, 3),
        "mean_ms": round(statistics.fmean(ms), 3),
    }


async def timed(
    fn: Callable[[str, date], Awaitable[Any]],
    queries: list[tuple[str, date]],
    warmup: int,
    budget_s: float,
) -> dict[str, Any]:
    for q, d in queries[:warmup]:
        await fn(q, d)
    gc.collect()
    samples: list[float] = []
    started = time.perf_counter()
    for q, d in queries[warmup:]:
        t = time.perf_counter()
        await fn(q, d)
        samples.append(time.perf_counter() - t)
        if time.perf_counter() - started > budget_s:
            break
    return summary(samples)


async def timed_together(
    modes: dict[str, Callable[[str, date], Awaitable[Any]]],
    queries: list[tuple[str, date]],
    warmup: int,
    budget_s: float,
) -> dict[str, dict[str, Any]]:
    """Every mode on each query in turn (rotating the order), so background
    load on the machine falls on all of them alike."""
    names = list(modes)
    for q, d in queries[:warmup]:
        for name in names:
            await modes[name](q, d)
    gc.collect()
    samples: dict[str, list[float]] = {name: [] for name in names}
    started = time.perf_counter()
    for i, (q, d) in enumerate(queries[warmup:]):
        r = i % len(names)
        for name in names[r:] + names[:r]:
            t = time.perf_counter()
            await modes[name](q, d)
            samples[name].append(time.perf_counter() - t)
        if time.perf_counter() - started > budget_s * len(names):
            break
    return {name: summary(s) for name, s in samples.items()}


def peak_rss_mb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # bytes on macOS, kilobytes on Linux
    return round(rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024, 1)


class LookupEmbedder:
    """Vectors computed ahead of time (falls back to hashing on a miss)."""

    def __init__(self, inner, table: dict[str, list[float]]) -> None:
        self.inner, self.table, self.name, self.misses = inner, table, inner.name, 0

    async def embed(self, texts):
        out = []
        for t in texts:
            v = self.table.get(t)
            if v is None:
                self.misses += 1
                v = self.table[t] = (await self.inner.embed([t]))[0]
            out.append(v)
        return out


class TimedSink:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.seconds = 0.0
        self.calls = self.added = self.updated = self.removed = 0

    async def apply(self, change) -> None:
        t = time.perf_counter()
        await self.inner.apply(change)
        self.seconds += time.perf_counter() - t
        self.calls += 1
        self.added += len(change.added)
        self.updated += len(change.updated)
        self.removed += len(change.removed)


class ChromaRetriever:
    """The host's retriever: a plain Chroma query with precomputed vectors."""

    def __init__(self, collection, vectors: dict[str, list[float]]) -> None:
        self.collection, self.vectors = collection, vectors

    async def search(self, query: str, k: int, where: Any = None):
        res = self.collection.query(
            query_embeddings=[self.vectors[query]],
            n_results=k,
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        return [
            {"id": i, "text": t, "score": 1.0 - d, "metadata": m}
            for i, t, m, d in zip(
                res["ids"][0],
                res["documents"][0],
                res["metadatas"][0],
                res["distances"][0],
            )
        ]


def make_collection(path: str):
    import chromadb
    from chromadb.config import Settings

    client = chromadb.PersistentClient(
        path=path, settings=Settings(anonymized_telemetry=False)
    )
    try:
        return client.create_collection(
            "bench",
            embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
        )
    except TypeError:
        return client.create_collection(
            "bench", embedding_function=None, metadata={"hnsw:space": "cosine"}
        )


# -- one size (child process) -------------------------------------------------------


async def run_size(args) -> dict[str, Any]:
    from recensio import HashingEmbedder, Ledger, MemoryStore, to_chroma
    from recensio.adapters.chroma import ChromaSink

    out: dict[str, Any] = {"target_records": args.size}
    t0 = time.perf_counter()
    docs, corrections, queries = build_plan(
        args.size, args.versions, args.paragraphs, args.seed
    )
    out["plan_seconds"] = round(time.perf_counter() - t0, 2)
    out["documents"] = len(docs)
    out["corrections"] = len(corrections)
    say(f"[{args.size}] {len(docs)} documents, {len(corrections)} corrections")

    # 1. ingest into a MemoryStore, no sinks
    ledger = Ledger(MemoryStore())
    t0 = time.perf_counter()
    lat, n_versions, known_at = await apply_plan(ledger, docs, corrections)
    secs = time.perf_counter() - t0
    out["versions"] = n_versions
    out["ingest_memory"] = {
        "seconds": round(secs, 2),
        "versions_per_s": round(n_versions / secs, 1),
        **summary(lat),
        "first_10pct_p50_ms": summary(lat[: max(1, len(lat) // 10)])["p50_ms"],
        "last_10pct_p50_ms": summary(lat[-max(1, len(lat) // 10) :])["p50_ms"],
    }
    say(f"[{args.size}] memory ingest: {out['ingest_memory']}")
    records = await ledger.records()
    out["records"] = len(records)
    out["rss_mb_after_ingest"] = peak_rss_mb()

    # 2. corpus builds: what the first search after a write (or for a new
    # known_at) pays before any query work
    builds = []
    for _ in range(3):
        t = time.perf_counter()
        corpus = await ledger.corpus()
        builds.append(time.perf_counter() - t)
    out["windows"] = len(corpus)
    t = time.perf_counter()
    await ledger.corpus(known_at=known_at - timedelta(microseconds=7))
    cold = time.perf_counter() - t
    out["corpus_build"] = {
        "warm_records_ms": summary(builds)["p50_ms"],
        "cold_ms": round(cold * 1000, 1),
    }
    say(f"[{args.size}] corpus build: {out['corpus_build']}")

    # 3. embeddings, then backfill Chroma through ChromaSink (ledger.replay)
    hashing = HashingEmbedder()
    texts = sorted({r.text for r in records} | {q for q, _ in queries})
    t = time.perf_counter()
    vecs = await hashing.embed(texts)
    emb_secs = time.perf_counter() - t
    table = dict(zip(texts, vecs))
    out["hash_embedding"] = {
        "texts": len(texts),
        "texts_per_s": round(len(texts) / emb_secs, 1),
    }
    chroma_dir = tempfile.mkdtemp(prefix="recensio-perf-")
    try:
        collection = make_collection(chroma_dir)
        embedder = LookupEmbedder(hashing, table)
        sink = TimedSink(ChromaSink(collection, embedder))
        t = time.perf_counter()
        applied = await ledger.replay(sink)
        total = time.perf_counter() - t
        out["chroma_rows"] = collection.count()
        out["sink_chroma"] = {
            "change_sets": applied,
            "records_added": sink.added,
            "records_updated": sink.updated + sink.removed,
            "replay_seconds": round(total, 2),
            "sink_seconds": round(sink.seconds, 2),
            "records_per_s": round(sink.added / sink.seconds, 1),
            "change_sets_per_s": round(sink.calls / sink.seconds, 1),
            "embedding_misses": embedder.misses,
        }
        say(f"[{args.size}] chroma sink: {out['sink_chroma']}")
        out["rss_mb_after_chroma"] = peak_rss_mb()

        # 4. searches
        retriever = ChromaRetriever(collection, table)
        qs = queries[: args.warmup + args.queries]
        k = args.k
        res: dict[str, Any] = {}
        f_cache: dict[date, Any] = {}

        async def where_for(d: date):
            f = f_cache.get(d)
            if f is None:
                f = f_cache[d] = to_chroma(await ledger.filter_for(d))
            return f

        # every option explicit, so a change of defaults keeps the same modes
        post = ledger.wrap(retriever, with_ledger=False, pushdown=False, oversample=4)
        push = ledger.wrap(
            retriever,
            with_ledger=False,
            pushdown=True,
            translate=to_chroma,
            oversample=4,
        )
        fusion = ledger.wrap(retriever, with_ledger=True, pushdown=False, oversample=4)
        deep = k * 4  # what wrap asks the store for (k * oversample)

        async def chroma_where(q, d, n=k):
            return await retriever.search(q, n, where=await where_for(d))

        fast = {
            "chroma.raw": lambda q, d: retriever.search(q, k),
            "chroma.where": chroma_where,
            "chroma.raw@40": lambda q, d: retriever.search(q, deep),
            "chroma.where@40": lambda q, d: chroma_where(q, d, deep),
            "wrap.post_filter": lambda q, d: post.search(q, k, as_of=d),
            "wrap.post_filter+known_at": lambda q, d: post.search(
                q, k, as_of=d, known_at=known_at
            ),
            "wrap.pushdown": lambda q, d: push.search(q, k, as_of=d),
            "wrap.pushdown+known_at": lambda q, d: push.search(
                q, k, as_of=d, known_at=known_at
            ),
            "wrap.fusion": lambda q, d: fusion.search(q, k, as_of=d),
            "wrap.fusion+known_at": lambda q, d: fusion.search(
                q, k, as_of=d, known_at=known_at
            ),
        }
        res.update(await timed_together(fast, qs, args.warmup, args.budget))
        for name in fast:
            say(f"[{args.size}] {name}: {res[name]}")
        slow = {
            "ledger.search": lambda q, d: ledger.search(q, k, as_of=d, track=False),
            "ledger.search+known_at": lambda q, d: ledger.search(
                q, k, as_of=d, known_at=known_at, track=False
            ),
            # everything in force in the year either side of d, by lineage
            "ledger.search_range": lambda q, d: ledger.search_range(
                q, d - timedelta(days=365), d + timedelta(days=365), k
            ),
        }
        for name, fn in slow.items():
            if args.size > args.ledger_search_max:
                res[name] = {"n": 0, "skipped": f"size > {args.ledger_search_max}"}
                continue
            # the first search builds the corpus and its indexes: time it apart
            t = time.perf_counter()
            await fn(*qs[0])
            first = time.perf_counter() - t
            w = max(2, args.warmup // 4)
            res[name] = await timed(fn, qs[1 : 1 + w + args.queries], w, args.budget)
            res[name]["first_ms"] = round(first * 1000, 1)
            say(f"[{args.size}] {name}: {res[name]}")
        out["search"] = res
        out["rss_mb_after_search"] = peak_rss_mb()
    finally:
        shutil.rmtree(chroma_dir, ignore_errors=True)

    # 5. ingest into SQLite (SqlAlchemyStore), no sinks
    ledger = records = corpus = None  # free the in-memory ledger first
    gc.collect()
    if args.size <= args.sqlite_max:
        from recensio.store.sqlalchemy import SqlAlchemyStore

        db_dir = tempfile.mkdtemp(prefix="recensio-perf-db-")
        try:
            store = SqlAlchemyStore(f"sqlite+aiosqlite:///{db_dir}/ledger.db")
            await store.create_all()
            sql_ledger = Ledger(store)
            t0 = time.perf_counter()
            lat, n, _ = await apply_plan(sql_ledger, docs, corrections)
            secs = time.perf_counter() - t0
            out["ingest_sqlite"] = {
                "seconds": round(secs, 2),
                "versions_per_s": round(n / secs, 1),
                **summary(lat),
                "first_10pct_p50_ms": summary(lat[: max(1, len(lat) // 10)])["p50_ms"],
                "last_10pct_p50_ms": summary(lat[-max(1, len(lat) // 10) :])["p50_ms"],
            }
            await store.engine.dispose()
        finally:
            shutil.rmtree(db_dir, ignore_errors=True)
    else:
        out["ingest_sqlite"] = {"skipped": f"size > {args.sqlite_max}"}
    say(f"[{args.size}] sqlite ingest: {out['ingest_sqlite']}")
    out["rss_mb_peak"] = peak_rss_mb()
    return out


# -- machine, merging, report --------------------------------------------------------


def _sh(cmd: list[str]) -> str:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, check=True, cwd=REPO
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def machine() -> dict[str, Any]:
    cpu, ram = platform.processor() or platform.machine(), 0
    if sys.platform == "darwin":
        cpu = _sh(["sysctl", "-n", "machdep.cpu.brand_string"]) or cpu
        ram = int(_sh(["sysctl", "-n", "hw.memsize"]) or 0)
    elif Path("/proc/cpuinfo").exists():
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                ram = int(line.split()[1]) * 1024
    versions = {}
    for pkg in ("recensio", "chromadb", "pydantic", "sqlalchemy", "aiosqlite", "numpy"):
        try:
            versions[pkg] = importlib_metadata.version(pkg)
        except importlib_metadata.PackageNotFoundError:
            versions[pkg] = None
    sha = _sh(["git", "rev-parse", "--short", "HEAD"])
    dirty = bool(_sh(["git", "status", "--porcelain", "--", "src"]))
    return {
        "cpu": cpu,
        "cores": os.cpu_count(),
        "ram_gb": round(ram / 2**30, 1) if ram else None,
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": platform.python_version(),
        "packages": versions,
        "recensio_git": sha + ("-dirty" if dirty else ""),
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS"),
    }


SEARCH_ROWS = [
    ("chroma.raw", "Chroma, no filter"),
    ("chroma.where", "Chroma, `where` date filter"),
    ("chroma.raw@40", "Chroma, no filter, 40 results"),
    ("chroma.where@40", "Chroma, `where` date filter, 40 results"),
    ("wrap.post_filter", "wrap: post-filter"),
    ("wrap.pushdown", "wrap: pushdown"),
    ("wrap.fusion", "wrap: fusion"),
    ("wrap.post_filter+known_at", "wrap: post-filter, + known_at"),
    ("wrap.pushdown+known_at", "wrap: pushdown, + known_at"),
    ("wrap.fusion+known_at", "wrap: fusion, + known_at"),
    ("ledger.search", "Ledger.search"),
    ("ledger.search+known_at", "Ledger.search, + known_at"),
    ("ledger.search_range", "Ledger.search_range, two years"),
]


def _fmt(v: Any, nd: int = 2) -> str:
    if v is None:
        return "–"
    if isinstance(v, float):
        if v >= 100:
            return f"{v:,.0f}"
        return f"{v:.{nd}f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def report(data: dict[str, Any], name: str = "results.json") -> str:
    sizes = sorted(data["sizes"].values(), key=lambda s: s["target_records"])
    m, c = data["machine"], data["config"]
    lines = [
        "# Recensio performance results",
        "",
        f"Generated by `benchmarks/perf/run.py` from `{name}` ({data['generated']}).",
        "",
        f"- Machine: {m['cpu']}, {m['cores']} cores, {m['ram_gb']} GB RAM, {m['os']}",
        f"- Python {m['python']}; "
        + ", ".join(f"{k} {v}" for k, v in m["packages"].items() if v)
        + f"; Recensio at `{m['recensio_git']}`",
        f"- Corpus: seed {c['seed']}, {c['versions']} versions per document, "
        f"{c['paragraphs']} paragraphs of 50 to 110 words, ~10% of documents with a "
        "backdated correction; hashed bag-of-words embeddings (512 dimensions)",
        f"- Search: k={c['k']}, {c['warmup']} warm-up queries, then up to "
        f"{c['queries']} timed queries per row (budget {c['budget']} s a row)",
        "",
        "## Corpus",
        "",
        "| Target | Documents | Versions | Records | Chroma rows "
        "| RSS after ledger ingest (MB) | Peak RSS (MB) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in sizes:
        lines.append(
            f"| {s['target_records']:,} | {s['documents']:,} | {s['versions']:,} "
            f"| {s['records']:,} | {s.get('chroma_rows', 0):,} "
            f"| {_fmt(s['rss_mb_after_ingest'])} | {_fmt(s['rss_mb_peak'])} |"
        )
    lines += [
        "",
        "RSS after ledger ingest: the process with the plan and the in-memory ledger. "
        "Peak RSS adds in-process Chroma and the benchmark's own table of "
        "precomputed vectors (Python lists), so it overstates what Recensio needs.",
    ]
    head = " | ".join(f"{s['records']:,} records" for s in sizes)
    lines += [
        "",
        "## Search latency, median / p95 (ms)",
        "",
        f"| Method | {head} |",
        "|---|" + "---:|" * len(sizes),
    ]
    for key, label in SEARCH_ROWS:
        cells = []
        for s in sizes:
            r = s["search"].get(key, {})
            if not r.get("n"):
                cells.append(r.get("skipped", "–"))
            else:
                cells.append(f"{_fmt(r['p50_ms'])} / {_fmt(r['p95_ms'])}")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Added to a search: median over the raw Chroma query (ms)",
        "",
        f"| Method | {head} |",
        "|---|" + "---:|" * len(sizes),
    ]
    for key, label in SEARCH_ROWS[1:10]:
        cells = []
        for s in sizes:
            r, raw = s["search"].get(key, {}), s["search"]["chroma.raw"]
            cells.append(f"+{r['p50_ms'] - raw['p50_ms']:.2f}" if r.get("n") else "–")
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Ingestion",
        "",
        "| Records | Memory: versions/s | Memory: median / p95 ms | "
        "SQLite: versions/s | SQLite: median / p95 ms | Chroma sink: records/s | "
        "Chroma sink: change sets/s |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in sizes:
        mem, sql, sink = s["ingest_memory"], s["ingest_sqlite"], s["sink_chroma"]
        sql_rate = (
            _fmt(sql.get("versions_per_s")) if "skipped" not in sql else "skipped"
        )
        sql_lat = (
            f"{_fmt(sql['p50_ms'])} / {_fmt(sql['p95_ms'])}"
            if "skipped" not in sql
            else "–"
        )
        lines.append(
            f"| {s['records']:,} | {_fmt(mem['versions_per_s'])} "
            f"| {_fmt(mem['p50_ms'])} / {_fmt(mem['p95_ms'])} | {sql_rate} | {sql_lat} "
            f"| {_fmt(sink['records_per_s'])} | {_fmt(sink['change_sets_per_s'])} |"
        )
    lines += [
        "",
        "## Corpus build",
        "",
        "Every write starts a new epoch and clears the cached records, so the first "
        "search after a write (or with a new `known_at`) pays the cold build; "
        "searches at the same epoch reuse the corpus.",
        "",
        "| Records | Retrieval windows | Rebuild, records cached (ms) "
        "| Cold build: after a write or a new known_at (ms) "
        "| First Ledger.search (ms) |",
        "|---:|---:|---:|---:|---:|",
    ]
    for s in sizes:
        cb = s["corpus_build"]
        first = s["search"].get("ledger.search", {}).get("first_ms")
        lines.append(
            f"| {s['records']:,} | {s['windows']:,} | {_fmt(cb['warm_records_ms'])} "
            f"| {_fmt(cb['cold_ms'])} | {_fmt(first)} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--sizes", type=int, nargs="+", default=[1000, 10000, 100000])
    p.add_argument("--versions", type=int, default=4)
    p.add_argument("--paragraphs", type=int, default=6)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--k", type=int, default=10)
    p.add_argument("--queries", type=int, default=300)
    p.add_argument("--warmup", type=int, default=30)
    p.add_argument("--budget", type=float, default=60.0, help="seconds per search row")
    p.add_argument("--sqlite-max", type=int, default=100000)
    p.add_argument("--ledger-search-max", type=int, default=100000)
    p.add_argument("--out", type=Path, default=RESULTS / "results.json")
    p.add_argument("--report-only", action="store_true")
    p.add_argument("--child", type=int, help=argparse.SUPPRESS)
    p.add_argument("--child-out", type=Path, help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.child is not None:
        args.size = args.child
        result = asyncio.run(run_size(args))
        args.child_out.write_text(json.dumps(result))
        return

    if args.report_only:
        data = json.loads(args.out.read_text())
        args.out.with_suffix(".md").write_text(report(data, args.out.name))
        return

    config = {
        k: getattr(args, k)
        for k in (
            "versions",
            "paragraphs",
            "seed",
            "k",
            "queries",
            "warmup",
            "budget",
            "sqlite_max",
            "ledger_search_max",
        )
    }
    data: dict[str, Any] = {"sizes": {}}
    if args.out.exists():
        data = json.loads(args.out.read_text())
        if data.get("config") != config:
            say("config changed: starting a new results file")
            data = {"sizes": {}}
    for size in args.sizes:
        with tempfile.TemporaryDirectory() as tmp:
            frag = Path(tmp) / "size.json"
            cmd = [
                sys.executable,
                __file__,
                "--child",
                str(size),
                "--child-out",
                str(frag),
            ]
            for k, v in config.items():
                cmd += [f"--{k.replace('_', '-')}", str(v)]
            subprocess.run(cmd, check=True)
            data["sizes"][str(size)] = json.loads(frag.read_text())
        data["config"] = config
        data["machine"] = machine()
        data["generated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        args.out.with_suffix(".md").write_text(report(data, args.out.name))
        say(f"wrote {args.out} and {args.out.with_suffix('.md')}")


if __name__ == "__main__":
    main()
