from types import SimpleNamespace
from typing import Annotated, Any

import pytest
from pydantic import Field, ValidationError

from app.agent.tools import ToolContext, ToolDefinitionError, ToolSpec, collect_tools, tool


def _spec(fn: Any) -> ToolSpec:
    spec: ToolSpec = fn.__sentinel_tool__
    return spec


@tool()
async def lookup(
    ctx: ToolContext,
    query: Annotated[str, Field(description="What to look up")],
    limit: int = 5,
) -> dict[str, Any]:
    """Look something up.

    This second paragraph is not part of the summary.
    """
    return {"pack": ctx.pack.name, "query": query, "limit": limit}


def _ctx() -> ToolContext:
    return ToolContext(pack=SimpleNamespace(name="p"), session=None)  # type: ignore[arg-type]


def test_spec_built_from_signature_and_docstring() -> None:
    spec = _spec(lookup)
    assert spec.name == "lookup"
    assert spec.description == "Look something up."
    assert spec.write is False
    schema = spec.input_schema()
    assert schema["required"] == ["query"]
    assert schema["properties"]["query"]["description"] == "What to look up"
    assert schema["properties"]["limit"]["default"] == 5
    assert schema["additionalProperties"] is False


def test_decorator_returns_original_function() -> None:
    assert lookup.__name__ == "lookup"


async def test_invoke_validates_and_coerces_arguments() -> None:
    result = await _spec(lookup).invoke(_ctx(), {"query": "x", "limit": "2"})
    assert result == {"pack": "p", "query": "x", "limit": 2}


async def test_invoke_rejects_unknown_and_missing_arguments() -> None:
    with pytest.raises(ValidationError):
        await _spec(lookup).invoke(_ctx(), {"query": "x", "bogus": 1})
    with pytest.raises(ValidationError):
        await _spec(lookup).invoke(_ctx(), {})


def test_explicit_name_description_and_write_flag() -> None:
    @tool(name="do_it", description="Does it.", write=True)
    async def whatever(ctx: ToolContext) -> None:
        return None

    spec = _spec(whatever)
    assert (spec.name, spec.description, spec.write) == ("do_it", "Does it.", True)


def test_sync_function_rejected() -> None:
    with pytest.raises(ToolDefinitionError, match="async"):

        @tool()
        def sync(ctx: ToolContext) -> None:
            """Doc."""


def test_missing_description_rejected() -> None:
    with pytest.raises(ToolDefinitionError, match="description"):

        @tool()
        async def nodoc(ctx: ToolContext) -> None:
            return None


def test_first_parameter_must_be_context() -> None:
    with pytest.raises(ToolDefinitionError, match="ToolContext"):

        @tool()
        async def noctx(query: str) -> None:
            """Doc."""


def test_untyped_parameter_rejected() -> None:
    with pytest.raises(ToolDefinitionError, match="untyped"):

        @tool()
        async def untyped(ctx: ToolContext, query) -> None:  # type: ignore[no-untyped-def]
            """Doc."""


def test_varargs_rejected() -> None:
    with pytest.raises(ToolDefinitionError, match="args"):

        @tool()
        async def varargs(ctx: ToolContext, *items: str) -> None:
            """Doc."""


def test_collect_tools_finds_decorated_functions_only() -> None:
    def plain() -> None:
        return None

    specs = collect_tools({"lookup": lookup, "alias": lookup, "plain": plain, "x": 3})
    assert [s.name for s in specs] == ["lookup"]


def test_collect_tools_rejects_duplicate_names() -> None:
    @tool(name="lookup")
    async def other(ctx: ToolContext) -> None:
        """Doc."""

    with pytest.raises(ToolDefinitionError, match="duplicate"):
        collect_tools({"a": lookup, "b": other})
