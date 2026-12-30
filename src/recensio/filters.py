"""Point-in-time filters as a small, backend-neutral AST, and translators.

`point_in_time(as_of, scope)` says "records in force on this date for this
scope". Evaluate it in Python (`matches`), or translate it for the index you
already run: Chroma `where`, a SQL WHERE fragment (pgvector or any table with
the rc_* columns), an Elasticsearch / OpenSearch bool query, or a Qdrant
filter. The fields are the record metadata documented in `recensio.records`.

`as_of` may be one date, or a mapping from a *basis* to a date when different
records are governed by different dates of the same case (a contract's
signing date for some clauses, its renewal date for others). Records carry
their basis in a metadata field (`basis_field`); "*" is the fallback date.
"""

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Literal, Mapping, Union

from recensio.records import GLOBAL_TAG, date_int

CmpOp = Literal["eq", "ne", "lt", "lte", "gt", "gte", "in", "nin"]
AsOf = Union[date, Mapping[str, date], None]


@dataclass(frozen=True)
class Cmp:
    field: str
    op: CmpOp
    value: Any


@dataclass(frozen=True)
class And:
    items: tuple["Filter", ...]


@dataclass(frozen=True)
class Or:
    items: tuple["Filter", ...]


Filter = Union[Cmp, And, Or]


def all_of(*items: Filter | None) -> Filter | None:
    kept = tuple(i for i in items if i is not None)
    return None if not kept else kept[0] if len(kept) == 1 else And(kept)


def any_of(*items: Filter) -> Filter:
    return items[0] if len(items) == 1 else Or(tuple(items))


def _valid_on(d: date) -> Filter:
    n = date_int(d)
    return And((Cmp("rc_valid_from", "lte", n), Cmp("rc_valid_to", "gt", n)))


def date_clause(as_of: AsOf, basis_field: str = "basis") -> Filter | None:
    if as_of is None:
        return None
    if isinstance(as_of, date):
        return _valid_on(as_of)
    named = {b: d for b, d in as_of.items() if b != "*"}
    clauses: list[Filter] = [
        And((Cmp(basis_field, "eq", b), _valid_on(d))) for b, d in named.items()
    ]
    if "*" in as_of:
        clauses.append(
            all_of(Cmp(basis_field, "nin", list(named)), _valid_on(as_of["*"]))
            if named
            else _valid_on(as_of["*"])
        )
    return any_of(*clauses) if clauses else None


def scope_clause(scope: str | None, overlaid: Iterable[str] = ()) -> Filter:
    """Global records, plus the scope's own; minus global records of documents
    the scope overlays (its own records already combine both)."""
    if scope is None:
        return Cmp("rc_scope", "eq", GLOBAL_TAG)
    overlaid = sorted(set(overlaid))
    if not overlaid:
        return Cmp("rc_scope", "in", [GLOBAL_TAG, scope])
    return Or(
        (
            Cmp("rc_scope", "eq", scope),
            And((Cmp("rc_scope", "eq", GLOBAL_TAG), Cmp("rc_doc", "nin", overlaid))),
        )
    )


def point_in_time(
    as_of: AsOf,
    scope: str | None = None,
    overlaid: Iterable[str] = (),
    basis_field: str = "basis",
) -> Filter:
    return all_of(scope_clause(scope, overlaid), date_clause(as_of, basis_field))


def as_of_for(
    as_of: AsOf, metadata: Mapping[str, Any], basis_field: str
) -> date | None:
    if as_of is None or isinstance(as_of, date):
        return as_of
    basis = metadata.get(basis_field)
    return as_of.get(basis) if basis in as_of else as_of.get("*")


# -- evaluation ----------------------------------------------------------------


def matches(f: Filter | None, md: Mapping[str, Any]) -> bool:
    if f is None:
        return True
    if isinstance(f, And):
        return all(matches(i, md) for i in f.items)
    if isinstance(f, Or):
        return any(matches(i, md) for i in f.items)
    value = md.get(f.field)
    if f.op == "in":
        return value in f.value
    if f.op == "nin":
        return value not in f.value
    if f.op == "eq":
        return value == f.value
    if f.op == "ne":
        return value != f.value
    if value is None:
        return False
    return {
        "lt": value < f.value,
        "lte": value <= f.value,
        "gt": value > f.value,
        "gte": value >= f.value,
    }[f.op]


# -- translators ---------------------------------------------------------------


def _fold(f: Filter) -> Filter | bool:
    """`f` with empty `in` (never true) and `nin` (always true) folded away:
    a filter, or True or False when the whole filter is constant."""
    if isinstance(f, Cmp):
        if f.op in ("in", "nin") and not f.value:
            return f.op == "nin"
        return f
    neutral = isinstance(f, And)  # True drops out of an And, False out of an Or
    items = []
    for i in f.items:
        g = _fold(i)
        if g is neutral:
            continue
        if isinstance(g, bool):
            return g
        items.append(g)
    if not items:
        return neutral
    return items[0] if len(items) == 1 else type(f)(tuple(items))


# Chroma has no literal false; no record mirrored by Recensio has a negative
# `rc_valid_to`, and a comparison never matches a record without the field.
_CHROMA_NOTHING = {"rc_valid_to": {"$lt": 0}}


def to_chroma(f: Filter | None) -> dict | None:
    """A Chroma `where` clause. Chroma refuses an empty `$in` or `$nin`, so
    those are folded first: an always-true filter is None, a never-true one
    a clause no record matches."""
    if f is None:
        return None
    folded = _fold(f)
    if folded is True:
        return None
    if folded is False:
        return dict(_CHROMA_NOTHING)
    return _chroma(folded)


def _chroma(f: Filter) -> dict:
    if isinstance(f, (And, Or)):
        return {"$and" if isinstance(f, And) else "$or": [_chroma(i) for i in f.items]}
    return {f.field: {f"${f.op}": f.value}}


_SQL = {"eq": "=", "ne": "<>", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


def to_sql(
    f: Filter | None, column=lambda name: f'"{name}"', style: str = "named"
) -> tuple[str, Any]:
    """A WHERE fragment and its parameters.

    style "named" gives `:p1` placeholders and a dict (SQLAlchemy `text`);
    "numeric" gives `$1` and a list (asyncpg, pgvector). `column` maps a field
    to a column expression, e.g. `lambda f: f"metadata->>'{f}'"` for JSONB.
    """
    params: list[Any] = []

    def ph(value: Any) -> str:
        params.append(value)
        return f":p{len(params)}" if style == "named" else f"${len(params)}"

    def walk(node: Filter) -> str:
        if isinstance(node, (And, Or)):
            joiner = " AND " if isinstance(node, And) else " OR "
            return "(" + joiner.join(walk(i) for i in node.items) + ")"
        col = column(node.field)
        if node.op in ("in", "nin"):
            if not node.value:
                return "FALSE" if node.op == "in" else "TRUE"
            marks = ", ".join(ph(v) for v in node.value)
            if node.op == "in":
                return f"{col} IN ({marks})"
            # NOT IN is unknown for NULL; a missing field passes, as in `matches`
            return f"({col} IS NULL OR {col} NOT IN ({marks}))"
        if node.op == "ne":
            return f"({col} IS NULL OR {col} <> {ph(node.value)})"
        return f"{col} {_SQL[node.op]} {ph(node.value)}"

    if f is None:
        return "TRUE", {} if style == "named" else []
    sql = walk(f)
    if style == "named":
        return sql, {f"p{i + 1}": v for i, v in enumerate(params)}
    return sql, params


def to_elasticsearch(f: Filter | None) -> dict:
    """An Elasticsearch / OpenSearch query clause (use inside `bool.filter`)."""
    if f is None:
        return {"match_all": {}}
    if isinstance(f, And):
        return {"bool": {"filter": [to_elasticsearch(i) for i in f.items]}}
    if isinstance(f, Or):
        return {
            "bool": {
                "should": [to_elasticsearch(i) for i in f.items],
                "minimum_should_match": 1,
            }
        }
    if f.op == "eq":
        return {"term": {f.field: f.value}}
    if f.op == "ne":
        return {"bool": {"must_not": [{"term": {f.field: f.value}}]}}
    if f.op == "in":
        return {"terms": {f.field: list(f.value)}}
    if f.op == "nin":
        return {"bool": {"must_not": [{"terms": {f.field: list(f.value)}}]}}
    return {"range": {f.field: {f.op: f.value}}}


def to_qdrant(f: Filter | None) -> dict:
    """A Qdrant filter (the JSON body of `filter`)."""
    if f is None:
        return {}
    if isinstance(f, And):
        return {"must": [_qdrant_condition(i) for i in f.items]}
    if isinstance(f, Or):
        return {"should": [_qdrant_condition(i) for i in f.items]}
    return {"must": [_qdrant_condition(f)]}


def _qdrant_condition(f: Filter) -> dict:
    if isinstance(f, (And, Or)):
        return to_qdrant(f)
    if f.op == "eq":
        return {"key": f.field, "match": {"value": f.value}}
    if f.op == "ne":
        return {"must_not": [{"key": f.field, "match": {"value": f.value}}]}
    if f.op == "in":
        return {"key": f.field, "match": {"any": list(f.value)}}
    if f.op == "nin":
        # not `match.except`: Qdrant's except drops points without the field,
        # where `matches` keeps them (a record with no basis takes the "*" date)
        return {"must_not": [{"key": f.field, "match": {"any": list(f.value)}}]}
    return {"key": f.field, "range": {f.op: f.value}}


def native(f: Filter | None) -> Filter | None:
    """The filter tree itself, for a store that evaluates `recensio.filters`
    trees (with `matches`, say)."""
    return f


# Dialect names a retriever may declare (`recensio_translate = "chroma"`) or
# pass as `translate=` to `Ledger.wrap`.
TRANSLATORS = {
    "recensio": native,
    "chroma": to_chroma,
    "elasticsearch": to_elasticsearch,
    "qdrant": to_qdrant,
}


def translator(spec: Any) -> Any:
    """A callable translator from a dialect name or a callable (None stays None)."""
    if spec is None or callable(spec):
        return spec
    if isinstance(spec, str) and spec in TRANSLATORS:
        return TRANSLATORS[spec]
    raise ValueError(
        f"unknown filter dialect {spec!r}; use one of {sorted(TRANSLATORS)} "
        "or a callable"
    )
