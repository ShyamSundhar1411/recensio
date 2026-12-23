"""Studio's API over the demo ledger: reads, read-only enforcement, hosting hooks."""

import asyncio
import json

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI, Header, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from recensio.studio import build_demo, demo_extractor, mount_studio  # noqa: E402
from recensio.studio.__main__ import check_exposure, parse_args  # noqa: E402

API = "/studio/api"


@pytest.fixture
def ledger():
    return asyncio.run(build_demo())


def client(ledger, **kw) -> tuple[TestClient, object]:
    app = FastAPI()
    settings = mount_studio(app, ledger, **kw)
    return TestClient(app), settings


def doc_versions(c: TestClient, key: str, **params) -> list[dict]:
    r = c.get(f"{API}/documents/{key}", params=params)
    assert r.status_code == 200, r.text
    return r.json()["versions"]


def test_meta_and_overview(ledger):
    c, _ = client(ledger)
    meta = c.get(f"{API}/meta").json()
    assert meta["read_only"] is True and meta["can_write"] is False
    assert meta["store"] == "memory"
    assert "team-b" in meta["scopes"]
    o = c.get(f"{API}/overview").json()
    counts = o["counts"]
    assert counts["documents"] == 6
    assert counts["pins"] == 5 and counts["drafts"] == 1 and counts["withdrawn"] == 1
    assert counts["future"] >= 2
    flagged = {a["document_key"] for a in o["attention"]}
    assert {"refund-policy", "incident-runbook", "travel-policy"} <= flagged
    assert [e["document_key"] for e in o["empty"]] == ["travel-policy"]
    kinds = {e["kind"] for e in o["events"]}
    assert {"publish", "withdraw", "draft"} <= kinds


def test_documents_resolve_and_diff(ledger):
    c, _ = client(ledger)
    docs = c.get(f"{API}/documents", params={"kind": "policy"}).json()
    assert {d["key"] for d in docs} == {"refund-policy", "travel-policy"}
    refunds = next(d for d in docs if d["key"] == "refund-policy")
    assert refunds["future"] and refunds["attention"] and refunds["pins"] == 2
    # Global view hides the team overlay version.
    vs = doc_versions(c, "refund-policy")
    assert [v["number"] for v in vs] == [1, 2, 4]  # v3 is a team overlay
    assert vs[1]["pins"] and vs[2]["future"]
    old = c.get(
        f"{API}/documents/refund-policy/resolve", params={"as_of": "2025-06-01"}
    ).json()["resolution"]
    assert old["version"]["number"] == 1
    window = [s for s in old["segments"] if s["text"].startswith("Refund window")]
    assert window[0]["since_number"] == 1
    later = c.get(
        f"{API}/documents/refund-policy/resolve", params={"as_of": "2026-01-01"}
    ).json()["resolution"]
    window = [s for s in later["segments"] if s["text"].startswith("Refund window")]
    assert window[0]["since_number"] == 2
    assert window[0]["since_effective_from"] == "2025-09-01"
    none = c.get(
        f"{API}/documents/refund-policy/resolve", params={"as_of": "2020-01-01"}
    ).json()
    assert none["resolution"] is None
    d = c.get(f"{API}/diff", params={"from": vs[0]["id"], "to": vs[1]["id"]}).json()
    assert len(d["added"]) == 1 and len(d["removed"]) == 1
    assert len(d["a"]) == len(d["b"]) == 6
    # The reused knowledge router answers reads too.
    kb = c.get(f"{API}/kb/documents/refund-policy/versions")
    assert kb.status_code == 200 and len(kb.json()) == 3


def test_bitemporal_resolution_sees_withdrawn_as_known_before(ledger):
    c, _ = client(ledger)
    vs = doc_versions(c, "pricing")
    withdrawn = next(v for v in vs if v["status"] == "withdrawn")
    now = c.get(
        f"{API}/documents/pricing/resolve", params={"as_of": "2026-06-01"}
    ).json()["resolution"]
    assert now["version"]["number"] == 2
    before = c.get(
        f"{API}/documents/pricing/resolve",
        params={"as_of": "2026-06-01", "known_at": "2026-05-02T00:00:00Z"},
    ).json()["resolution"]
    assert before["version"]["id"] == withdrawn["id"]


def test_search_explains_channels_and_dropped(ledger):
    c, _ = client(ledger)
    r = c.post(
        f"{API}/search",
        json={"query": "refund window", "as_of": "2026-01-01", "k": 5},
    ).json()
    assert r["hits"], r
    top = r["hits"][0]
    assert top["text"].startswith("Refund window: 21 days")
    assert {"rank", "fused_rank", "channels", "why", "valid_from"} <= set(top)
    assert top["channels"]["lexical"]["rank"] >= 1
    reasons = {d["text"]: d["reason"] for d in r["dropped"]}
    assert reasons.get("Refund window: 30 days from delivery.") == "superseded"
    assert reasons.get("Refund window: 14 days from delivery.") == "not_yet_valid"
    ex = r["explain"]
    assert [ch["name"] for ch in ex["channels"]] == [
        "exact",
        "lexical",
        "dense",
        "graph",
    ]
    assert ex["filter"].startswith("(rc_scope eq '__global__' AND")
    assert ex["rounds"] and ex["dropped_by_reason"]["superseded"] >= 1
    lin = c.post(
        f"{API}/search",
        json={"query": "refund window", "as_of": "2026-01-01", "preset": "linear"},
    ).json()
    assert [ch["name"] for ch in lin["explain"]["channels"]] == [
        "exact",
        "lexical",
        "dense",
    ]
    bad = c.post(f"{API}/search", json={"query": "x", "preset": "nope"})
    assert bad.status_code == 422


def test_graph_endpoints(ledger):
    c, _ = client(ledger)
    ov = c.get(f"{API}/graph/overview").json()
    assert ov["edges"] > 0 and "mentions" in ov["relations"]
    found = c.get(f"{API}/graph/search", params={"q": "POL-001"}).json()
    assert found[0]["node"] == "policy:POL-001"
    nb = c.get(
        f"{API}/graph/neighbourhood", params={"node": "clause:C4", "hops": 2}
    ).json()
    ids = {n["id"] for n in nb["nodes"]}
    assert "clause:C4.1" in ids
    assert all({"valid_from", "valid_to", "relation"} <= set(e) for e in nb["edges"])
    path = c.get(
        f"{API}/graph/path",
        params={"src": "policy:POL-002", "dst": "policy:POL-001"},
    ).json()
    assert path["found"] and path["nodes"][0] == "policy:POL-002"


def test_timeline_and_impact(ledger):
    c, _ = client(ledger)
    t = c.get(f"{API}/timeline").json()
    assert any(i["future"] for i in t["items"])
    vs = doc_versions(c, "incident-runbook")
    draft = next(v for v in vs if v["status"] == "draft")
    rep = c.get(
        f"{API}/impact",
        params={
            "document": "incident-runbook",
            "version": draft["id"],
            "q": ["failover timeout"],
        },
    ).json()
    assert rep["version_number"] == 3 and rep["added"] and rep["removed"]
    assert rep["queries"][0]["query"] == "failover timeout"
    assert "summary" in rep


def test_read_only_refuses_writes(ledger):
    c, _ = client(ledger)
    draft = next(
        v for v in doc_versions(c, "incident-runbook") if v["status"] == "draft"
    )
    assert c.post(f"{API}/versions/{draft['id']}/publish").status_code == 403
    w = c.post(f"{API}/versions/{draft['id']}/withdraw", json={"reason": "x"})
    assert w.status_code == 403
    # The reused knowledge router's writes are refused too.
    body = {"key": "x", "title": "X", "effective_from": "2025-01-01", "text": "x"}
    assert c.post(f"{API}/kb/documents", json=body).status_code == 403
    assert c.post(f"{API}/kb/compact").status_code == 403
    assert doc_versions(c, "incident-runbook")[-1]["status"] == "draft"


def test_writes_when_enabled(ledger):
    c, _ = client(ledger, read_only=False)
    assert c.get(f"{API}/meta").json()["can_write"] is True
    draft = next(
        v for v in doc_versions(c, "incident-runbook") if v["status"] == "draft"
    )
    r = c.post(f"{API}/versions/{draft['id']}/publish")
    assert r.status_code == 200 and r.json()["status"] == "published"
    assert c.post(f"{API}/versions/{draft['id']}/publish").status_code == 422
    v1 = doc_versions(c, "api-guide")[0]
    refused = c.post(f"{API}/versions/{v1['id']}/withdraw", json={"reason": "old"})
    assert refused.status_code == 422 and "cascade" in refused.json()["detail"]
    w = c.post(
        f"{API}/versions/{v1['id']}/withdraw", json={"reason": "old", "cascade": True}
    )
    assert w.status_code == 200
    assert [v["status"] for v in w.json()] == ["withdrawn", "withdrawn"]


def test_demo_is_always_read_only(ledger):
    c, _ = client(ledger, read_only=False, demo=True)
    assert c.get(f"{API}/meta").json()["read_only"] is True
    draft = next(
        v for v in doc_versions(c, "incident-runbook") if v["status"] == "draft"
    )
    assert c.post(f"{API}/versions/{draft['id']}/publish").status_code == 403


def test_golden_case_append(ledger, tmp_path):
    c, _ = client(ledger, reports_dir=tmp_path)
    assert c.get(f"{API}/meta").json()["golden"] is True
    body = {
        "query": "refund window",
        "as_of": "2026-01-01",
        "expected": [{"document": "refund-policy", "version": 2}],
        "must_not": [{"text": "30 days from delivery"}],
        "tags": ["lookup"],
    }
    r = c.post(f"{API}/golden", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["file"] == "golden.jsonl"
    c.post(f"{API}/golden", json={**body, "id": "q2"})
    lines = (tmp_path / "golden.jsonl").read_text().splitlines()
    assert len(lines) == 2
    row = json.loads(lines[0])
    assert row["query"] == "refund window" and row["as_of"] == "2026-01-01"
    assert row["expected"] == [{"document": "refund-policy", "version": 2}]
    assert set(row["tags"]) == {"lookup", "studio"}
    assert json.loads(lines[1])["id"] == "q2"
    listed = c.get(f"{API}/golden").json()["queries"]
    assert [x["id"] for x in listed][1] == "q2"
    empty = c.post(f"{API}/golden", json={"query": "x"})
    assert empty.status_code == 422
    try:
        from recensio.eval.golden import load_golden
    except ImportError:
        return
    assert [q.id for q in load_golden(tmp_path / "golden.jsonl")][1] == "q2"


def test_golden_needs_a_reports_folder(ledger):
    c, _ = client(ledger)
    r = c.post(
        f"{API}/golden",
        json={"query": "x", "expected": [{"document": "refund-policy"}]},
    )
    assert r.status_code == 409


def test_reports_listing_is_by_name_only(ledger, tmp_path):
    report = {
        "name": "baseline",
        "created_at": "2026-12-01T00:00:00Z",
        "k": 5,
        "overall": {"n": 2, "recall": 0.5},
        "by_tag": {},
        "queries": [],
    }
    (tmp_path / "baseline.json").write_text(json.dumps(report))
    (tmp_path / "notes.json").write_text("[1, 2]")
    c, _ = client(ledger, reports_dir=tmp_path)
    listed = c.get(f"{API}/reports").json()
    assert [r["name"] for r in listed["reports"]] == ["baseline.json"]
    assert str(tmp_path) not in json.dumps(listed)
    assert c.get(f"{API}/reports/baseline.json").json()["k"] == 5
    assert c.get(f"{API}/reports/..%2Fsecret.json").status_code == 404
    assert c.get(f"{API}/reports/notes.json").status_code == 422


def test_no_paths_or_urls_in_responses(tmp_path):
    from recensio import Ledger
    from recensio.store.sqlalchemy import SqlAlchemyStore

    async def build():
        store = SqlAlchemyStore(f"sqlite+aiosqlite:///{tmp_path}/kb.sqlite")
        await store.create_all()
        return await build_demo(Ledger(store, extractor=demo_extractor()))

    ledger = asyncio.run(build())
    app = FastAPI()
    mount_studio(app, ledger, reports_dir=tmp_path)
    c = TestClient(app)
    for path in ("/meta", "/overview", "/documents", "/reports", "/golden"):
        text = c.get(f"{API}{path}").text
        assert str(tmp_path) not in text and "sqlite+aiosqlite" not in text
    assert c.get(f"{API}/meta").json()["store"] == "sqlite"
    cfg = c.get("/studio/config.json").json()
    assert cfg["apiBase"] == "/studio/api"
    assert "access-control-allow-origin" not in c.get(f"{API}/meta").headers


# -- hosting hooks ------------------------------------------------------------------


def hosted(ledger, read_only=False):
    async def auth(x_user: str | None = Header(None)) -> str:
        if not x_user:
            raise HTTPException(401, "sign in")
        return x_user

    def scope_resolver(principal: str, requested: str | None) -> str | None:
        allowed = {"bea": "team-b"}.get(principal)
        if requested is not None and requested != allowed:
            raise HTTPException(403, "not your scope")
        return allowed

    async def roles(principal: str) -> str:
        return "editor" if principal == "ed" else "viewer"

    return client(
        ledger,
        read_only=read_only,
        auth_dependency=auth,
        scope_resolver=scope_resolver,
        roles=roles,
    )[0]


def test_auth_guards_every_api_route(ledger):
    c = hosted(ledger)
    assert c.get(f"{API}/meta").status_code == 401
    assert c.get(f"{API}/kb/documents").status_code == 401
    assert c.get(f"{API}/meta", headers={"X-User": "val"}).status_code == 200


def test_scope_filtering(ledger):
    c = hosted(ledger)
    bea, val = {"X-User": "bea"}, {"X-User": "val"}
    assert c.get(f"{API}/meta", headers=bea).json()["scopes"] == ["team-b"]
    assert c.get(f"{API}/meta", headers=val).json()["scopes"] == []
    # bea sees her overlay version; val does not.
    nb = c.get(f"{API}/documents/refund-policy", headers=bea).json()["versions"]
    nv = c.get(f"{API}/documents/refund-policy", headers=val).json()["versions"]
    assert len(nb) == 4 and len(nv) == 3
    team = c.get(
        f"{API}/documents/refund-policy/resolve",
        params={"as_of": "2026-01-01"},
        headers=bea,
    ).json()["resolution"]
    assert any("45 days" in s["text"] for s in team["segments"])
    other = c.get(
        f"{API}/documents/refund-policy/resolve",
        params={"as_of": "2026-01-01", "scope": "team-b"},
        headers=val,
    )
    assert other.status_code == 403
    overlay = next(v for v in nb if v["scope"] == "team-b")
    assert c.get(f"{API}/versions/{overlay['id']}/text", headers=val).status_code == 404
    hits = c.post(
        f"{API}/search",
        json={"query": "refund window", "as_of": "2026-01-01", "scope": "team-b"},
        headers=val,
    )
    assert hits.status_code == 403


def test_viewer_denied_a_write(ledger):
    c = hosted(ledger)
    draft = next(
        v
        for v in c.get(
            f"{API}/documents/incident-runbook", headers={"X-User": "val"}
        ).json()["versions"]
        if v["status"] == "draft"
    )
    url = f"{API}/versions/{draft['id']}/publish"
    assert c.get(f"{API}/meta", headers={"X-User": "val"}).json()["can_write"] is False
    assert c.post(url, headers={"X-User": "val"}).status_code == 403
    assert c.post(url, headers={"X-User": "ed"}).status_code == 200


def test_editor_still_denied_when_read_only(ledger):
    c = hosted(ledger, read_only=True)
    draft = next(
        v
        for v in c.get(
            f"{API}/documents/incident-runbook", headers={"X-User": "ed"}
        ).json()["versions"]
        if v["status"] == "draft"
    )
    r = c.post(f"{API}/versions/{draft['id']}/publish", headers={"X-User": "ed"})
    assert r.status_code == 403


def test_cli_refuses_non_loopback_without_read_only_or_auth():
    def problem(*argv):
        return check_exposure(parse_args(["--store", "sqlite:///kb.sqlite", *argv]))

    assert problem() is None
    assert problem("--host", "::1") is None
    assert "refusing" in problem("--host", "0.0.0.0")
    assert problem("--host", "0.0.0.0", "--read-only") is None
    assert problem("--host", "0.0.0.0", "--auth", "m:dep") is None
    assert "contradict" in problem("--host", "0.0.0.0", "--write", "--read-only")
    assert "writes" in problem("--host", "10.0.0.5", "--write")
    assert problem("--host", "10.0.0.5", "--write", "--auth", "m:dep") is None
    demo = check_exposure(parse_args(["--demo", "--host", "0.0.0.0"]))
    assert demo is None
    assert "read-only" in check_exposure(parse_args(["--demo", "--write"]))


def test_console_is_served_with_the_mount_prefix(ledger, tmp_path):
    static = tmp_path / "static"
    (static / "documents").mkdir(parents=True)
    (static / "_next" / "static").mkdir(parents=True)
    (static / "index.html").write_text(
        '<script src="/__recensio_studio__/_next/static/a.js"></script>'
    )
    (static / "documents" / "index.html").write_text("docs")
    (static / "_next" / "static" / "a.js").write_text('p="/__recensio_studio__/"')
    app = FastAPI()
    mount_studio(app, ledger, prefix="/kb-studio", static_dir=static)
    c = TestClient(app)
    home = c.get("/kb-studio/")
    assert home.status_code == 200 and "/kb-studio/_next/static/a.js" in home.text
    assert c.get("/kb-studio/documents/").text == "docs"
    js = c.get("/kb-studio/_next/static/a.js")
    assert js.text == 'p="/kb-studio/"' and "immutable" in js.headers["cache-control"]
    assert c.get("/kb-studio/some/client/route").status_code == 200
    assert c.get("/kb-studio/missing.js").status_code == 404
    assert c.get("/kb-studio/../../etc/passwd").status_code in (404, 200)
    assert "root:" not in c.get("/kb-studio/..%2F..%2Fetc%2Fpasswd").text
    assert c.get("/kb-studio/config.json").json()["apiBase"] == "/kb-studio/api"


def test_audit_lists_pins_grouped_by_ref(ledger):
    c, _ = client(ledger)
    a = c.get(f"{API}/audit").json()
    assert a["total"] == 5 and a["count"] == 5
    stamps = [p["created_at"] for p in a["pins"]]
    assert stamps == sorted(stamps, reverse=True)
    assert a["grouping"] == "ref"
    runs = {g["ref"]: len(g["pins"]) for g in a["groups"]}
    assert runs["run:4821/answer:1"] == 2 and runs["run:5307/answer:2"] == 2
    first = a["pins"][0]
    assert first["ref_parts"] == [
        {"label": "run", "value": "5307"},
        {"label": "answer", "value": "2"},
    ]
    assert first["document"]["key"] and first["version"]["number"]
    # the refund policy's pinned v2 is superseded by now, in force on its own date
    refund = [p for p in a["pins"] if p["document"]["key"] == "refund-policy"]
    assert {p["now"]["status"] for p in refund} == {"in force"}
    later = c.get(f"{API}/audit", params={"as_of": "2027-06-01"}).json()
    assert {
        p["now"]["status"]
        for p in later["pins"]
        if p["document"]["key"] == "refund-policy"
    } == {"superseded"}
    # filters: by document, by free text, by what was known
    one = c.get(f"{API}/audit", params={"document": "pricing"}).json()
    assert one["count"] == 1 and one["pins"][0]["document"]["key"] == "pricing"
    assert c.get(f"{API}/audit", params={"q": "audit-2025"}).json()["count"] == 1
    early = c.get(f"{API}/audit", params={"known_at": "2026-01-01T00:00:00Z"}).json()
    assert early["count"] == 1 and early["hidden_by_known_at"] == 4
    flat = c.get(f"{API}/audit", params={"group": "none"}).json()
    assert flat["grouping"] == "none" and flat["groups"] == []
    assert c.get(f"{API}/audit", params={"document": "nope"}).status_code == 404


def test_meta_range_and_documents_in_force(ledger):
    c, _ = client(ledger)
    r = c.get(f"{API}/meta").json()["range"]
    assert r["earliest"] < r["latest"]
    docs = {
        d["key"]: d
        for d in c.get(f"{API}/documents", params={"as_of": "2025-01-01"}).json()
    }
    assert (
        docs["refund-policy"]["in_force"] is None
        or docs["refund-policy"]["in_force"]["effective_from"] <= "2025-01-01"
    )
    now = {d["key"]: d for d in c.get(f"{API}/documents").json()}
    assert now["refund-policy"]["in_force"]["number"] >= 2


def test_bundled_console_is_served(ledger):
    from recensio.studio import app as studio_app

    static = __import__("pathlib").Path(studio_app.__file__).parent / "static"
    if not (static / "index.html").exists():
        pytest.skip("no bundled console")
    c, _ = client(ledger)
    for page in ("", "documents/", "audit/"):
        r = c.get(f"/studio/{page}")
        assert r.status_code == 200 and "__recensio_studio__" not in r.text
