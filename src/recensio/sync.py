"""Sync sources into a ledger from the command line.

    python -m recensio.sync --config sync.toml --once
    python -m recensio.sync --config sync.toml --every 10m

The config (TOML) names the store, the state file and each source:

    store = "sqlite:///kb.sqlite"        # or "memory"; prefix = "rc_"
    state = "sync-state.json"            # cursors, next to the config

    [[source]]
    type = "files"                       # files, git, web, s3, notion
    name = "handbook"
    path = "handbook/"
    include = ["**/*.md"]

    [[source]]
    type = "notion"
    token_env = "NOTION_TOKEN"           # the variable that holds the token
    databases = ["<database id>"]
    effective_property = "Effective"

    [source.policy]                      # any source can have one
    scope = "team-a"
    on_delete = "retire"                 # retire, withdraw, keep
    on_conflict = "report"               # report, source_wins, ledger_wins
    effective_from = "field"             # field, source_modified, sync_date
    publish = "auto"                     # auto, draft
    key_prefix = "kb/"                   # keys are <key_prefix><external id>

Credentials are read only from the environment variables the config names,
and never written anywhere. `s3` needs boto3 installed (its `client` table
is passed to `boto3.client("s3", ...)`). The cursors are kept in the state
file after each source's sync, so a stopped run resumes where it was. With
`--once`, the exit status is 1 when any item failed or conflicted.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any, Callable

from recensio.cli import add_log_args, say, setup_logging
from recensio.connectors import (
    EffectiveFrom,
    FilesConnector,
    OnConflict,
    OnDelete,
    Publish,
    SourceConnector,
    Syncer,
    SyncPolicy,
)

__all__ = ["build_connector", "build_policy", "load_config", "main", "run"]


def _need(conf: dict[str, Any], key: str, kind: str) -> Any:
    if key not in conf:
        raise SystemExit(f"a {kind} source needs `{key}`")
    return conf[key]


def _globs(conf: dict[str, Any]) -> dict[str, Any]:
    return {k: conf[k] for k in ("include", "exclude") if k in conf}


def build_connector(conf: dict[str, Any], base: Path) -> SourceConnector:
    """A connector from one `[[source]]` table."""
    kind = conf.get("type")
    name = conf.get("name", kind)
    if kind == "files":
        path = base / _need(conf, "path", kind)
        return FilesConnector(path, name=name, **_globs(conf))
    if kind == "git":
        from recensio.connectors.git import GitConnector

        repo = base / _need(conf, "path", kind)
        return GitConnector(
            repo, ref=conf.get("ref", "HEAD"), name=name, **_globs(conf)
        )
    if kind == "web":
        from recensio.connectors.web import WebConnector

        return WebConnector(
            _need(conf, "urls", kind), name=name, main_only=conf.get("main_only", True)
        )
    if kind == "s3":
        from recensio.connectors.s3 import S3Connector

        try:
            import boto3
        except ImportError as e:
            raise SystemExit("an s3 source needs boto3: pip install boto3") from e
        client = boto3.client("s3", **conf.get("client", {}))
        return S3Connector(
            client,
            _need(conf, "bucket", kind),
            prefix=conf.get("prefix", ""),
            versions=conf.get("versions", False),
            name=name,
            **_globs(conf),
        )
    if kind == "notion":
        from recensio.connectors.notion import NotionConnector

        var = _need(conf, "token_env", kind)
        token = os.environ.get(var)
        if not token:
            raise SystemExit(f"the notion source {name!r}: ${var} is not set")
        return NotionConnector(
            token,
            pages=conf.get("pages", []),
            databases=conf.get("databases", []),
            effective_property=conf.get("effective_property"),
            name=name,
        )
    raise SystemExit(f"unknown source type {kind!r}: files, git, web, s3 or notion")


def build_policy(conf: dict[str, Any]) -> SyncPolicy:
    p = conf.get("policy", {})
    key: Callable | None = None
    if "key_prefix" in p:
        prefix = p["key_prefix"]
        key = lambda item: prefix + item.external_id  # noqa: E731
    try:
        return SyncPolicy(
            effective_from=EffectiveFrom(p.get("effective_from", "field")),
            on_delete=OnDelete(p.get("on_delete", "retire")),
            on_conflict=OnConflict(p.get("on_conflict", "report")),
            publish=Publish(p.get("publish", "auto")),
            scope=p.get("scope"),
            key=key,
            kind=p.get("kind", "document"),
            author=p.get("author", "sync"),
        )
    except ValueError as e:
        raise SystemExit(f"source {conf.get('name', conf.get('type'))!r}: {e}") from e


def load_config(path: Path) -> dict[str, Any]:
    with open(path, "rb") as f:
        conf = tomllib.load(f)
    if not conf.get("source"):
        raise SystemExit(f"{path}: no [[source]] tables")
    names = [s.get("name", s.get("type")) for s in conf["source"]]
    if len(set(names)) != len(names):
        raise SystemExit(f"{path}: two sources share a name; give each a `name`")
    return conf


def _load_state(path: Path) -> dict[str, str | None]:
    return json.loads(path.read_text()) if path.exists() else {}


def _save_state(path: Path, state: dict[str, str | None]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(path)


async def run(config: Path, ledger: Any = None) -> bool:
    """Sync every source once. True when nothing failed or conflicted."""
    conf = load_config(config)
    base = config.parent
    if ledger is None:
        from recensio.mcp.__main__ import open_ledger

        ledger = await open_ledger(
            conf.get("store", "memory"), conf.get("prefix", "rc_")
        )
    state_path = base / conf.get("state", "sync-state.json")
    state = _load_state(state_path)
    ok = True
    for source in conf["source"]:
        connector = build_connector(source, base)
        syncer = Syncer(ledger, connector, build_policy(source))
        async with connector:
            report = await syncer.sync(state.get(connector.name))
        state[connector.name] = report.cursor
        _save_state(state_path, state)
        say(report.summary())
        for item in report.items:
            if item.error:
                say(f"  {item.outcome.value}: {item.key}: {item.error}")
        ok = ok and report.ok
    return ok


def parse_every(text: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smh])", text.strip())
    if not m:
        raise argparse.ArgumentTypeError("an interval such as 30s, 10m or 1h")
    return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="python -m recensio.sync", description=__doc__.split("\n\n")[0]
    )
    p.add_argument("--config", required=True, type=Path, help="the sync TOML file")
    when = p.add_mutually_exclusive_group()
    when.add_argument(
        "--once", action="store_true", help="sync once and exit (default)"
    )
    when.add_argument(
        "--every", type=parse_every, help="sync again after this long: 30s, 10m, 1h"
    )
    add_log_args(p)
    args = p.parse_args(argv)
    setup_logging(args.log_level)

    async def loop() -> bool:
        from recensio.mcp.__main__ import open_ledger

        conf = load_config(args.config)
        ledger = await open_ledger(
            conf.get("store", "memory"), conf.get("prefix", "rc_")
        )
        while True:
            ok = await run(args.config, ledger)
            if not args.every:
                return ok
            await asyncio.sleep(args.every)

    try:
        ok = asyncio.run(loop())
    except KeyboardInterrupt:
        ok = True
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
