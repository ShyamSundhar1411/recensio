"""Web, S3 and Notion connectors, the sync route and the sync command, with fakes."""

import importlib.util
import json
from datetime import date, datetime, timezone

import pytest

from recensio import Ledger, MemoryStore
from recensio.connectors import Outcome, Syncer

D = date


def at(y, m, d):
    return datetime(y, m, d, 12, tzinfo=timezone.utc)


async def text_of(ledger, key, as_of=None):
    res = await ledger.resolve(key, as_of=as_of)
    return res.text if res else None


# -- web ---------------------------------------------------------------------------

PAGE = """<html><head><title>Terms</title><style>p {{color: red}}</style>
<script>track({n})</script></head><body><nav>Home | Pricing</nav>
<main><h1>Terms of service</h1><p>Refunds within <b>{days}</b> days.</p>
<ul><li>Keep the receipt.</li><li>Use the form.</li></ul></main>
<footer>(c) Example</footer></body></html>"""


def test_html_text_keeps_the_words_and_drops_the_rest():
    from recensio.connectors.web import html_text

    title, text = html_text(PAGE.format(n=1, days=30))
    assert title == "Terms"
    assert text == (
        "Terms of service\n\nRefunds within 30 days.\n\n"
        "- Keep the receipt.\n\n- Use the form."
    )
    _, everything = html_text(PAGE.format(n=1, days=30), main_only=False)
    assert "Home | Pricing" in everything and "track" not in everything


async def test_web_records_wording_changes_only():
    from recensio.connectors.web import WebConnector

    pages = {"https://x.test/terms": (200, PAGE.format(n=1, days=30))}

    async def fetch(url):
        status, body = pages[url]
        return status, {"Content-Type": "text/html; charset=utf-8"}, body.encode()

    led = Ledger(MemoryStore())
    sync = Syncer(led, WebConnector(list(pages), fetch=fetch))
    r = await sync.sync()
    assert r.counts()["created"] == 1
    doc = await led.get_document("web/https://x.test/terms")
    assert doc.title == "Terms"
    # a new tracking id: same text, nothing recorded
    pages["https://x.test/terms"] = (200, PAGE.format(n=2, days=30))
    r = await sync.sync()
    assert r.counts()["unchanged"] == 1
    pages["https://x.test/terms"] = (200, PAGE.format(n=3, days=14))
    r = await sync.sync()
    assert r.counts()["updated"] == 1
    assert "14 days" in await text_of(led, doc.key)
    # a server error fails this page this time; a 404 retires it
    pages["https://x.test/terms"] = (503, "")
    r = await Syncer(led, WebConnector(list(pages), fetch=fetch, name="web")).sync()
    assert r.counts()["failed"] == 1
    pages["https://x.test/terms"] = (404, "")
    r = await sync.sync()
    assert r.counts()["deleted"] == 1


def test_web_refuses_other_schemes():
    from recensio.connectors.web import WebConnector

    with pytest.raises(ValueError):
        WebConnector(["file:///etc/passwd"])


# -- s3 ----------------------------------------------------------------------------


class Body:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data


class FakeS3:
    """The few boto3 S3 calls the connector makes, over a dict of versions."""

    def __init__(self):
        self.objects: dict[str, list[dict]] = {}  # key -> versions, oldest first
        self.n = 0

    def put(self, key, text, when, effective=None, delete=False):
        self.n += 1
        self.objects.setdefault(key, []).append(
            {
                "Key": key,
                "VersionId": f"v{self.n}",
                "LastModified": when,
                "ETag": f'"e{self.n}"',
                "Size": len(text),
                "data": text.encode(),
                "meta": {"effective-from": effective} if effective else {},
                "deleted": delete,
            }
        )

    def _latest(self):
        return [vs[-1] for vs in self.objects.values() if not vs[-1]["deleted"]]

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None, MaxKeys=1000):
        objs = sorted(
            (o for o in self._latest() if o["Key"].startswith(Prefix)),
            key=lambda o: o["Key"],
        )
        start = int(ContinuationToken or 0)
        page = objs[start : start + 1]  # one per page, to exercise paging
        more = start + 1 < len(objs)
        out = {"Contents": page, "IsTruncated": more}
        if more:
            out["NextContinuationToken"] = str(start + 1)
        return out

    def list_object_versions(self, Bucket, Prefix=""):
        versions, markers = [], []
        for vs in self.objects.values():
            for v in vs:
                (markers if v["deleted"] else versions).append(v)
        return {"Versions": versions, "DeleteMarkers": markers, "IsTruncated": False}

    def get_object(self, Bucket, Key, VersionId=None):
        vs = self.objects[Key]
        v = next(x for x in vs if x["VersionId"] == VersionId) if VersionId else vs[-1]
        return {
            "Body": Body(v["data"]),
            "Metadata": v["meta"],
            "ETag": v["ETag"],
            "ContentLength": len(v["data"]),
        }


async def test_s3_latest_objects():
    from recensio.connectors.s3 import S3Connector

    s3 = FakeS3()
    s3.put("kb/refunds.md", "30 days.", at(2025, 1, 1), effective="2025-02-01")
    s3.put("kb/faq.md", "Ask us.", at(2025, 1, 5))
    s3.put("other/x.md", "elsewhere", at(2025, 1, 5))
    led = Ledger(MemoryStore())
    sync = Syncer(led, S3Connector(s3, "b", prefix="kb/", include=["*.md"]))
    r = await sync.sync()
    assert sorted(i.external_id for i in r.items) == ["faq.md", "refunds.md"]
    v = (await led.versions("s3/refunds.md"))[0]
    assert v.effective_from == D(2025, 2, 1)  # the object's effective-from
    s3.put("kb/refunds.md", "14 days.", at(2025, 3, 1))
    s3.put("kb/faq.md", "", at(2025, 3, 1), delete=True)
    r = await sync.sync()
    assert {i.external_id: i.outcome for i in r.items} == {
        "refunds.md": Outcome.UPDATED,
        "faq.md": Outcome.DELETED,
    }


async def test_s3_versions_replay_the_history():
    from recensio.connectors.s3 import S3Connector

    s3 = FakeS3()
    s3.put("refunds.md", "30 days.", at(2025, 1, 1))
    s3.put("faq.md", "Ask us.", at(2025, 2, 1))
    s3.put("refunds.md", "14 days.", at(2025, 3, 1))
    s3.put("faq.md", "", at(2025, 4, 1), delete=True)
    led = Ledger(MemoryStore())
    sync = Syncer(led, S3Connector(s3, "b", versions=True))
    r = await sync.sync()
    assert [(i.external_id, i.outcome) for i in r.items] == [
        ("refunds.md", "created"),
        ("faq.md", "created"),
        ("refunds.md", "updated"),
        ("faq.md", "deleted"),
    ]
    assert await text_of(led, "s3/refunds.md", D(2025, 2, 15)) == "30 days."
    assert await text_of(led, "s3/faq.md", D(2025, 4, 15)) == ""
    s3.put("refunds.md", "14 days, by post.", at(2025, 5, 1))
    r = await sync.sync(r.cursor)
    assert [(i.external_id, i.outcome) for i in r.items] == [("refunds.md", "updated")]


# -- notion --------------------------------------------------------------------------


def rich(text):
    return [{"plain_text": text}]


class FakeNotion:
    def __init__(self):
        self.pages: dict[str, dict] = {}
        self.blocks: dict[str, list[dict]] = {}
        self.calls: list[str] = []

    def page(self, pid, title, edited, blocks, effective=None, archived=False):
        props = {"Name": {"type": "title", "title": rich(title)}}
        if effective:
            props["Effective"] = {"type": "date", "date": {"start": effective}}
        props["Owner"] = {"type": "select", "select": {"name": "Legal"}}
        self.pages[pid] = {
            "id": pid,
            "last_edited_time": edited,
            "url": f"https://notion.test/{pid}",
            "properties": props,
            "archived": archived,
        }
        self.blocks[pid] = blocks

    async def request(self, method, path, body=None):
        self.calls.append(f"{method} {path}")
        if path.startswith("/databases/"):
            after = (
                (body or {}).get("filter", {}).get("last_edited_time", {}).get("after")
            )
            pages = [
                p
                for p in self.pages.values()
                if not after or p["last_edited_time"] > after
            ]
            return {"results": pages, "has_more": False}
        if path.startswith("/pages/"):
            return self.pages[path.split("/")[2]]
        if path.startswith("/blocks/"):
            bid = path.split("/")[2]
            return {"results": self.blocks.get(bid, []), "has_more": False}
        raise AssertionError(path)


def block(bid, kind, text, children=None, **extra):
    b = {"id": bid, "type": kind, kind: {"rich_text": rich(text), **extra}}
    b["has_children"] = bool(children)
    return b, children or []


def blocks_of(fake, *pairs):
    out = []
    for b, kids in pairs:
        out.append(b)
        if kids:
            fake.blocks[b["id"]] = [k for k, _ in kids]
    return out


async def test_notion_pages_with_blocks_as_keyed_pieces():
    from recensio.connectors.notion import NotionConnector

    fake = FakeNotion()
    fake.page(
        "p1",
        "Refund policy",
        "2025-01-01T00:00:00.000Z",
        blocks_of(
            fake,
            block("b1", "heading_1", "Refunds"),
            block("b2", "paragraph", "Within 30 days."),
            block(
                "b3",
                "toggle",
                "Details",
                [block("b4", "bulleted_list_item", "Keep the receipt.")],
            ),
        ),
        effective="2025-02-01",
    )
    led = Ledger(MemoryStore())
    sync = Syncer(
        led,
        NotionConnector(client=fake, databases=["db"], effective_property="Effective"),
    )
    r = await sync.sync()
    assert r.counts()["created"] == 1 and r.cursor == "2025-01-01T00:00:00.000Z"
    doc = await led.get_document("notion/p1")
    assert doc.title == "Refund policy"
    (v,) = await led.versions(doc.id)
    assert v.effective_from == D(2025, 2, 1)
    assert v.metadata["source"]["metadata"]["properties"]["Owner"] == "Legal"
    assert await text_of(led, doc.key) == (
        "# Refunds\nWithin 30 days.\nDetails\n  - Keep the receipt."
    )

    # one paragraph edited: an edit of the same keyed unit
    fake.blocks["p1"][1] = block("b2", "paragraph", "Within 14 days.")[0]
    fake.pages["p1"]["last_edited_time"] = "2025-03-01T00:00:00.000Z"
    r = await sync.sync(r.cursor)
    assert r.counts()["updated"] == 1
    d = await led.diff(*[x.id for x in await led.versions(doc.id)])
    assert [s.text for s in d.added] == ["Within 14 days."]
    assert [s.text for s in d.removed] == ["Within 30 days."]

    # archived: retired
    fake.pages["p1"]["archived"] = True
    fake.pages["p1"]["last_edited_time"] = "2025-04-01T00:00:00.000Z"
    r = await sync.sync(r.cursor)
    assert r.counts()["deleted"] == 1


def test_notion_never_shows_its_token():
    from recensio.connectors.notion import NotionConnector, NotionHTTP

    c = NotionConnector("secret-token-123", pages=["a" * 32])
    assert "secret-token-123" not in repr(c.client) and "secret" not in repr(
        NotionHTTP("secret")
    )
    assert c.pages == ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]


# -- the sync route and the sync command ---------------------------------------------

needs_fastapi = pytest.mark.skipif(
    importlib.util.find_spec("fastapi") is None, reason="needs fastapi"
)


@needs_fastapi
def test_sync_route_runs_a_sync_and_keeps_the_cursor(tmp_path):
    from fastapi import FastAPI, Header, HTTPException
    from fastapi.testclient import TestClient

    from recensio.connectors import FilesConnector
    from recensio.connectors.router import build_sync_router

    (tmp_path / "a.md").write_text("alpha")
    led = Ledger(MemoryStore())

    def secret(x_secret: str = Header("")):
        if x_secret != "s3cret":
            raise HTTPException(401)

    cursors: dict = {}
    app = FastAPI()
    app.include_router(
        build_sync_router(
            {"docs": Syncer(led, FilesConnector(tmp_path))},
            auth_dependency=secret,
            cursors=cursors,
        )
    )
    client = TestClient(app)
    assert client.post("/sync/docs").status_code == 401
    r = client.post("/sync/docs", headers={"x-secret": "s3cret"})
    assert r.status_code == 200 and r.json()["items"][0]["outcome"] == "created"
    assert "docs" in cursors
    assert client.post("/sync/nope", headers={"x-secret": "s3cret"}).status_code == 404
    assert client.get("/sync", headers={"x-secret": "s3cret"}).json() == {
        "docs": {"connector": "files", "cursor": None}
    }


async def test_sync_command_runs_every_source_and_keeps_cursors(tmp_path, monkeypatch):
    from recensio import sync as cli

    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("alpha")
    (tmp_path / "docs" / "b.txt").write_text("not included")
    (tmp_path / "sync.toml").write_text(
        """
store = "memory"
state = "state.json"

[[source]]
type = "files"
name = "handbook"
path = "docs"
include = ["**/*.md"]

[source.policy]
scope = "team-a"
key_prefix = "kb/"
on_delete = "keep"
"""
    )
    led = Ledger(MemoryStore())
    assert await cli.run(tmp_path / "sync.toml", led)
    doc = await led.get_document("kb/a.md", "team-a")
    assert doc.scope == "team-a"
    assert json.loads((tmp_path / "state.json").read_text()) == {"handbook": None}

    (tmp_path / "bad.toml").write_text('[[source]]\ntype = "ftp"\n')
    with pytest.raises(SystemExit, match="unknown source type"):
        await cli.run(tmp_path / "bad.toml", led)
    (tmp_path / "n.toml").write_text(
        '[[source]]\ntype = "notion"\ntoken_env = "RC_TEST_NO_SUCH_VAR"\n'
    )
    monkeypatch.delenv("RC_TEST_NO_SUCH_VAR", raising=False)
    with pytest.raises(SystemExit, match="is not set"):
        await cli.run(tmp_path / "n.toml", led)


def test_sync_command_intervals():
    from recensio.sync import parse_every

    assert (
        parse_every("30s") == 30
        and parse_every("10m") == 600
        and parse_every("1h") == 3600
    )
    with pytest.raises(Exception):  # noqa: B017
        parse_every("soon")


def test_http_follows_redirects_and_refuses_other_schemes():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from recensio.connectors.http import HTTPFailure, request

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the stdlib's name
            if self.path == "/old":
                self.send_response(301)
                self.send_header("Location", "/new?x=1")
                self.end_headers()
                return
            body = f"at {self.path}".encode()
            self.send_response(200 if self.path.startswith("/new") else 404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, headers, body = request("GET", base + "/old")
        assert (status, body) == (200, b"at /new?x=1")
        assert request("GET", base + "/missing")[0] == 404
        with pytest.raises(HTTPFailure):
            request("GET", base + "/new", max_bytes=3)
        with pytest.raises(HTTPFailure):
            request("GET", base + "/old", redirects=0)
        with pytest.raises(HTTPFailure):
            request("GET", "file:///etc/hosts")
    finally:
        server.shutdown()
