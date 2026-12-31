import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from recensio import Ledger, Lines, MemoryStore  # noqa: E402
from recensio.fastapi import build_router  # noqa: E402


def make_client(tmp_path):
    ledger = Ledger(MemoryStore(), segmenter=Lines())

    async def tenant(x_tenant: str | None = Header(None)) -> str | None:
        return x_tenant

    async def auth(x_user: str | None = Header(None)):
        if not x_user:
            raise HTTPException(401, "sign in")

    app = FastAPI()
    app.include_router(
        build_router(
            ledger,
            prefix="/kb",
            scope_dependency=tenant,
            auth_dependency=auth,
            archive_path=tmp_path / "archive.jsonl",
        )
    )
    return TestClient(app)


def test_router_round_trip(tmp_path):
    c = make_client(tmp_path)
    w = {"X-User": "ana"}
    body = {
        "key": "terms",
        "title": "Terms",
        "effective_from": "2025-01-01",
        "text": "refund: 30 days\nship: free",
    }
    assert c.post("/kb/documents", json=body).status_code == 401
    v1 = c.post("/kb/documents", json=body, headers=w).json()
    assert v1["number"] == 1
    v2 = c.post(
        "/kb/documents/terms/ingest",
        json={"text": "refund: 14 days\nship: free", "effective_from": "2026-01-01"},
        headers=w,
    ).json()
    assert (v2["number"], v2["added"], v2["removed"]) == (2, 1, 1)
    same = c.post(
        "/kb/documents/terms/ingest",
        json={"text": "refund: 14 days\nship: free"},
        headers=w,
    )
    assert same.json() == {"unchanged": True}
    old = c.get("/kb/documents/terms", params={"as_of": "2025-06-01"}).json()
    assert [s["text"] for s in old["segments"]] == ["refund: 30 days", "ship: free"]
    stale = c.post(
        "/kb/documents/terms/versions",
        json={"parent_version_id": v1["id"], "ops": [{"op": "add", "text": "x"}]},
        headers=w,
    )
    assert stale.status_code == 409
    d = c.get(
        "/kb/documents/terms/diff", params={"from": v1["id"], "to": v2["id"]}
    ).json()
    assert [s["text"] for s in d["added"]] == ["refund: 14 days"]
    hits = c.get("/kb/search", params={"q": "refund", "as_of": "2025-06-01"}).json()
    assert hits[0]["text"] == "refund: 30 days"
    # a tenant's overlay is invisible to others
    seg = old["segments"][1]["segment_id"]
    c.post(
        "/kb/documents/terms/versions",
        json={
            "ops": [{"op": "edit", "segment_id": seg, "text": "ship: 5 EUR"}],
            "effective_from": "2026-02-01",
        },
        headers={**w, "X-Tenant": "acme"},
    )
    acme = c.get("/kb/documents/terms", headers={"X-Tenant": "acme"}).json()
    other = c.get("/kb/documents/terms", headers={"X-Tenant": "globex"}).json()
    assert "ship: 5 EUR" in [s["text"] for s in acme["segments"]]
    assert "ship: 5 EUR" not in [s["text"] for s in other["segments"]]
    assert (
        c.post(
            f"/kb/versions/{v1['id']}/pin", json={"reason": "case 7"}, headers=w
        ).status_code
        == 200
    )
    assert c.get("/kb/stats").json()["pinned"] == 1
    plan = c.post("/kb/compact", headers=w).json()
    assert plan["applied"] is False
    # acme's overlay builds on v2: withdrawing needs cascade
    wd = c.post(f"/kb/versions/{v2['id']}/withdraw", json={"reason": "typo"}, headers=w)
    assert wd.status_code == 422
    wd = c.post(
        f"/kb/versions/{v2['id']}/withdraw",
        json={"reason": "typo", "cascade": True},
        headers=w,
    )
    assert len(wd.json()) == 2


def test_router_expiry(tmp_path):
    c = make_client(tmp_path)
    w = {"X-User": "ana"}
    c.post(
        "/kb/documents",
        json={
            "key": "promo",
            "title": "Promo",
            "effective_from": "2025-03-01",
            "text": "ten percent off",
            "expires_on": "2025-04-01",
            "on_expiry": "none",
        },
        headers=w,
    )
    assert c.get("/kb/documents/promo", params={"as_of": "2025-04-01"}).status_code == (
        404
    )
    v = c.post(
        "/kb/documents/promo/expiry", json={"expires_on": None}, headers=w
    ).json()
    assert (v["expires_on"], v["note"]) == (None, "no expiry")
    again = c.post("/kb/documents/promo/expiry", json={"expires_on": None}, headers=w)
    assert again.json() == {"unchanged": True}
    res = c.get("/kb/documents/promo", params={"as_of": "2025-09-01"}).json()
    assert [s["text"] for s in res["segments"]] == ["ten percent off"]


def test_router_slots(tmp_path):
    c = make_client(tmp_path)
    w = {"X-User": "ana"}
    c.post(
        "/kb/documents",
        json={
            "key": "refunds",
            "title": "Refunds",
            "effective_from": "2025-01-01",
            "text": "Refunds within 30 days.",
            "slots": {
                "refund_window_days": 30,
                "fee": {"value": "4.90", "type": "money", "unit": "EUR"},
            },
        },
        headers=w,
    )
    got = c.get("/kb/documents/refunds/slots").json()
    assert (got["refund_window_days"]["value"], got["fee"]["unit"]) == (30, "EUR")
    v = c.post(
        "/kb/documents/refunds/slots", json={"slots": {"fee": None}}, headers=w
    ).json()
    assert [s["name"] for s in v["slots"]] == ["refund_window_days"]
    bad = c.post(
        "/kb/documents/refunds/slots",
        json={"slots": {"n": {"value": "x", "type": "int"}}},
        headers=w,
    )
    assert bad.status_code in (400, 422)
