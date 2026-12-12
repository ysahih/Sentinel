from pydantic import BaseModel

from app.agent.context import ToolContext
from app.agent.graph import _decision_schema
from app.agent.tools import collect_tools, tool


class Window(BaseModel):
    start: str
    end: str


@tool()
async def first(ctx: ToolContext, key: str, window: Window) -> str:
    """First tool."""
    return key


@tool()
async def second(ctx: ToolContext, key: int, extra: bool = False) -> str:
    """Second tool."""
    return str(key)


@tool()
async def hidden(ctx: ToolContext, secret: str) -> str:
    """Not offered at this step."""
    return secret


TOOLS = {spec.name: spec for spec in collect_tools(globals())}


def test_arguments_spell_out_every_allowed_property() -> None:
    schema = _decision_schema(TOOLS, ["first", "second", "finish"])
    arguments = schema["properties"]["arguments"]
    assert arguments["type"] == "object"
    assert "required" not in arguments
    properties = arguments["properties"]
    assert set(properties) == {"key", "window", "extra"}
    assert [v["type"] for v in properties["key"]["anyOf"]] == ["string", "integer"]
    assert properties["window"] == {"$ref": "#/$defs/first__Window"}
    assert set(schema["$defs"]) == {"first__Window"}
    assert schema["properties"]["action"]["enum"] == ["first", "second", "finish"]


def test_finish_only_has_no_arguments() -> None:
    schema = _decision_schema(TOOLS, ["finish"])
    assert schema["properties"]["arguments"]["properties"] == {}
    assert "$defs" not in schema
