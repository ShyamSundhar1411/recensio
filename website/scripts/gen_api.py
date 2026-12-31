"""Generate the API reference pages for the docs site from the code's docstrings.

Run from the repository root:

    uv run --no-project --with griffe python website/scripts/gen_api.py

It reads ``src/recensio`` statically with griffe (nothing is imported), and
writes one Markdown page per entry of ``PAGES`` into
``website/content/reference``, plus the folder's ``meta.json``. The output is
generated, not committed: the docs workflow runs this before ``bun run build``.

Members appear in source order. Private members (a leading underscore) are
hidden, and so are functions and classes without a docstring, as mkdocstrings
did before. Docstrings are parsed in the Google style.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import griffe

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
OUT = ROOT / "website" / "content" / "reference"
REPO = "https://github.com/ShyamSundhar1411/recensio"
BRANCH = "master"

# slug, title, objects: the pages the mkdocstrings site had, plus evaluation and query.
PAGES: list[tuple[str, str, list[str]]] = [
    ("ledger", "Ledger", ["recensio.ledger.Ledger"]),
    ("model", "Data model", ["recensio.model", "recensio.records"]),
    (
        "segmenters",
        "Segmenters and diff",
        ["recensio.segment", "recensio.diff", "recensio.keys"],
    ),
    (
        "versions",
        "Versions and resolution",
        ["recensio.dag", "recensio.resolve", "recensio.lifecycle"],
    ),
    (
        "retrieval",
        "Retrieval",
        [
            "recensio.retrieval.pipeline",
            "recensio.retrieval.channels",
            "recensio.retrieval.hybrid",
            "recensio.retrieval.hit",
            "recensio.retrieval.embed",
            "recensio.retrieval.index",
            "recensio.retrieval.bm25",
            "recensio.retrieval.trace",
        ],
    ),
    (
        "planner",
        "Planner and optimizers",
        [
            "recensio.plan",
            "recensio.plan.model",
            "recensio.plan.planner",
            "recensio.plan.optimizers",
            "recensio.plan.cost",
            "recensio.plan.tune",
        ],
    ),
    (
        "evaluation",
        "Evaluation",
        [
            "recensio.eval",
            "recensio.eval.golden",
            "recensio.eval.runner",
            "recensio.eval.metrics",
            "recensio.eval.probes",
            "recensio.eval.report",
            "recensio.eval.tracer",
        ],
    ),
    (
        "query",
        "Query understanding",
        [
            "recensio.query",
            "recensio.query.parser",
            "recensio.query.timeparse",
            "recensio.query.lexicon",
            "recensio.query.expand",
            "recensio.query.stopwords",
        ],
    ),
    ("tracing", "Tracing", ["recensio.tracing", "recensio.telemetry"]),
    ("logging", "Logging", ["recensio.logging"]),
    (
        "runtime",
        "Clock and defaults",
        ["recensio.clock", "recensio.defaults"],
    ),
    ("graph", "Graph and entities", ["recensio.graph", "recensio.extract"]),
    ("filters", "Filters", ["recensio.filters"]),
    ("sinks", "Change sets and sinks", ["recensio.changes", "recensio.store.edges"]),
    (
        "stores",
        "Stores",
        [
            "recensio.store.base",
            "recensio.store.memory",
            "recensio.store.sqlalchemy",
            "recensio.store.traced",
        ],
    ),
    ("retention", "Retention and archive", ["recensio.retention", "recensio.archive"]),
    (
        "history",
        "Hash chain, ranges and bisect",
        ["recensio.chain", "recensio.timeline"],
    ),
    ("links", "Document links", ["recensio.links"]),
    ("slots", "Fact slots", ["recensio.slots"]),
    ("lint", "Timeline lint", ["recensio.lint"]),
    (
        "connectors",
        "Source connectors",
        [
            "recensio.connectors.base",
            "recensio.connectors.sync",
            "recensio.connectors.files",
            "recensio.connectors.git",
            "recensio.connectors.web",
            "recensio.connectors.s3",
            "recensio.connectors.notion",
            "recensio.connectors.router",
            "recensio.sync",
        ],
    ),
    (
        "agents",
        "Impact, evidence and MCP",
        [
            "recensio.impact",
            "recensio.attest",
            "recensio.mcp.server",
            "recensio.mcp.tools",
        ],
    ),
    (
        "adapters",
        "Adapters",
        [
            "recensio.adapters.base",
            "recensio.adapters.chroma",
            "recensio.adapters.qdrant",
            "recensio.adapters.lancedb",
            "recensio.adapters.pgvector",
            "recensio.adapters.langchain",
            "recensio.adapters.llamaindex",
            "recensio.fastapi",
        ],
    ),
]

SIGNATURE_WIDTH = 80


def is_public(name: str) -> bool:
    return not name.startswith("_")


def documented(obj: griffe.Object) -> bool:
    return bool(obj.docstring and obj.docstring.value.strip())


def cell(text: object) -> str:
    """Text that is safe inside a Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def code_cell(text: object) -> str:
    value = cell(text)
    return f"`{value}`" if value else ""


def source_url(obj: griffe.Object) -> str:
    path = Path(obj.filepath).resolve().relative_to(ROOT).as_posix()
    line = (
        f"#L{obj.lineno}" if obj.lineno and obj.kind is not griffe.Kind.MODULE else ""
    )
    return f"{REPO}/blob/{BRANCH}/{path}{line}"


# --- signatures ---------------------------------------------------------------


def format_parameter(param: griffe.Parameter) -> str:
    kind = param.kind
    name = param.name
    if kind is griffe.ParameterKind.var_positional:
        name = f"*{name}"
    elif kind is griffe.ParameterKind.var_keyword:
        name = f"**{name}"
    text = name
    if param.annotation is not None:
        text += f": {param.annotation}"
    if param.default is not None and kind not in (
        griffe.ParameterKind.var_positional,
        griffe.ParameterKind.var_keyword,
    ):
        text += (
            f" = {param.default}"
            if param.annotation is not None
            else f"={param.default}"
        )
    return text


def parameter_list(params: list[griffe.Parameter]) -> list[str]:
    """Parameters with the `/` and `*` markers where the kinds change."""
    out: list[str] = []
    saw_positional_only = False
    saw_star = False
    for param in params:
        kind = param.kind
        if kind is griffe.ParameterKind.positional_only:
            saw_positional_only = True
        elif saw_positional_only:
            out.append("/")
            saw_positional_only = False
        if kind is griffe.ParameterKind.var_positional:
            saw_star = True
        if kind is griffe.ParameterKind.keyword_only and not saw_star:
            out.append("*")
            saw_star = True
        out.append(format_parameter(param))
    if saw_positional_only:
        out.append("/")
    return out


def signature(prefix: str, name: str, params: list[str], suffix: str = "") -> str:
    one_line = f"{prefix}{name}({', '.join(params)}){suffix}"
    if len(one_line) <= SIGNATURE_WIDTH or not params:
        return one_line
    body = "".join(f"    {p},\n" for p in params)
    return f"{prefix}{name}(\n{body}){suffix}"


def callable_params(func: griffe.Function) -> list[griffe.Parameter]:
    params = list(func.parameters)
    if (
        params
        and params[0].name in ("self", "cls")
        and func.parent
        and func.parent.is_class
    ):
        params = params[1:]
    return params


def function_signature(func: griffe.Function) -> str:
    if "property" in func.labels:
        returns = f": {func.returns}" if func.returns is not None else ""
        return f"property {func.name}{returns}"
    prefix = "async def " if "async" in func.labels else "def "
    if "classmethod" in func.labels:
        prefix = "@classmethod\n" + prefix
    elif "staticmethod" in func.labels:
        prefix = "@staticmethod\n" + prefix
    suffix = f" -> {func.returns}" if func.returns is not None else ""
    return signature(prefix, func.name, parameter_list(callable_params(func)), suffix)


def class_signature(cls: griffe.Class) -> str:
    init = cls.members.get("__init__")
    params: list[str] = []
    if isinstance(init, griffe.Function) and not init.is_alias:
        params = parameter_list(callable_params(init))
    bases = ", ".join(str(b) for b in cls.bases)
    text = signature("class ", cls.name, params)
    if not params and bases:
        text = f"class {cls.name}({bases})"
    return text


# --- docstrings ---------------------------------------------------------------


def render_docstring(obj: griffe.Object) -> list[str]:
    if not obj.docstring:
        return []
    out: list[str] = []
    for section in obj.docstring.parse("google"):
        kind = section.kind
        value = section.value
        if kind is griffe.DocstringSectionKind.text:
            out.append(value.strip())
        elif kind in (
            griffe.DocstringSectionKind.parameters,
            griffe.DocstringSectionKind.other_parameters,
        ):
            title = (
                "Parameters"
                if kind is griffe.DocstringSectionKind.parameters
                else "Other parameters"
            )
            rows = ["| Name | Type | Default | Description |", "|---|---|---|---|"]
            for p in value:
                rows.append(
                    f"| `{cell(p.name)}` | {code_cell(p.annotation or '')} | "
                    f"{code_cell(p.default or '')} | {cell(p.description)} |"
                )
            out.append(f"**{title}**\n\n" + "\n".join(rows))
        elif kind in (griffe.DocstringSectionKind.attributes,):
            rows = ["| Name | Type | Description |", "|---|---|---|"]
            for a in value:
                rows.append(
                    f"| `{cell(a.name)}` | {code_cell(a.annotation or '')} | {cell(a.description)} |"
                )
            out.append("**Attributes**\n\n" + "\n".join(rows))
        elif kind in (
            griffe.DocstringSectionKind.returns,
            griffe.DocstringSectionKind.yields,
            griffe.DocstringSectionKind.receives,
        ):
            title = kind.value.capitalize()
            rows = ["| Type | Description |", "|---|---|"]
            for r in value:
                rows.append(
                    f"| {code_cell(r.annotation or '')} | {cell(r.description)} |"
                )
            out.append(f"**{title}**\n\n" + "\n".join(rows))
        elif kind in (
            griffe.DocstringSectionKind.raises,
            griffe.DocstringSectionKind.warns,
        ):
            title = "Raises" if kind is griffe.DocstringSectionKind.raises else "Warns"
            rows = ["| Exception | Description |", "|---|---|"]
            for r in value:
                rows.append(
                    f"| {code_cell(r.annotation or '')} | {cell(r.description)} |"
                )
            out.append(f"**{title}**\n\n" + "\n".join(rows))
        elif kind is griffe.DocstringSectionKind.examples:
            parts = ["**Examples**"]
            for sub_kind, text in value:
                if sub_kind is griffe.DocstringSectionKind.examples:
                    parts.append(f"```pycon\n{text.strip()}\n```")
                else:
                    parts.append(text.strip())
            out.append("\n\n".join(parts))
        elif kind is griffe.DocstringSectionKind.admonition:
            title = value.title or value.kind.capitalize()
            body = "\n".join(
                f"> {line}" if line else ">"
                for line in value.contents.strip().splitlines()
            )
            out.append(f"> **{title}**\n>\n{body}")
        elif kind is griffe.DocstringSectionKind.deprecated:
            out.append(f"> **Deprecated** {value.version or ''}: {value.description}")
        else:  # anything else: keep its text rather than drop it
            out.append(str(getattr(value, "description", value)))
    return [part for part in out if part]


# --- attributes ---------------------------------------------------------------

FIELD_DESCRIPTION = re.compile(r"""description\s*=\s*(['"])(.*?)\1""", re.S)
FIELD_DEFAULT = re.compile(r"""(?:^|[(,]\s*)default\s*=\s*([^,)]+)""")
FIELD_FACTORY = re.compile(r"""default_factory\s*=\s*([^,)]+)""")


def attribute_row(attr: griffe.Attribute) -> tuple[str, str, str, str]:
    value = str(attr.value) if attr.value is not None else ""
    description = attr.docstring.value.strip() if attr.docstring else ""
    default = value
    if value.startswith("Field("):
        match = FIELD_DESCRIPTION.search(value)
        if match and not description:
            description = match.group(2)
        factory = FIELD_FACTORY.search(value)
        plain = FIELD_DEFAULT.search(value)
        default = (
            f"{factory.group(1).strip()}()"
            if factory
            else (plain.group(1).strip() if plain else "")
        )
    if len(default) > 60:
        default = default[:57] + "..."
    return attr.name, str(attr.annotation or ""), default, description


def attribute_table(attrs: list[griffe.Attribute], title: str) -> str:
    rows = [
        f"**{title}**",
        "",
        "| Name | Type | Default | Description |",
        "|---|---|---|---|",
    ]
    for attr in attrs:
        name, annotation, default, description = attribute_row(attr)
        rows.append(
            f"| `{cell(name)}` | {code_cell(annotation)} | {code_cell(default)} | {cell(description)} |"
        )
    return "\n".join(rows)


# --- objects ------------------------------------------------------------------


def own_members(obj: griffe.Object) -> list[griffe.Object]:
    """Public members defined in this object, in source order (aliases are imports)."""
    members = [m for m in obj.members.values() if not m.is_alias and is_public(m.name)]
    return sorted(members, key=lambda m: m.lineno or 0)


def is_shown_attribute(attr: griffe.Attribute) -> bool:
    """Fields declared in the class body; `self.x` set inside a method only when documented."""
    if attr.name == "model_config":
        return False
    if documented(attr):
        return True
    parent = attr.parent
    line = attr.lineno
    return not any(
        isinstance(member, griffe.Function)
        and not member.is_alias
        and member.lineno
        and member.endlineno
        and line
        and member.lineno <= line <= member.endlineno
        for member in (parent.members.values() if parent else ())
    )


def render_function(func: griffe.Function, level: int, qualname: str) -> list[str]:
    out = [f"{'#' * level} {qualname}", f"```python\n{function_signature(func)}\n```"]
    out += render_docstring(func)
    out.append(f"[Source]({source_url(func)})")
    return out


def render_class(cls: griffe.Class, level: int, qualname: str) -> list[str]:
    out = [f"{'#' * level} {qualname}", f"```python\n{class_signature(cls)}\n```"]
    bases = [str(b) for b in cls.bases]
    if bases and class_signature(cls) != f"class {cls.name}({', '.join(bases)})":
        out.append("Bases: " + ", ".join(f"`{b}`" for b in bases))
    out += render_docstring(cls)
    members = own_members(cls)
    attrs = [
        m for m in members if isinstance(m, griffe.Attribute) and is_shown_attribute(m)
    ]
    if attrs:
        out.append(
            attribute_table(
                attrs,
                "Fields"
                if any("pydantic" in b.lower() or b == "BaseModel" for b in bases)
                else "Attributes",
            )
        )
    out.append(f"[Source]({source_url(cls)})")
    for member in members:
        if isinstance(member, griffe.Function) and documented(member):
            out += render_function(
                member, min(level + 1, 6), f"{cls.name}.{member.name}"
            )
        elif isinstance(member, griffe.Class) and documented(member):
            out += render_class(member, min(level + 1, 6), f"{cls.name}.{member.name}")
    return out


def render_module(mod: griffe.Module, level: int) -> list[str]:
    out = [f"{'#' * level} {mod.path}"]
    out += render_docstring(mod)
    out.append(f"[Source]({source_url(mod)})")
    members = own_members(mod)
    attrs = [
        m
        for m in members
        if isinstance(m, griffe.Attribute)
        and (documented(m) or "module-attribute" in m.labels)
    ]
    attrs = [a for a in attrs if not a.name.isupper() or documented(a)]
    if attrs:
        rows = [
            "**Module attributes**",
            "",
            "| Name | Value | Description |",
            "|---|---|---|",
        ]
        for attr in attrs:
            name, annotation, default, description = attribute_row(attr)
            value = (
                f"{annotation} = {default}"
                if annotation and default
                else annotation or default
            )
            rows.append(
                f"| `{cell(name)}` | {code_cell(value)} | {cell(description)} |"
            )
        out.append("\n".join(rows))
    for member in members:
        if isinstance(member, griffe.Class) and documented(member):
            out += render_class(member, level + 1, member.name)
        elif isinstance(member, griffe.Function) and documented(member):
            out += render_function(member, level + 1, member.name)
    return out


def yaml_string(text: str) -> str:
    return json.dumps(text)


def render_page(package: griffe.Module, slug: str, title: str, paths: list[str]) -> str:
    objects = [package[path.removeprefix("recensio.")] for path in paths]
    names = [f"`{p}`" for p in paths]
    listed = (
        names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    )
    description = (
        f"Reference for {listed.replace('`', '')}, generated from the docstrings."
    )
    body: list[str] = []
    for obj in objects:
        if isinstance(obj, griffe.Module):
            body += render_module(obj, 2)
        elif isinstance(obj, griffe.Class):
            body += render_class(obj, 2, obj.name)
        else:
            body += render_function(obj, 2, obj.name)
    front = [
        "---",
        f"title: {yaml_string(title)}",
        f"description: {yaml_string(description)}",
        f"source: {yaml_string(source_url(objects[0]).split('#')[0])}",
        "---",
        "",
        "",
    ]
    return "\n".join(front) + "\n\n".join(body) + "\n"


def main() -> int:
    package = griffe.load(
        "recensio", search_paths=[str(SRC)], docstring_parser="google"
    )
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    for slug, title, paths in PAGES:
        (OUT / f"{slug}.md").write_text(
            render_page(package, slug, title, paths), encoding="utf-8"
        )
    meta = {"title": "API reference", "pages": [slug for slug, _, _ in PAGES]}
    (OUT / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(PAGES)} pages to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
