"""An S3 bucket (or any S3-compatible store) as a source.

    S3Connector(boto3.client("s3"), "my-bucket", prefix="policies/")

Recensio does not depend on boto3: pass any client with the S3 methods
used here (`list_objects_v2`, `list_object_versions`, `get_object`), sync
like boto3's or async like aioboto3's. Credentials stay in your client.

Two modes:

- Latest (default): each object under `prefix` is an item, its ETag the
  revision and its LastModified the modified date. Every listing is
  complete, so an object that is gone was deleted.
- `versions=True` (a versioned bucket): the first sync replays every
  object's versions oldest first, one listing per version, delete markers
  as deletions; the cursor is the last version applied, and the next sync
  lists only versions after it.

An object's user metadata key `effective-from` (YYYY-MM-DD), when set, is
the date its content takes effect (`EffectiveFrom.FIELD`, the default).
Objects must hold text (`encoding`, UTF-8 by default).
"""

import asyncio
import inspect
from datetime import date, datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Sequence

from recensio.connectors.base import Listing, SourceConnector, SourceContent, SourceItem
from recensio.connectors.paths import selected

__all__ = ["S3Connector"]

EFFECTIVE_KEY = "effective-from"


class S3Connector(SourceConnector):
    system = "s3"

    def __init__(
        self,
        client: Any,
        bucket: str,
        *,
        prefix: str = "",
        include: Sequence[str] = ("**/*",),
        exclude: Sequence[str] = (),
        versions: bool = False,
        name: str = "s3",
        encoding: str = "utf-8",
        max_bytes: int = 20_000_000,
    ) -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = prefix
        self.include = list(include)
        self.exclude = list(exclude)
        self.versions = versions
        self.name = name
        self.encoding = encoding
        self.max_bytes = max_bytes
        self._history: list[tuple[str, dict[str, Any]]] | None = None

    def retryable(self, exc: BaseException) -> bool:
        code = _status(exc)
        return (
            code == 429
            or (code is not None and code >= 500)
            or (super().retryable(exc))
        )

    async def ping(self) -> None:
        await self._call("list_objects_v2", Bucket=self.bucket, MaxKeys=1)

    def _rel(self, key: str) -> str:
        return key[len(self.prefix) :] if key.startswith(self.prefix) else key

    def _wanted(self, key: str) -> bool:
        return not key.endswith("/") and selected(
            self._rel(key), self.include, self.exclude
        )

    # -- listings -----------------------------------------------------------------

    async def _list(self, cursor: str | None) -> Listing:
        if self.versions:
            return await self._list_version(cursor)
        items = []
        token = None
        while True:
            kw: dict[str, Any] = {"Bucket": self.bucket, "Prefix": self.prefix}
            if token:
                kw["ContinuationToken"] = token
            page = await self._call("list_objects_v2", **kw)
            for obj in page.get("Contents", []):
                if self._wanted(obj["Key"]):
                    items.append(self._item(obj, obj["ETag"].strip('"')))
            token = page.get("NextContinuationToken")
            if not page.get("IsTruncated") or not token:
                break
        return Listing(items=items, complete=True)

    async def _list_version(self, cursor: str | None) -> Listing:
        history = await self._all_versions() if cursor is None else self._history
        if history is None:  # a new process resuming from a cursor
            history = await self._all_versions()
        ids = [vid for vid, _ in history]
        start = 0
        if cursor is not None:
            if cursor not in ids:
                raise ValueError(f"unknown version cursor: {cursor!r}")
            start = ids.index(cursor) + 1
            if start >= len(ids):  # caught up: look again for newer versions
                history = await self._all_versions()
                ids = [vid for vid, _ in history]
                start = ids.index(cursor) + 1 if cursor in ids else len(ids)
        if start >= len(ids):
            return Listing(items=[], cursor=cursor, complete=False)
        vid, obj = history[start]
        listing = Listing(
            items=[], cursor=vid, complete=False, more=start + 1 < len(ids)
        )
        if obj.get("_deleted"):
            listing.deleted.append(self._item(obj, ""))
        else:
            listing.items.append(self._item(obj, vid))
        return listing

    async def _all_versions(self) -> list[tuple[str, dict[str, Any]]]:
        """Every version and delete marker under the prefix, oldest first."""
        found: list[dict[str, Any]] = []
        kw: dict[str, Any] = {"Bucket": self.bucket, "Prefix": self.prefix}
        while True:
            page = await self._call("list_object_versions", **kw)
            found += page.get("Versions", [])
            found += [{**m, "_deleted": True} for m in page.get("DeleteMarkers", [])]
            if not page.get("IsTruncated"):
                break
            kw["KeyMarker"] = page.get("NextKeyMarker")
            kw["VersionIdMarker"] = page.get("NextVersionIdMarker")
        found = [o for o in found if self._wanted(o["Key"])]
        found.sort(key=lambda o: (o["LastModified"], o["Key"], o["VersionId"]))
        self._history = [(f"{o['Key']}@{o['VersionId']}", o) for o in found]
        return self._history

    def _item(self, obj: dict[str, Any], revision: str) -> SourceItem:
        key = obj["Key"]
        modified = obj.get("LastModified")
        if isinstance(modified, datetime) and modified.tzinfo is None:
            modified = modified.replace(tzinfo=timezone.utc)
        meta = {"key": key, "size": obj.get("Size")}
        if obj.get("VersionId"):
            meta["version_id"] = obj["VersionId"]
        return SourceItem(
            external_id=self._rel(key),
            revision=revision,
            title=PurePosixPath(key).stem,
            modified_at=modified if isinstance(modified, datetime) else None,
            metadata=meta,
        )

    # -- content ------------------------------------------------------------------

    async def _fetch(self, item: SourceItem) -> SourceContent:
        kw: dict[str, Any] = {"Bucket": self.bucket, "Key": item.metadata["key"]}
        if self.versions and item.metadata.get("version_id"):
            kw["VersionId"] = item.metadata["version_id"]
        obj = await self._call("get_object", **kw)
        size = obj.get("ContentLength")
        if size is not None and size > self.max_bytes:
            raise ValueError(f"{item.external_id}: over {self.max_bytes} bytes")
        data = await _read(obj["Body"])
        effective = None
        stated = (obj.get("Metadata") or {}).get(EFFECTIVE_KEY)
        if stated:
            effective = date.fromisoformat(stated)
        return SourceContent(
            text=data.decode(self.encoding),
            effective_from=effective,
            metadata={"etag": str(obj.get("ETag", "")).strip('"')},
        )

    async def _call(self, method: str, **kw: Any) -> Any:
        fn = getattr(self.client, method)
        if inspect.iscoroutinefunction(fn):
            return await fn(**kw)
        out = await asyncio.to_thread(fn, **kw)
        return await out if inspect.isawaitable(out) else out


async def _read(body: Any) -> bytes:
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    read = body.read
    if inspect.iscoroutinefunction(read):
        return await read()
    out = await asyncio.to_thread(read)
    return await out if inspect.isawaitable(out) else out


def _status(exc: BaseException) -> int | None:
    """The HTTP status of a botocore ClientError, without importing botocore."""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        return int(code) if code is not None else None
    return None
