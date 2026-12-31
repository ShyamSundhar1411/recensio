"""slot_vs_dense: questions about an exact value, answered from slots and from text.

    uv run --all-extras --with sentence-transformers python benchmarks/slots/run.py
    uv run --all-extras python benchmarks/slots/run.py --embedder hashing

A seeded set of plan policies (one document per plan), each with five facts
in similar sentences: a refund window and an exchange window in days, a
standard and an express shipping fee in EUR, and a device limit. Each plan
is revised a few times; a revision changes one or two facts from its own
effective date. Questions ask for one fact of one plan on one date, and the
true answer comes from the generator, not from the ledger.

Every system answers with Recensio's point-in-time search, so superseded
versions are already filtered out; what is measured is whether the answer is
the exact value asked for. Systems:

- dense: the dense channel alone; the answer is the number in the top passage.
- hybrid: exact, BM25, dense and graph channels fused (the default pipeline).
- dense + slots, hybrid + slots: the same, with slot answers on
  (`search(slots=True)`); the answer is the top hit's slot value, or the
  number in its passage when no slot answered.
- get_slot: `ledger.get_slot(plan, slot, as_of=date)`, told the plan and the
  slot: a check that the stored values are right.

Each fact is asked with phrasings in the slot lexicon and with phrasings
that are not, reported apart: a phrasing the lexicon does not know falls
back to text search.

Embeddings: BAAI/bge-small-en-v1.5 through sentence-transformers (default),
or Recensio's HashingEmbedder with `--embedder hashing`. Results go to
`results/results.json` and `results/results.md`.
"""

import argparse
import asyncio
import json
import platform
import random
import re
import statistics
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from importlib import metadata as importlib_metadata
from pathlib import Path

from recensio import (
    CachedEmbedder,
    Dense,
    HashingEmbedder,
    Ledger,
    Lines,
    MemoryStore,
    Pipeline,
    RegexSlotExtractor,
    SlotPattern,
    hybrid_graph,
)
from recensio.adapters._base import FunctionEmbedder

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

PLANS = [
    "Aurora",
    "Boreal",
    "Cirrus",
    "Delta",
    "Ember",
    "Fjord",
    "Garnet",
    "Harbor",
    "Indigo",
    "Juniper",
    "Kestrel",
    "Lagoon",
    "Meridian",
    "Nimbus",
    "Onyx",
    "Prairie",
    "Quartz",
    "Raven",
    "Sierra",
    "Tundra",
    "Umber",
    "Vertex",
    "Willow",
    "Xenon",
    "Yarrow",
    "Zephyr",
    "Atlas",
    "Beacon",
    "Cobalt",
    "Dune",
    "Echo",
    "Falcon",
    "Glacier",
    "Hollow",
    "Iris",
    "Jasper",
    "Kelp",
    "Lumen",
    "Mesa",
    "Nova",
]

FACTS = {
    # name: (sentence, slot type, unit, values)
    "refund_window_days": (
        "On the {p} plan, refunds are accepted within {v} days of delivery.",
        "duration",
        None,
        [14, 21, 30, 45, 60, 90],
    ),
    "exchange_window_days": (
        "On the {p} plan, exchanges are accepted within {v} days of delivery.",
        "duration",
        None,
        [14, 21, 30, 45, 60, 90],
    ),
    "shipping_fee": (
        "Standard shipping on the {p} plan costs {v} EUR.",
        "money",
        "EUR",
        ["3.90", "4.50", "4.90", "5.00", "5.90"],
    ),
    "express_fee": (
        "Express shipping on the {p} plan costs {v} EUR.",
        "money",
        "EUR",
        ["9.90", "12.00", "14.50", "15.00"],
    ),
    "max_devices": (
        "The {p} plan can be used on up to {v} devices at once.",
        "int",
        None,
        [1, 2, 3, 5, 10],
    ),
}
FILLER = "Support for the {p} plan is available by email on working days."

# phrasings the lexicon knows (by slot name or the phrases below) ...
KNOWN = {
    "refund_window_days": [
        "What is the refund window on the {p} plan?",
        "How long is the return period for {p}?",
    ],
    "exchange_window_days": [
        "What is the exchange window on the {p} plan?",
        "How long do I have to exchange an item on {p}?",
    ],
    "shipping_fee": [
        "What is the shipping fee for {p}?",
        "How much is standard shipping on the {p} plan?",
    ],
    "express_fee": [
        "What is the express fee for {p}?",
        "What does express shipping cost on the {p} plan?",
    ],
    "max_devices": [
        "How many devices can I use on the {p} plan?",
        "What is the device limit on {p}?",
    ],
}
# ... and phrasings it does not
UNKNOWN = {
    "refund_window_days": ["Within how many days are refunds accepted on {p}?"],
    "exchange_window_days": ["Within how many days are exchanges accepted on {p}?"],
    "shipping_fee": ["What do I pay for regular delivery on {p}?"],
    "express_fee": ["What do I pay for fast delivery on {p}?"],
    "max_devices": ["What is the maximum number of devices for {p}?"],
}
LEXICON = {
    "return period": "refund_window_days",
    "exchange an item": "exchange_window_days",
    "standard shipping": "shipping_fee",
    "express shipping": "express_fee",
    "how many devices": "max_devices",
    "device limit": "max_devices",
}
EXTRACTOR = {
    "refund_window_days": SlotPattern(
        r"refunds are accepted within (\d+) days", "duration"
    ),
    "exchange_window_days": SlotPattern(
        r"exchanges are accepted within (\d+) days", "duration"
    ),
    "shipping_fee": SlotPattern(
        r"Standard shipping .* costs (\d+\.\d+) EUR", "money", "EUR"
    ),
    "express_fee": SlotPattern(
        r"Express shipping .* costs (\d+\.\d+) EUR", "money", "EUR"
    ),
    "max_devices": SlotPattern(r"up to (\d+) devices", "int"),
}
START, END = date(2024, 1, 1), date(2025, 12, 31)
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def say(*parts) -> None:
    sys.stderr.write(" ".join(str(p) for p in parts) + "\n")
    sys.stderr.flush()


# -- corpus and questions -----------------------------------------------------------


def histories(rng: random.Random, plans: int, revisions: int) -> dict[str, list]:
    """plan -> [(effective_from, {fact: value})], oldest first."""
    out = {}
    for p in PLANS[:plans]:
        on = START + timedelta(days=rng.randrange(0, 60))
        facts = {}
        for name, (_, _, _, values) in FACTS.items():
            facts[name] = rng.choice(values)
        while facts["exchange_window_days"] == facts["refund_window_days"]:
            facts["exchange_window_days"] = rng.choice(FACTS["exchange_window_days"][3])
        hist = [(on, dict(facts))]
        for _ in range(revisions - 1):
            on = on + timedelta(days=rng.randrange(30, 150))
            if on > END:
                break
            facts = dict(facts)
            for name in rng.sample(list(FACTS), rng.choice((1, 2))):
                choices = [v for v in FACTS[name][3] if v != facts[name]]
                if name == "refund_window_days":
                    choices = [v for v in choices if v != facts["exchange_window_days"]]
                if name == "exchange_window_days":
                    choices = [v for v in choices if v != facts["refund_window_days"]]
                facts[name] = rng.choice(choices)
            hist.append((on, facts))
        out[p] = hist
    return out


def text(plan: str, facts: dict) -> str:
    lines = [FACTS[n][0].format(p=plan, v=v) for n, v in facts.items()]
    return "\n".join(lines + [FILLER.format(p=plan)])


def truth(hist: list, on: date, name: str):
    current = None
    for eff, facts in hist:
        if eff <= on:
            current = facts[name]
    return current


def questions(rng: random.Random, hists: dict, dates: int) -> list[dict]:
    out = []
    for plan, hist in hists.items():
        first = hist[0][0]
        for _ in range(dates):
            on = first + timedelta(days=rng.randrange(0, (END - first).days + 1))
            for name in FACTS:
                for known, pool in ((True, KNOWN), (False, UNKNOWN)):
                    out.append(
                        {
                            "plan": plan,
                            "on": on,
                            "slot": name,
                            "known": known,
                            "q": rng.choice(pool[name]).format(p=plan),
                            "truth": truth(hist, on, name),
                        }
                    )
    return out


# -- answering ------------------------------------------------------------------------


def same(answer, expected) -> bool:
    return answer is not None and Decimal(str(answer)) == Decimal(str(expected))


def number_in(passage: str | None):
    if not passage:
        return None
    m = NUMBER.search(passage)
    return m.group(0) if m else None


def embedder(kind: str):
    if kind == "hashing":
        return HashingEmbedder(), "HashingEmbedder (512 dimensions)"
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer("BAAI/bge-small-en-v1.5")

    def fn(texts):
        return model.encode(texts, normalize_embeddings=True).tolist()

    return FunctionEmbedder(fn, name="bge-small-en-v1.5"), "BAAI/bge-small-en-v1.5"


async def run(args) -> dict:
    rng = random.Random(args.seed)
    hists = histories(rng, args.plans, args.revisions)
    qs = questions(rng, hists, args.dates)
    emb, emb_name = embedder(args.embedder)
    emb = CachedEmbedder(emb)
    ledger = Ledger(
        MemoryStore(),
        segmenter=Lines(),
        slot_extractor=RegexSlotExtractor(EXTRACTOR),
        slot_lexicon=LEXICON,
    )
    for plan, hist in hists.items():
        key = plan.lower()
        (on, facts), *rest = hist
        doc, _ = await ledger.create_document(
            key, plan, text(plan, facts), effective_from=on
        )
        for on, facts in rest:
            await ledger.ingest(doc.id, text(plan, facts), effective_from=on)
    say(
        f"{len(hists)} plans, {sum(len(h) for h in hists.values())} versions, {len(qs)} questions"
    )

    dense = Pipeline([Dense(emb)])
    hybrid = hybrid_graph(embedder=emb)
    # embed every passage and question once, before timing
    await emb.embed([q["q"] for q in qs])
    await ledger.search("warm up", 1, pipeline=hybrid, track=False)

    async def by_search(q, pipe, slots):
        hits = await ledger.search(
            q["q"], 1, as_of=q["on"], pipeline=pipe, slots=slots, track=False
        )
        if not hits:
            return None, None
        top = hits[0]
        if top.slot is not None:
            return top.slot.value, top.document_key
        return number_in(top.text), top.document_key

    async def by_get_slot(q):
        slot = await ledger.get_slot(q["plan"].lower(), q["slot"], as_of=q["on"])
        return (slot.value if slot else None), q["plan"].lower()

    systems = {
        "dense": lambda q: by_search(q, dense, False),
        "hybrid": lambda q: by_search(q, hybrid, False),
        "dense + slots": lambda q: by_search(q, dense, True),
        "hybrid + slots": lambda q: by_search(q, hybrid, True),
        "get_slot": by_get_slot,
    }
    out = {}
    for name, answer in systems.items():
        rows, times = [], []
        for q in qs:
            t = time.perf_counter()
            got, doc = await answer(q)
            times.append((time.perf_counter() - t) * 1000)
            rows.append(
                {
                    "known": q["known"],
                    "exact": same(got, q["truth"]),
                    "drift": got is not None and not same(got, q["truth"]),
                    "other_plan": doc is not None and doc != q["plan"].lower(),
                }
            )
        out[name] = {
            group: summarise([r for r in rows if keep(r)])
            for group, keep in (
                ("all", lambda r: True),
                ("lexicon", lambda r: r["known"]),
                ("not_in_lexicon", lambda r: not r["known"]),
            )
        }
        out[name]["p50_ms"] = round(statistics.median(times), 3)
        say(
            f"{name:14s} exact {out[name]['all']['exact']:.1%}  p50 {out[name]['p50_ms']} ms"
        )
    return {
        "config": {
            "seed": args.seed,
            "plans": len(hists),
            "versions": sum(len(h) for h in hists.values()),
            "questions": len(qs),
            "embedder": emb_name,
            "recensio": importlib_metadata.version("recensio"),
            "python": platform.python_version(),
            "machine": f"{platform.system()} {platform.machine()}",
        },
        "systems": out,
    }


def summarise(rows: list[dict]) -> dict:
    n = len(rows)
    return {
        "n": n,
        "exact": round(sum(r["exact"] for r in rows) / n, 4),
        "drift": round(sum(r["drift"] for r in rows) / n, 4),
        "other_plan": round(sum(r["other_plan"] for r in rows) / n, 4),
    }


def markdown(res: dict) -> str:
    c = res["config"]
    lines = [
        "# slot_vs_dense",
        "",
        f"{c['questions']} questions over {c['plans']} plans ({c['versions']} versions),"
        f" seed {c['seed']}, embedder {c['embedder']}, recensio {c['recensio']},"
        f" Python {c['python']}, {c['machine']}.",
        "",
        "Exact: the answer is the true value. Drift: a number that is not it."
        " Other plan: the answer came from another plan's document.",
        "",
        "| System | Exact | Drift | Other plan | Exact, lexicon phrasing |"
        " Exact, other phrasing | p50 ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, s in res["systems"].items():
        lines.append(
            f"| {name} | {s['all']['exact']:.1%} | {s['all']['drift']:.1%} |"
            f" {s['all']['other_plan']:.1%} | {s['lexicon']['exact']:.1%} |"
            f" {s['not_in_lexicon']['exact']:.1%} | {s['p50_ms']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--plans", type=int, default=40)
    ap.add_argument("--revisions", type=int, default=5)
    ap.add_argument("--dates", type=int, default=3, help="dates asked per plan")
    ap.add_argument("--embedder", choices=("bge", "hashing"), default="bge")
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args()
    res = asyncio.run(run(args))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    (out / "results.md").write_text(markdown(res))
    say(f"wrote {out / 'results.md'}")


if __name__ == "__main__":
    main()
