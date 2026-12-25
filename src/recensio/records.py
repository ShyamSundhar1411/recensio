"""Records: a segment over one validity interval, the unit indexes store.

The same segment can be in force over several separate intervals (removed,
then restored), and per scope. Each (document, scope, segment, interval
start) is one record. Its flat metadata is the schema any vector index or
search engine can hold; see the README, "Metadata schema":

    rc_doc            document id
    rc_doc_key        document key
    rc_segment        segment id (content hash)
    rc_scope          "__global__" or the scope that sees it
    rc_valid_from     int YYYYMMDD, inclusive
    rc_valid_to       int YYYYMMDD, exclusive; 99991231 while open
    rc_version        id of the version in force at rc_valid_from
    rc_version_number its number

A record cut into retrieval windows (see `recensio.segment.Windows`) also
carries:

    rc_window_of      id of the whole record
    rc_start, rc_end  character offsets of the window in the segment's text

Dates are integers so every backend can range-filter them, and an open
interval is a far-future sentinel because several backends cannot filter on
null.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Mapping

GLOBAL_TAG = "__global__"
OPEN_END = 99991231
PREFIX = "rc_"


def date_int(d: date | None, default: int = 0) -> int:
    return d.year * 10000 + d.month * 100 + d.day if d else default


def int_date(n: int | None) -> date | None:
    if not n or n >= OPEN_END:
        return None
    return date(n // 10000, n // 100 % 100, n % 100)


def scope_tag(scope: str | None) -> str:
    return scope if scope is not None else GLOBAL_TAG


def record_id(
    document_id: str, scope: str | None, segment_id: str, valid_from: date | None
) -> str:
    return f"{document_id}:{scope_tag(scope)}:{segment_id}:{date_int(valid_from)}"


@dataclass(frozen=True)
class Record:
    """A retrievable unit with a validity interval and a scope.

    Built by the ledger from its versions, or directly by a host for any
    corpus that has validity (worked examples, FAQs...).
    """

    id: str
    text: str
    scope: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    document_id: str = ""
    document_key: str = ""
    segment_id: str = ""
    version_id: str = ""
    version_number: int | None = None
    order_key: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    start: int = 0
    end: int | None = None  # None: to the end of the text
    window_of: str = ""  # id of the whole record this window was cut from

    def flat(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            k: v
            for k, v in self.metadata.items()
            if isinstance(v, (str, int, float, bool))
        }
        out.update(
            {
                "rc_doc": self.document_id,
                "rc_doc_key": self.document_key,
                "rc_segment": self.segment_id,
                "rc_scope": scope_tag(self.scope),
                "rc_valid_from": date_int(self.valid_from),
                "rc_valid_to": date_int(self.valid_to, OPEN_END),
                "rc_version": self.version_id,
                "rc_version_number": self.version_number or 0,
            }
        )
        if self.window_of:
            out.update(
                {
                    "rc_window_of": self.window_of,
                    "rc_start": self.start,
                    "rc_end": self.span[1],
                }
            )
        return out

    @property
    def span(self) -> tuple[int, int]:
        """Character offsets of this text in the segment's text."""
        return self.start, self.end if self.end is not None else len(self.text)

    def window(self, start: int, end: int) -> "Record":
        """The window `text[start:end]` of this (whole) record."""
        return replace(
            self,
            id=f"{self.id}@{start}",
            text=self.text[start:end],
            start=start,
            end=end,
            window_of=self.id,
        )

    def with_valid_to(self, valid_to: date | None) -> "Record":
        return replace(self, valid_to=valid_to)

    @classmethod
    def from_flat(cls, id: str, text: str, md: Mapping[str, Any]) -> "Record":
        scope = md.get("rc_scope", GLOBAL_TAG)
        valid_from = int_date(md.get("rc_valid_from"))
        valid_to = int_date(md.get("rc_valid_to"))
        if md.get("rc_valid_to") == 0:
            # closed to nothing (a withdrawn or rewritten interval, as
            # `ChromaSink` keeps it): an empty interval, never in force
            valid_to = valid_from or date.min
        return cls(
            id=id,
            text=text,
            scope=None if scope == GLOBAL_TAG else scope,
            valid_from=valid_from,
            valid_to=valid_to,
            document_id=md.get("rc_doc", ""),
            document_key=md.get("rc_doc_key", ""),
            segment_id=md.get("rc_segment", ""),
            version_id=md.get("rc_version", ""),
            version_number=md.get("rc_version_number") or None,
            metadata={k: v for k, v in md.items() if not k.startswith(PREFIX)},
            start=int(md.get("rc_start") or 0),
            end=md.get("rc_end"),
            window_of=md.get("rc_window_of", ""),
        )
