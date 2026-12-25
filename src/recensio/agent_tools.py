"""Recensio's agent tools as plain tool definitions, for any agent loop.

The same operations as the MCP server (`recensio.mcp`), without MCP or any
agent framework: JSON-schema tool specs in the OpenAI function format and
the Anthropic tool format, and one async dispatcher that runs a tool call
on a ledger and returns a JSON-ready dict.

    from recensio.agent_tools import SYSTEM_PROMPT, call, openai_tools

    tools = openai_tools()                 # pass to chat.completions(tools=...)
    # the model answers with a tool call: a name and JSON arguments
    result = await call(ledger, name, arguments)   # JSON-ready dict

The handlers are `recensio.mcp.tools.RecensioTools`, the ones the MCP server
registers, and the descriptions are the server's, so an agent sees the same
tools either way. A tool's argument schema comes from the handler's
signature. Read tools only by default; the write tools (`ingest`,
`publish_ops`, `withdraw`) are listed and callable with `read_only=False`.

`call` returns `{"error": "..."}` for an unknown tool, invalid arguments or a
ledger error (a bad date, an unknown document), so the loop can hand the
message back to the model; pass `raise_errors=True` to get the exception.
"""

import inspect
import json
from functools import lru_cache
from typing import Any, Iterable, Mapping

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

from recensio.dag import LedgerError
from recensio.ledger import Ledger
from recensio.mcp.tools import (
    DESCRIPTIONS,
    INSTRUCTIONS,
    READ_TOOLS,
    WRITE_TOOLS,
    RecensioTools,
    ToolInputError,
)

__all__ = [
    "DATE_NOTE",
    "READ_TOOLS",
    "SYSTEM_PROMPT",
    "WRITE_TOOLS",
    "AgentTools",
    "UnknownTool",
    "anthropic_tools",
    "call",
    "description",
    "openai_tools",
    "parameters",
    "tool_names",
]

SYSTEM_PROMPT = INSTRUCTIONS
"""Instructions for the agent's system prompt (the MCP server's)."""

DATE_NOTE = (
    "Dates: pass as_of (YYYY-MM-DD) as the date the question is about, not "
    "today, whenever they differ; pass known_at only to ask what the knowledge "
    "base had recorded by an earlier moment."
)
"""Appended to the description of every tool that takes as_of or known_at."""


class UnknownTool(ToolInputError):
    """No tool of that name (or a write tool on a read-only tool set)."""


def tool_names(read_only: bool = True) -> tuple[str, ...]:
    """The tools an agent may call: the read tools, plus the write tools
    when `read_only` is False."""
    return READ_TOOLS if read_only else READ_TOOLS + WRITE_TOOLS


def _handler_params(name: str) -> list[inspect.Parameter]:
    fn = getattr(RecensioTools, name)
    return [p for p in inspect.signature(fn).parameters.values() if p.name != "self"]


@lru_cache(maxsize=None)
def _model(name: str) -> type[BaseModel]:
    """A pydantic model of the handler's arguments (types, defaults and the
    descriptions agents see), for the schema and for validation."""
    if name not in READ_TOOLS + WRITE_TOOLS:
        raise UnknownTool(f"unknown tool {name!r}")
    fields: dict[str, Any] = {}
    for p in _handler_params(name):
        default = ... if p.default is inspect.Parameter.empty else p.default
        fields[p.name] = (p.annotation, default)
    return create_model(
        f"{name}_arguments",
        __config__=ConfigDict(coerce_numbers_to_str=True),
        **fields,
    )


def _simplify(schema: Any) -> Any:
    """Drop titles and turn `anyOf: [T, null]` into T: the shape every
    function-calling API accepts and small models read most easily."""
    if isinstance(schema, list):
        return [_simplify(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {
        k: (
            {name: _simplify(p) for name, p in v.items()}  # names kept as they are
            if k == "properties" and isinstance(v, dict)
            else _simplify(v)
        )
        for k, v in schema.items()
        if k != "title"
    }
    branches = out.get("anyOf")
    if isinstance(branches, list):
        rest = [b for b in branches if b != {"type": "null"}]
        if len(rest) == 1 and len(rest) < len(branches):
            del out["anyOf"]
            out = {**rest[0], **out}
    if out.get("default", 0) is None:
        del out["default"]
    return out


def parameters(name: str) -> dict[str, Any]:
    """The JSON schema of a tool's arguments (an object schema)."""
    schema = _simplify(_model(name).model_json_schema())
    schema.setdefault("properties", {})
    schema["type"] = "object"
    return schema


def description(name: str) -> str:
    """What the agent reads about a tool: the MCP server's description, plus
    DATE_NOTE when the tool takes as_of or known_at."""
    if name not in READ_TOOLS + WRITE_TOOLS:
        raise UnknownTool(f"unknown tool {name!r}")
    text = DESCRIPTIONS[name]
    if {"as_of", "known_at"} & {p.name for p in _handler_params(name)}:
        text = f"{text} {DATE_NOTE}"
    return text


def _select(names: Iterable[str] | None, read_only: bool) -> list[str]:
    allowed = tool_names(read_only)
    if names is None:
        return list(allowed)
    chosen = list(names)
    for n in chosen:
        if n not in allowed:
            raise UnknownTool(
                f"unknown tool {n!r}"
                + ("; write tools need read_only=False" if n in WRITE_TOOLS else "")
            )
    return chosen


def openai_tools(
    names: Iterable[str] | None = None, *, read_only: bool = True
) -> list[dict[str, Any]]:
    """Tool specs in the OpenAI function format (also OpenRouter, vLLM,
    Ollama, LiteLLM...): `[{"type": "function", "function": {...}}]`."""
    return [
        {
            "type": "function",
            "function": {
                "name": n,
                "description": description(n),
                "parameters": parameters(n),
            },
        }
        for n in _select(names, read_only)
    ]


def anthropic_tools(
    names: Iterable[str] | None = None, *, read_only: bool = True
) -> list[dict[str, Any]]:
    """Tool specs in the Anthropic Messages format:
    `[{"name", "description", "input_schema"}]`."""
    return [
        {"name": n, "description": description(n), "input_schema": parameters(n)}
        for n in _select(names, read_only)
    ]


def _arguments(arguments: Mapping[str, Any] | str | None) -> dict[str, Any]:
    if arguments is None or arguments == "":
        return {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError as e:
            raise ToolInputError(f"arguments are not valid JSON: {e}") from None
    if not isinstance(arguments, Mapping):
        raise ToolInputError("arguments must be a JSON object")
    return dict(arguments)


def _validation_message(name: str, e: ValidationError) -> str:
    parts = []
    for err in e.errors():
        where = ".".join(str(x) for x in err.get("loc", ())) or "arguments"
        parts.append(f"{where}: {err.get('msg')}")
    return f"{name}: " + "; ".join(parts)


class AgentTools:
    """The tools over one ledger: specs for the model and a dispatcher.

    `names` restricts the tools offered (default: every read tool, plus the
    write tools when `read_only=False`). Other keyword arguments go to
    `RecensioTools` (`scope_resolver`, `attest_key`, `pipeline`,
    `max_segments`, `embedder`), as for `recensio.mcp.build_server`.
    """

    def __init__(
        self,
        ledger: Ledger,
        *,
        names: Iterable[str] | None = None,
        read_only: bool = True,
        **options: Any,
    ) -> None:
        self.read_only = read_only
        self.names = tuple(_select(names, read_only))
        self.handlers = RecensioTools(ledger, read_only=read_only, **options)

    def openai(self) -> list[dict[str, Any]]:
        return openai_tools(self.names, read_only=self.read_only)

    def anthropic(self) -> list[dict[str, Any]]:
        return anthropic_tools(self.names, read_only=self.read_only)

    async def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | str | None = None,
        *,
        raise_errors: bool = False,
    ) -> dict[str, Any]:
        """Run one tool call; `arguments` is a dict or the model's JSON string."""
        try:
            if name not in self.names:
                hint = (
                    "; write tools need read_only=False"
                    if name in WRITE_TOOLS and self.read_only
                    else ""
                )
                raise UnknownTool(
                    f"unknown tool {name!r}{hint}; tools: {', '.join(self.names)}"
                )
            raw = _arguments(arguments)
            try:
                parsed = _model(name).model_validate(raw)
            except ValidationError as e:
                raise ToolInputError(_validation_message(name, e)) from None
            kwargs = {k: getattr(parsed, k) for k in type(parsed).model_fields}
            return await getattr(self.handlers, name)(**kwargs)
        except (LedgerError, ValueError) as e:
            if raise_errors:
                raise
            return {"error": f"{type(e).__name__}: {e}"}


async def call(
    ledger: Ledger,
    name: str,
    arguments: Mapping[str, Any] | str | None = None,
    *,
    read_only: bool = True,
    raise_errors: bool = False,
    **options: Any,
) -> dict[str, Any]:
    """Run one tool call on `ledger` and return its JSON-ready result.

    `arguments` is a dict or the JSON string a model returned. Errors come
    back as `{"error": "Type: message"}` unless `raise_errors=True`.
    `options` go to `RecensioTools` (see `AgentTools`); for many calls, build
    one `AgentTools` and use its `call`.
    """
    tools = AgentTools(ledger, read_only=read_only, **options)
    return await tools.call(name, arguments, raise_errors=raise_errors)
