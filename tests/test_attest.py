import json
from datetime import date, datetime, timezone

from recensio import Ledger, Lines, MemoryStore
from recensio.attest import (
    EvidenceBundle,
    attest,
    canonical,
    sha256_text,
    verify_bundle,
)

D = date
WHEN = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)


async def contract_ledger():
    ledger = Ledger(MemoryStore(), segmenter=Lines())
    doc, v1 = await ledger.create_document(
        "contract",
        "Service contract",
        "Notice period is 30 days.\nInvoices are due in 14 days.",
        effective_from=D(2025, 1, 1),
    )
    v2 = await ledger.ingest(
        doc.id,
        "Notice period is 60 days.\nInvoices are due in 14 days.",
        effective_from=D(2025, 6, 1),
    )
    return ledger, doc, v1, v2


async def bundle_for(ledger, **kw):
    hits = await ledger.search("notice period", k=2, as_of=D(2025, 7, 1))
    return await attest(
        hits,
        ledger,
        subject="case-1",
        query="notice period",
        as_of=D(2025, 7, 1),
        created_at=WHEN,
        **kw,
    )


async def test_digest_is_stable_and_canonical():
    ledger, _, _, v2 = await contract_ledger()
    a = await bundle_for(ledger)
    b = await bundle_for(ledger)
    assert a.digest == b.digest and len(a.digest) == 64
    seg = next(s for s in a.segments if "60 days" in s.text)
    assert seg.version_id == v2.id and seg.version_number == 2
    assert seg.valid_from == D(2025, 6, 1) and seg.valid_to is None
    assert seg.content_hash == sha256_text(seg.text) and seg.why
    assert a.as_of == D(2025, 7, 1) and a.created_at == WHEN

    raw = a.to_json()
    assert raw == canonical(json.loads(raw))  # sorted keys, no whitespace
    again = EvidenceBundle.from_json(raw)
    assert again.compute_digest() == a.digest
    assert again.to_json() == raw
    assert (await verify_bundle(raw)).ok


async def test_tampered_segment_fails_verify():
    ledger, _, _, _ = await contract_ledger()
    bundle = await bundle_for(ledger)
    data = json.loads(bundle.to_json())
    data["segments"][0]["text"] = data["segments"][0]["text"].replace("60", "90")
    result = await verify_bundle(json.dumps(data))
    assert not result.ok and not result.digest_ok
    assert any("hash" in p for p in result.problems)

    # re-hashing and re-digesting hides it from a bundle-only check, but not
    # from the ledger, which still has the original text
    forged = EvidenceBundle.model_validate(data)
    forged.segments[0].content_hash = sha256_text(forged.segments[0].text)
    forged.digest = forged.compute_digest()
    assert (await verify_bundle(forged)).ok
    checked = await verify_bundle(forged, ledger)
    assert not checked.ok and checked.ledger_ok is False


async def test_hmac_round_trip():
    ledger, _, _, _ = await contract_ledger()
    bundle = await bundle_for(ledger, key=b"caller-secret")
    assert bundle.signature and bundle.signature_alg == "hmac-sha256"
    raw = bundle.to_json()
    good = await verify_bundle(raw, key=b"caller-secret")
    assert good.ok and good.signature_ok is True
    assert (await verify_bundle(raw, key="caller-secret")).signature_ok is True
    bad = await verify_bundle(raw, key=b"wrong")
    assert not bad.ok and bad.signature_ok is False
    unchecked = await verify_bundle(raw)
    assert unchecked.ok and unchecked.signature_ok is None
    unsigned = await bundle_for(ledger)
    assert unsigned.signature is None
    assert (await verify_bundle(unsigned, key=b"caller-secret")).signature_ok is False
    # the signature covers the digest: changing the subject breaks both
    data = json.loads(raw)
    data["subject"] = "case-2"
    moved = await verify_bundle(json.dumps(data), key=b"caller-secret")
    assert not moved.digest_ok and not moved.ok


async def test_ledger_verify_detects_a_withdrawn_version():
    ledger, _, _, v2 = await contract_ledger()
    bundle = await bundle_for(ledger)
    first = await verify_bundle(bundle, ledger)
    assert first.ok and first.ledger_ok is True
    await ledger.withdraw(v2.id, "signed in error")
    after = await verify_bundle(bundle, ledger)
    assert not after.ok and after.digest_ok and after.ledger_ok is False
    assert any("withdrawn" in p and "signed in error" in p for p in after.problems)
    assert any("no longer has segment" in p for p in after.problems)


async def test_resolution_bundle():
    ledger, doc, v1, v2 = await contract_ledger()
    r = await ledger.resolve(doc.id, D(2025, 3, 1))
    bundle = await attest(r, ledger, subject="case-0", created_at=WHEN)
    assert bundle.kind == "resolution" and bundle.as_of == D(2025, 3, 1)
    assert {s.version_number for s in bundle.segments} == {1}
    assert {s.valid_to for s in bundle.segments} == {D(2025, 6, 1)}
    assert (await verify_bundle(bundle, ledger)).ok
    # a backdated correction changes what that date resolves to
    await ledger.ingest(
        doc.id,
        "Notice period is 45 days.\nInvoices are due in 14 days.",
        effective_from=D(2025, 2, 1),
        parent=v1.id,
        branch=True,
    )
    changed = await verify_bundle(bundle, ledger)
    assert not changed.ok and any("now resolves to v3" in p for p in changed.problems)


async def test_a_bundle_records_the_plan_and_collapsed_copies():
    ledger, doc, _, _ = await contract_ledger()
    await ledger.create_document(
        "copy",
        "Copy",
        "Notice period is 60 days.\nInvoices are due in 14 days.",
        effective_from=D(2025, 6, 1),
    )
    opts = {"k": 2, "as_of": D(2025, 7, 1), "optimizer": "audit-exact"}
    hits = await ledger.search("notice period", **opts)
    plan = await ledger.explain("notice period", **opts)
    bundle = await attest(
        hits, ledger, query="notice period", as_of=D(2025, 7, 1), plan=plan, key="k"
    )
    assert bundle.plan["optimizer"] == "audit-exact"
    assert bundle.plan["fingerprint"] == plan.fingerprint
    top = next(s for s in bundle.segments if "60 days" in s.text)
    assert top.duplicates  # the copy is collapsed, and listed
    assert (await verify_bundle(bundle.to_json(), ledger, key="k")).ok
    tampered = json.loads(bundle.to_json())
    tampered["plan"]["optimizer"] = "fast"
    assert not (await verify_bundle(json.dumps(tampered), key="k")).ok


async def test_bundles_made_before_plans_still_verify():
    ledger, _, _, _ = await contract_ledger()
    bundle = await bundle_for(ledger)
    old = json.loads(bundle.to_json())  # as the first format wrote it
    old.pop("plan")
    for seg in old["segments"]:
        seg.pop("duplicates")
    raw = canonical(old)
    assert EvidenceBundle.from_json(raw).compute_digest() == bundle.digest
    assert (await verify_bundle(raw)).ok


async def test_a_bundle_carries_the_chain_and_catches_rewritten_history():
    ledger, doc, v1, v2 = await contract_ledger()
    bundle = await bundle_for(ledger)
    assert bundle.chain and set(bundle.chain) == {doc.id}
    assert {s.version_hash for s in bundle.segments} == {v2.hash}
    assert (await verify_bundle(bundle.to_json(), ledger)).ok

    # rewrite the version the answer came from, keeping its hash
    stored = await ledger.store.get_version(v2.id)
    await ledger.store.update_version(stored.model_copy(update={"note": "rewritten"}))
    check = await verify_bundle(bundle.to_json(), ledger)
    assert not check.ok
    assert any("hash chain" in p for p in check.problems)

    # or re-seal it with a new hash
    await ledger.store.update_version(stored.model_copy(update={"hash": "0" * 64}))
    check = await verify_bundle(bundle.to_json(), ledger)
    assert any("history was rewritten" in p for p in check.problems)


async def test_bundles_without_the_chain_keep_the_first_format():
    ledger, _, _, _ = await contract_ledger()
    hits = await ledger.search("notice period", k=2, as_of=D(2025, 7, 1))
    bundle = await attest(hits, subject="case-1", created_at=WHEN)
    payload = bundle.payload()
    assert "chain" not in payload
    assert all("version_hash" not in s for s in payload["segments"])
    assert (await verify_bundle(bundle.to_json())).ok
