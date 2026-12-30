"""Evidence bundles: a portable, verifiable record of what an answer relied on.

    hits = await ledger.search("refund window", as_of=case_date)
    bundle = await attest(hits, ledger, subject="case-1042", as_of=case_date,
                          query="refund window", key=signing_key)
    store_somewhere(bundle.to_json())
    ...
    result = await verify_bundle(EvidenceBundle.from_json(raw), ledger, key=signing_key)
    assert result.ok

A bundle holds the exact segments (text and a sha256 of the text), the
document, the version id and number, the validity interval, the `as_of` and
`known_at` used, why each segment was found (and the graph path), and when the
bundle was made. Its canonical JSON (sorted keys, no whitespace, UTF-8) has a
sha256 `digest`; with a caller-provided key it also carries an HMAC-SHA256
`signature` over that digest. No key is ever stored.

Made with a ledger, a bundle also records each segment's version hash and
each document's latest chain event (`recensio.chain`).

`verify_bundle` re-checks the digest and the signature, and, given a ledger,
that every segment's text still matches the stored segment, that the
document still resolves the same way on the bundle's date, that each version
still has the hash the bundle recorded, and that each document's hash chain
still verifies and still contains the event the bundle saw. A verified
bundle then also shows the history it was resolved from was not rewritten
since (history from before the chain is covered once `seal_history` has
hashed it).
"""

import hashlib
import hmac
from datetime import date, datetime
from typing import Any, Literal, Mapping, Sequence

from pydantic import BaseModel, Field

from recensio.chain import canonical
from recensio.chain import head as chain_head
from recensio.chain import sha256_text
from recensio.clock import SYSTEM_CLOCK
from recensio.filters import AsOf
from recensio.ledger import Ledger, NotFound
from recensio.model import Resolution, Version
from recensio.resolve import choose
from recensio.retrieval.hit import Hit

FORMAT = "recensio.evidence/1"
SIGNATURE_ALG = "hmac-sha256"
UNSIGNED = {"digest", "signature", "signature_alg"}


def _key(key: bytes | str) -> bytes:
    return key.encode("utf-8") if isinstance(key, str) else key


class EvidenceSegment(BaseModel):
    document_id: str
    document_key: str = ""
    segment_id: str
    text: str
    content_hash: str = Field(description="sha256 of the text, UTF-8")
    version_id: str
    version_number: int | None = None
    valid_from: date | None = None
    valid_to: date | None = Field(None, description="Exclusive; None while open")
    scope: str | None = None
    why: list[str] = Field(default_factory=list)
    paths: list[tuple[str, str, str]] = Field(default_factory=list)
    score: float | None = None
    duplicates: list[str] = Field(
        default_factory=list,
        description="ids of repeats collapsed into this segment (audit-exact keeps them)",
    )
    version_hash: str | None = Field(
        None, description="The version's chain hash when the bundle was made"
    )


class EvidenceBundle(BaseModel):
    format: str = FORMAT
    kind: Literal["hits", "resolution"]
    subject: str | None = Field(None, description="What the evidence is for")
    query: str | None = None
    as_of: date | dict[str, date] | None = None
    known_at: datetime | None = None
    scope: str | None = None
    created_at: datetime
    segments: list[EvidenceSegment]
    plan: dict[str, Any] | None = Field(
        None,
        description="the search plan (Plan.to_dict()), when the search was planned",
    )
    chain: dict[str, str] = Field(
        default_factory=dict,
        description="document id -> the hash of its latest chain event then",
    )
    digest: str = ""
    signature: str | None = None
    signature_alg: str | None = None

    def payload(self) -> dict[str, Any]:
        """What the digest covers: everything but the digest and signature.

        Fields added after the first format (`plan`, `chain`, a segment's
        `duplicates` and `version_hash`) are left out while empty, so bundles
        made before them still verify."""
        d = self.model_dump(mode="json", exclude=UNSIGNED)
        for name in ("plan", "chain"):
            if not d.get(name):
                d.pop(name, None)
        for seg in d["segments"]:
            for name in ("duplicates", "version_hash"):
                if not seg.get(name):
                    seg.pop(name, None)
        return d

    def compute_digest(self) -> str:
        return hashlib.sha256(canonical(self.payload()).encode("utf-8")).hexdigest()

    def sign(self, key: bytes | str) -> "EvidenceBundle":
        """Set the digest and an HMAC-SHA256 signature over it (in place)."""
        self.digest = self.compute_digest()
        self.signature = hmac.new(
            _key(key), self.digest.encode("ascii"), hashlib.sha256
        ).hexdigest()
        self.signature_alg = SIGNATURE_ALG
        return self

    def to_json(self) -> str:
        """The canonical JSON of the whole bundle, digest and signature included."""
        return canonical(self.model_dump(mode="json"))

    @classmethod
    def from_json(cls, raw: str | bytes) -> "EvidenceBundle":
        return cls.model_validate_json(raw)

    @property
    def documents(self) -> list[str]:
        return list(dict.fromkeys(s.document_id for s in self.segments))


class Verification(BaseModel):
    ok: bool
    digest_ok: bool
    signature_ok: bool | None = Field(
        None, description="None: not signed, or no key to check it with"
    )
    ledger_ok: bool | None = Field(None, description="None: no ledger given")
    problems: list[str] = Field(default_factory=list)


# -- building ---------------------------------------------------------------------


async def _valid_to(ledger: Ledger, version: Version, scope: str | None) -> date | None:
    """The first date after `version.effective_from` on which another version wins."""
    vmap = {v.id: v for v in await ledger.versions(version.document_id, scope)}
    for d in sorted({v.effective_from for v in vmap.values()}):
        if d <= version.effective_from:
            continue
        choice = choose(vmap, d, scope)
        if choice is None or choice.primary.id != version.id:
            return d
    return None


def _from_hit(h: Hit) -> EvidenceSegment:
    return EvidenceSegment(
        document_id=h.document_id,
        document_key=h.document_key,
        segment_id=h.segment_id,
        text=h.text,
        content_hash=sha256_text(h.text),
        version_id=h.version_id,
        version_number=h.version_number,
        valid_from=h.valid_from,
        valid_to=h.valid_to,
        scope=h.scope,
        why=list(h.why),
        paths=[tuple(p) for p in h.paths],
        score=round(float(h.score), 6),
        duplicates=list(h.duplicates),
    )


async def _from_resolution(
    r: Resolution, ledger: Ledger | None
) -> list[EvidenceSegment]:
    valid_to = await _valid_to(ledger, r.version, r.scope) if ledger else None
    return [
        EvidenceSegment(
            document_id=r.document.id,
            document_key=r.document.key,
            segment_id=s.segment_id,
            text=s.text,
            content_hash=sha256_text(s.text),
            version_id=r.version.id,
            version_number=r.version.number,
            valid_from=r.version.effective_from,
            valid_to=valid_to,
            scope=r.scope,
            why=["resolve"],
        )
        for s in r.segments
    ]


async def _chained(
    segments: list[EvidenceSegment], ledger: Ledger
) -> tuple[list[EvidenceSegment], dict[str, str]]:
    """The segments with their versions' hashes, and each document's chain head."""
    hashes: dict[str, str | None] = {}
    for vid in {s.version_id for s in segments}:
        try:
            hashes[vid] = (await ledger.get_version(vid)).hash
        except NotFound:
            hashes[vid] = None
    heads = {}
    for doc_id in dict.fromkeys(s.document_id for s in segments):
        head = chain_head(await ledger._chain_events(doc_id))
        if head is not None:
            heads[doc_id] = head.hash
    out = [
        s.model_copy(update={"version_hash": hashes[s.version_id]}) for s in segments
    ]
    return out, heads


async def attest(
    source: Sequence[Hit] | Resolution,
    ledger: Ledger | None = None,
    *,
    subject: str | None = None,
    query: str | None = None,
    as_of: AsOf = None,
    known_at: datetime | None = None,
    scope: str | None = None,
    key: bytes | str | None = None,
    created_at: datetime | None = None,
    plan: Any = None,
) -> EvidenceBundle:
    """Bundle the segments an answer relied on, with a digest (and a signature).

    `source` is the hits a search returned, or a `Resolution`. A resolution
    carries its own `as_of`, `known_at` and scope; for hits, pass the ones the
    search used. With a ledger, a resolution's `valid_to` is filled in and the
    creation time comes from the ledger's clock. `key` (bytes or str) signs
    the bundle with HMAC-SHA256; it is used once and never stored.

    `plan` (a `Plan` from `ledger.explain(...)`, or its `to_dict()`) records
    how the hits were searched for; it is covered by the digest. Hits from
    an audit-exact search list the repeats they stand for in `duplicates`.
    """
    if plan is not None and not isinstance(plan, Mapping):
        plan = plan.to_dict()
    if plan is not None:
        plan = {k: v for k, v in dict(plan).items() if k != "analysis"}
    if isinstance(source, Resolution):
        kind: Literal["hits", "resolution"] = "resolution"
        segments = await _from_resolution(source, ledger)
        as_of = source.as_of if as_of is None else as_of
        known_at = source.known_at if known_at is None else known_at
        scope = source.scope if scope is None else scope
    else:
        kind = "hits"
        segments = [_from_hit(h) for h in source]
    heads: dict[str, str] = {}
    if ledger is not None:
        segments, heads = await _chained(segments, ledger)
    now = created_at or (ledger.clock() if ledger else SYSTEM_CLOCK.now())
    bundle = EvidenceBundle(
        kind=kind,
        subject=subject,
        query=query,
        as_of=dict(as_of) if isinstance(as_of, Mapping) else as_of,
        known_at=known_at,
        scope=scope,
        created_at=now,
        segments=segments,
        plan=plan,
        chain=heads,
    )
    if key is not None:
        return bundle.sign(key)
    bundle.digest = bundle.compute_digest()
    return bundle


# -- verifying --------------------------------------------------------------------


def _date_for(bundle: EvidenceBundle, seg: EvidenceSegment) -> date | None:
    if isinstance(bundle.as_of, date):
        return bundle.as_of
    if isinstance(bundle.as_of, dict):
        return bundle.as_of.get("*") or seg.valid_from
    return seg.valid_from


async def _ledger_problems(bundle: EvidenceBundle, ledger: Ledger) -> list[str]:
    problems: list[str] = []
    stored = await ledger.store.get_segments({s.segment_id for s in bundle.segments})
    for s in bundle.segments:
        seg = stored.get(s.segment_id)
        if seg is None:
            problems.append(f"segment {s.segment_id[:12]} is no longer stored")
        elif seg.text != s.text or sha256_text(seg.text) != s.content_hash:
            problems.append(f"segment {s.segment_id[:12]} text differs from the store")
        try:
            v = await ledger.get_version(s.version_id)
        except NotFound:
            problems.append(f"version {s.version_id[:12]} is no longer stored")
            continue
        if s.version_hash is not None and v.hash != s.version_hash:
            problems.append(
                f"{s.document_key or s.document_id} v{v.number}'s chain hash "
                "differs from the bundle's: its history was rewritten"
            )
        if v.withdrawn_at is not None:
            problems.append(
                f"{s.document_key or s.document_id} v{v.number} was withdrawn"
                + (f": {v.withdrawn_reason}" if v.withdrawn_reason else "")
            )

    resolved: dict[tuple[str, date | None], Resolution | None] = {}
    for s in bundle.segments:
        on = _date_for(bundle, s)
        key = (s.document_id, on)
        if key not in resolved:
            try:
                resolved[key] = await ledger.resolve(s.document_id, on, bundle.scope)
            except NotFound:
                resolved[key] = None
        r = resolved[key]
        label = s.document_key or s.document_id
        when = on.isoformat() if on else "latest"
        if r is None:
            problems.append(f"{label} no longer resolves on {when}")
            continue
        if bundle.kind == "resolution" and r.version.id != s.version_id:
            problems.append(
                f"{label} on {when} now resolves to v{r.version.number}, "
                f"not v{s.version_number}"
            )
        if s.segment_id not in {x.segment_id for x in r.segments}:
            problems.append(
                f"{label} on {when} no longer has segment {s.segment_id[:12]}"
            )
    problems += await _chain_problems(bundle, ledger)
    if bundle.kind == "resolution":
        for (doc_id, on), r in resolved.items():
            if r is None:
                continue
            want = {s.segment_id for s in bundle.segments if s.document_id == doc_id}
            extra = {x.segment_id for x in r.segments} - want
            if extra:
                problems.append(
                    f"{r.document.key} on {on.isoformat() if on else 'latest'} "
                    f"now has {len(extra)} segment(s) the bundle lacks"
                )
    return list(dict.fromkeys(problems))


async def _chain_problems(bundle: EvidenceBundle, ledger: Ledger) -> list[str]:
    """The chain the bundle saw must still be there, and still verify."""
    problems = []
    for doc_id, head in bundle.chain.items():
        try:
            report = await ledger.verify_chain(doc_id)
        except NotFound:
            problems.append(f"document {doc_id[:12]} is no longer stored")
            continue
        label = report.documents[0].key or doc_id
        problems += [f"{label}: hash chain: {b.detail}" for b in report.breaks]
        if head not in {e.hash for e in await ledger._chain_events(doc_id)}:
            problems.append(
                f"{label}: the event chain the bundle saw is no longer in the ledger"
            )
    return problems


async def verify_bundle(
    bundle: EvidenceBundle | str | bytes,
    ledger: Ledger | None = None,
    key: bytes | str | None = None,
) -> Verification:
    """Re-check a bundle: its digest, its signature (given the key), and, given
    a ledger, that its segments and its resolution still hold."""
    if not isinstance(bundle, EvidenceBundle):
        bundle = EvidenceBundle.from_json(bundle)
    problems: list[str] = []
    digest_ok = hmac.compare_digest(bundle.compute_digest(), bundle.digest)
    if not digest_ok:
        problems.append("digest does not match the content: the bundle was altered")
    hashes_ok = True
    for s in bundle.segments:
        if sha256_text(s.text) != s.content_hash:
            hashes_ok = False
            problems.append(f"segment {s.segment_id[:12]} text does not match its hash")
    signature_ok: bool | None = None
    if key is not None:
        if bundle.signature is None:
            signature_ok = False
            problems.append("a key was given but the bundle is not signed")
        else:
            expected = hmac.new(
                _key(key), bundle.digest.encode("ascii"), hashlib.sha256
            ).hexdigest()
            signature_ok = hmac.compare_digest(expected, bundle.signature)
            if not signature_ok:
                problems.append("signature does not match (wrong key or altered)")
    ledger_ok: bool | None = None
    if ledger is not None:
        found = await _ledger_problems(bundle, ledger)
        ledger_ok = not found
        problems += found
    return Verification(
        ok=digest_ok
        and hashes_ok
        and signature_ok is not False
        and ledger_ok is not False,
        digest_ok=digest_ok,
        signature_ok=signature_ok,
        ledger_ok=ledger_ok,
        problems=problems,
    )


__all__ = [
    "EvidenceBundle",
    "EvidenceSegment",
    "Verification",
    "attest",
    "canonical",
    "sha256_text",
    "verify_bundle",
]
