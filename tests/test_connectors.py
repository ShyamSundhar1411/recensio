"""Source connectors: the sync engine's rules and the files connector."""

import os
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone

import pytest

from recensio import Ledger, Lines, MemoryStore
from recensio.connectors import (
    EffectiveFrom,
    FilesConnector,
    Listing,
    OnConflict,
    OnDelete,
    Outcome,
    Publish,
    SourceConnector,
    SourceContent,
    SourceItem,
    Syncer,
    SyncPolicy,
)

D = date


def at(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc)


class Fake(SourceConnector):
    """An in-memory source: id -> (text, modified date)."""

    name = "fake"
    backoff = 0.0

    def __init__(self, items=None):
        self.items: dict[str, tuple[str, date]] = dict(items or {})
        self.fetched: list[str] = []
        self.fail: dict[str, Exception] = {}  # id -> raised on every fetch
        self.flaky: dict[str, int] = {}  # id -> failures before success
        self.effective: dict[str, date] = {}  # id -> date the content states

    def put(self, ext, text, on):
        self.items[ext] = (text, on)

    async def _list(self, cursor):
        items = [
            SourceItem(
                ext, f"r{hash(text) & 0xFFFFFFFF:x}", title=ext, modified_at=at(on)
            )
            for ext, (text, on) in sorted(self.items.items())
        ]
        return Listing(items=items)

    async def _fetch(self, item):
        self.fetched.append(item.external_id)
        if item.external_id in self.fail:
            raise self.fail[item.external_id]
        if self.flaky.get(item.external_id):
            self.flaky[item.external_id] -= 1
            raise ConnectionError("try again")
        text, _ = self.items[item.external_id]
        return SourceContent(
            text=text, effective_from=self.effective.get(item.external_id)
        )


def ledger():
    return Ledger(MemoryStore(), segmenter=Lines())


async def text_of(ledger, key, as_of=None, scope=None):
    res = await ledger.resolve(key, as_of=as_of, scope=scope)
    return res.text if res else None


async def test_create_skip_update_and_a_second_sync_writes_nothing():
    led, src = ledger(), Fake({"a": ("one\ntwo", D(2025, 1, 1))})
    sync = Syncer(led, src)
    r = await sync.sync()
    assert r.counts()["created"] == 1 and r.ok
    doc = await led.get_document("fake/a")
    assert doc.title == "a"
    assert doc.metadata["source"] == {"connector": "fake", "external_id": "a"}
    (v1,) = await led.versions(doc.id)
    assert v1.effective_from == D(2025, 1, 1) and v1.source == "fake"

    src.fetched.clear()
    r = await sync.sync()
    assert r.counts()["unchanged"] == 1 and src.fetched == []  # no fetch at all

    src.put("a", "one\nTWO", D(2025, 3, 1))
    r = await sync.sync()
    assert r.counts()["updated"] == 1
    assert await text_of(led, "fake/a") == "one\nTWO"
    assert await text_of(led, "fake/a", as_of=D(2025, 2, 1)) == "one\ntwo"
    assert len(await led.versions(doc.id)) == 2
    assert (await led.verify_chain()).ok


async def test_ledger_edits_survive_a_source_change():
    led, src = ledger(), Fake({"a": ("one\ntwo\nthree", D(2025, 1, 1))})
    sync = Syncer(led, src)
    await sync.sync()
    # someone fixes line one inside the ledger
    await led.ingest("fake/a", "ONE\ntwo\nthree", effective_from=D(2025, 2, 1))
    # the source changes line three
    src.put("a", "one\ntwo\nTHREE", D(2025, 3, 1))
    r = await sync.sync()
    assert r.counts()["updated"] == 1
    assert await text_of(led, "fake/a") == "ONE\ntwo\nTHREE"


@pytest.mark.parametrize(
    "policy, outcome, text",
    [
        (OnConflict.REPORT, Outcome.CONFLICTED, "one\nLEDGER"),
        (OnConflict.LEDGER_WINS, Outcome.UNCHANGED, "one\nLEDGER"),
        (OnConflict.SOURCE_WINS, Outcome.UPDATED, "one\nSOURCE"),
    ],
)
async def test_a_clash_follows_the_conflict_policy(policy, outcome, text):
    led, src = ledger(), Fake({"a": ("one\ntwo", D(2025, 1, 1))})
    sync = Syncer(led, src, SyncPolicy(on_conflict=policy))
    await sync.sync()
    await led.ingest("fake/a", "one\nLEDGER", effective_from=D(2025, 2, 1))
    src.put("a", "one\nSOURCE", D(2025, 3, 1))
    r = await sync.sync()
    (item,) = r.items
    assert item.outcome == outcome
    assert await text_of(led, "fake/a") == text
    assert r.ok == (policy != OnConflict.REPORT)


async def test_a_deleted_item_retires_its_document_and_can_come_back():
    led, src = ledger(), Fake(
        {"a": ("alpha", D(2025, 1, 1)), "b": ("beta", D(2025, 1, 1))}
    )
    clock_day = led.clock.today()
    sync = Syncer(led, src)
    await sync.sync()
    del src.items["b"]
    r = await sync.sync()
    assert r.counts() == {**r.counts(), "deleted": 1, "unchanged": 1}
    # history is kept: before the deletion it still says beta
    assert await text_of(led, "fake/b", as_of=D(2025, 6, 1)) == "beta"
    assert await text_of(led, "fake/b", as_of=clock_day + timedelta(days=1)) == ""
    r = await sync.sync()  # already retired: nothing new
    assert r.counts()["deleted"] == 0 and len(await led.versions("fake/b")) == 2
    src.put("b", "beta again", D(2025, 1, 1))
    r = await sync.sync()
    assert r.counts()["updated"] == 1
    assert await text_of(led, "fake/b") == "beta again"


async def test_withdraw_and_keep_on_delete():
    led, src = ledger(), Fake({"a": ("alpha", D(2025, 1, 1))})
    await Syncer(led, src).sync()
    src.put("a", "alpha 2", D(2025, 2, 1))
    await Syncer(led, src).sync()
    del src.items["a"]
    r = await Syncer(led, src, SyncPolicy(on_delete=OnDelete.KEEP)).sync()
    assert r.counts()["deleted"] == 0 and await text_of(led, "fake/a") == "alpha 2"
    r = await Syncer(led, src, SyncPolicy(on_delete=OnDelete.WITHDRAW)).sync()
    assert r.counts()["deleted"] == 1
    assert await text_of(led, "fake/a") is None  # every synced version withdrawn
    assert all(not v.is_live for v in await led.versions("fake/a"))


async def test_effective_from_policies_and_a_date_before_the_head():
    led, src = ledger(), Fake({"a": ("v1", D(2025, 5, 1))})
    src.effective["a"] = D(2025, 1, 1)
    await Syncer(led, src).sync()  # FIELD: the date the content states
    assert (await led.versions("fake/a"))[0].effective_from == D(2025, 1, 1)

    src.put("a", "v2", D(2025, 6, 1))
    src.effective.clear()
    await Syncer(led, src).sync()  # FIELD without a stated date: modified
    assert (await led.versions("fake/a"))[-1].effective_from == D(2025, 6, 1)

    src.put("a", "v3", D(2025, 2, 1))  # modified date before the head's
    r = await Syncer(led, src, SyncPolicy(EffectiveFrom.SOURCE_MODIFIED)).sync()
    (item,) = r.items
    assert item.outcome == Outcome.UPDATED and "recorded from 2025-06-01" in item.note
    assert (await led.versions("fake/a"))[-1].effective_from == D(2025, 6, 1)

    src.put("a", "v4", D(2025, 7, 1))
    await Syncer(led, src, SyncPolicy(EffectiveFrom.SYNC_DATE)).sync()
    assert (await led.versions("fake/a"))[-1].effective_from == led.clock.today()


async def test_a_failing_item_is_reported_and_the_rest_sync():
    led, src = ledger(), Fake(
        {"a": ("alpha", D(2025, 1, 1)), "b": ("beta", D(2025, 1, 1))}
    )
    src.fail["a"] = ValueError("bad bytes")
    src.flaky["b"] = 2  # two connection errors, then fine: retried
    r = await Syncer(led, src).sync()
    by = {i.external_id: i for i in r.items}
    assert by["a"].outcome == Outcome.FAILED and "bad bytes" in by["a"].error
    assert by["b"].outcome == Outcome.CREATED and not r.ok
    src.fail.clear()
    r = await Syncer(led, src).sync()
    assert {i.external_id: i.outcome for i in r.items} == {
        "a": Outcome.CREATED,
        "b": Outcome.UNCHANGED,
    }


async def test_scope_draft_and_custom_key():
    led, src = ledger(), Fake({"a": ("alpha", D(2025, 1, 1))})
    policy = SyncPolicy(
        scope="team-a", publish=Publish.DRAFT, key=lambda i: f"kb/{i.external_id}"
    )
    r = await Syncer(led, src, policy).sync()
    assert r.items[0].key == "kb/a"
    doc = await led.get_document("kb/a", "team-a")
    assert doc.scope == "team-a"
    (v,) = await led.versions(doc.id, "team-a")
    assert v.is_draft
    with pytest.raises(Exception):  # noqa: B017 - not visible without the scope
        await led.get_document("kb/a")


class Pages(SourceConnector):
    """A history read one revision at a time, with deletions reported."""

    name = "pages"

    def __init__(self, steps):
        self.steps = steps  # [(items {id: (text, date)}, deleted [(id, date)])]

    async def _list(self, cursor):
        i = int(cursor or 0)
        items, deleted = self.steps[i]
        return Listing(
            items=[
                SourceItem(k, f"{k}@{i}", modified_at=at(on))
                for k, (_, on) in items.items()
            ],
            deleted=[SourceItem(k, "", modified_at=at(on)) for k, on in deleted],
            cursor=str(i + 1),
            complete=False,
            more=i + 1 < len(self.steps),
        )

    async def _fetch(self, item):
        k, i = item.external_id, int(item.revision.split("@")[1])
        return SourceContent(text=self.steps[i][0][k][0])


async def test_a_history_in_listings_is_applied_in_order():
    led = ledger()
    src = Pages(
        [
            ({"a": ("a1", D(2025, 1, 1)), "b": ("b1", D(2025, 1, 1))}, []),
            ({"a": ("a2", D(2025, 2, 1))}, []),
            ({}, [("b", D(2025, 3, 1))]),
        ]
    )
    r = await Syncer(led, src).sync()
    assert r.listings == 3 and r.cursor == "3"
    assert [i.outcome for i in r.items] == ["created", "created", "updated", "deleted"]
    assert await text_of(led, "pages/a", as_of=D(2025, 1, 15)) == "a1"
    assert await text_of(led, "pages/a", as_of=D(2025, 2, 15)) == "a2"
    assert await text_of(led, "pages/b", as_of=D(2025, 2, 15)) == "b1"
    assert await text_of(led, "pages/b", as_of=D(2025, 3, 15)) == ""
    # an incremental listing alone never retires what it did not list
    r = await Syncer(led, src).sync(cursor="2")
    assert r.counts()["deleted"] == 0


# -- the files connector ---------------------------------------------------------


def write(path, text, day=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if day is not None:
        t = at(day).timestamp()
        os.utime(path, (t, t))


async def test_files_lists_reads_and_tracks_a_folder(tmp_path):
    write(tmp_path / "policy.md", "Refunds in 30 days.", D(2025, 1, 1))
    write(tmp_path / "team/faq.md", "Ask in the channel.", D(2025, 2, 1))
    write(tmp_path / ".obsidian/config.md", "hidden")
    write(tmp_path / "drafts/wip.md", "not yet")
    write(tmp_path / "notes.txt", "plain")
    src = FilesConnector(tmp_path, include=["**/*.md"], exclude=["drafts/**"])
    listing = await src.list()
    assert [i.external_id for i in listing.items] == ["policy.md", "team/faq.md"]
    assert listing.items[0].title == "policy"
    assert listing.items[0].modified_at.date() == D(2025, 1, 1)

    led = Ledger(MemoryStore())
    sync = Syncer(led, src)
    r = await sync.sync()
    assert r.counts()["created"] == 2
    assert await text_of(led, "files/policy.md") == "Refunds in 30 days."
    assert (await led.versions("files/team/faq.md"))[0].effective_from == D(2025, 2, 1)

    write(tmp_path / "policy.md", "Refunds in 14 days.", D(2025, 6, 1))
    (tmp_path / "team/faq.md").unlink()
    r = await sync.sync()
    assert {i.external_id: i.outcome for i in r.items} == {
        "policy.md": Outcome.UPDATED,
        "team/faq.md": Outcome.DELETED,
    }
    assert await text_of(led, "files/policy.md", as_of=D(2025, 3, 1)) == (
        "Refunds in 30 days."
    )
    assert await text_of(led, "files/policy.md") == "Refunds in 14 days."
    # touched but not changed: same revision, nothing fetched or written
    write(tmp_path / "policy.md", "Refunds in 14 days.", D(2025, 7, 1))
    r = await sync.sync()
    assert r.counts()["unchanged"] == 1 and r.counts()["updated"] == 0


async def test_files_a_file_changed_while_syncing_fails_this_time(tmp_path):
    write(tmp_path / "a.md", "one")
    src = FilesConnector(tmp_path)
    listing = await src.list()
    write(tmp_path / "a.md", "two")
    with pytest.raises(Exception, match="a.md"):
        await src.fetch(listing.items[0])


async def test_files_ping_and_health(tmp_path):
    assert await FilesConnector(tmp_path).health()
    assert not await FilesConnector(tmp_path / "missing").health()


# -- the git connector -----------------------------------------------------------

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="needs git")


def git(repo, *args, when=None):
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Ada",
        "GIT_AUTHOR_EMAIL": "ada@example.com",
        "GIT_COMMITTER_NAME": "Ada",
        "GIT_COMMITTER_EMAIL": "ada@example.com",
    }
    if when is not None:
        stamp = at(when).isoformat()
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = stamp
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, check=True, capture_output=True
    ).stdout.decode()


def commit(repo, message, when, files=(), delete=()):
    for name, text in files:
        write(repo / name, text)
        git(repo, "add", name)
    for name in delete:
        git(repo, "rm", "-q", name)
    git(repo, "commit", "-q", "-m", message, when=when)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    commit(r, "Add the refund policy", D(2025, 1, 1), [("docs/refunds.md", "30 days.")])
    commit(
        r,
        "Add the FAQ\n\nWith the first questions.",
        D(2025, 2, 1),
        [("docs/faq.md", "Ask us."), ("src/app.py", "print(1)")],
    )
    commit(r, "Shorter refund window", D(2025, 3, 1), [("docs/refunds.md", "14 days.")])
    commit(r, "Drop the FAQ", D(2025, 4, 1), delete=["docs/faq.md"])
    return r


@needs_git
async def test_git_replays_the_history_commit_by_commit(repo):
    from recensio.connectors.git import GitConnector

    led = ledger()
    sync = Syncer(led, GitConnector(repo, include=["docs/**/*.md"]))
    r = await sync.sync()
    assert r.ok and r.listings == 4
    assert [(i.external_id, i.outcome) for i in r.items] == [
        ("docs/refunds.md", "created"),
        ("docs/faq.md", "created"),
        ("docs/refunds.md", "updated"),
        ("docs/faq.md", "deleted"),
    ]
    assert r.cursor == git(repo, "rev-parse", "HEAD").strip()
    assert await text_of(led, "git/docs/refunds.md", as_of=D(2025, 2, 15)) == "30 days."
    assert await text_of(led, "git/docs/refunds.md", as_of=D(2025, 3, 15)) == "14 days."
    assert await text_of(led, "git/docs/faq.md", as_of=D(2025, 3, 15)) == "Ask us."
    assert await text_of(led, "git/docs/faq.md", as_of=D(2025, 4, 15)) == ""
    v = (await led.versions("git/docs/refunds.md"))[-1]
    assert (v.author, v.note, v.effective_from) == (
        "Ada",
        "Shorter refund window",
        D(2025, 3, 1),
    )
    src = v.metadata["source"]
    assert src["metadata"]["commit"] == git(repo, "rev-parse", "HEAD~1").strip()
    assert "ada@example.com" not in str(v.metadata)
    assert (await led.verify_chain()).ok

    # nothing new: nothing written; a new commit: only it is read
    r = await sync.sync(r.cursor)
    assert r.items == [] and r.listings == 1
    commit(
        repo,
        "Refunds by post",
        D(2025, 5, 1),
        [("docs/refunds.md", "14 days, by post.")],
    )
    r = await sync.sync(r.cursor)
    assert [(i.external_id, i.outcome) for i in r.items] == [
        ("docs/refunds.md", "updated")
    ]


@needs_git
async def test_git_bisect_names_the_commit(repo):
    from recensio.connectors.git import GitConnector

    led = ledger()
    await Syncer(led, GitConnector(repo, include=["docs/**"])).sync()
    result = await led.bisect(
        lambda res: "30 days" in res.text, document="git/docs/refunds.md"
    )
    (after,) = result.flip.versions_after
    assert (after.author, after.note) == ("Ada", "Shorter refund window")


@needs_git
async def test_git_refuses_option_like_input_and_reports_failures(repo, tmp_path):
    from recensio.connectors.git import GitConnector, GitError

    with pytest.raises(ValueError):
        GitConnector(repo, ref="--output=/tmp/x")
    src = GitConnector(repo)
    with pytest.raises(ValueError):
        await src.list("--all")
    with pytest.raises(GitError):
        await src.list("0" * 40)  # not on the history
    assert not await GitConnector(tmp_path / "nope").health()
    assert not await GitConnector(repo, git="no-such-git").health()


async def test_a_retired_document_stays_empty_past_an_expiry_it_inherited():
    led, src = ledger(), Fake({"promo": ("ten percent off", D(2025, 1, 1))})
    sync = Syncer(led, src)
    await sync.sync()
    today = led.clock.today()
    ends = today + timedelta(days=30)
    await led.set_expiry("fake/promo", ends)
    del src.items["promo"]
    await sync.sync()
    head = await led.head("fake/promo")
    assert (head.expires_on, head.on_expiry) == (ends, "none")
    for on in (today + timedelta(days=1), ends, ends + timedelta(days=90)):
        assert await text_of(led, "fake/promo", as_of=on) in ("", None)
