import inspect
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar, get_type_hints

from pydantic import BaseModel, ConfigDict, Field, create_model
from pydantic.fields import FieldInfo
from sqlalchemy.ext.asyncio import AsyncSession

_SPEC_ATTR = "__sentinel_tool__"

ToolFn = Callable[..., Awaitable[Any]]
F = TypeVar("F", bound=ToolFn)


class ToolDefinitionError(TypeError):
    pass


@dataclass(frozen=True)
class ToolContext:
    """Runtime dependencies handed to every tool call."""

    pack: str
    session: AsyncSession


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    write: bool
    fn: ToolFn
    input_model: type[BaseModel]

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    async def invoke(self, ctx: ToolContext, arguments: Mapping[str, Any]) -> Any:
        validated = self.input_model.model_validate(dict(arguments))
        kwargs = {field: getattr(validated, field) for field in type(validated).model_fields}
        return await self.fn(ctx, **kwargs)


def tool(
    *, name: str | None = None, description: str | None = None, write: bool = False
) -> Callable[[F], F]:
    """Mark an async function as an agent/MCP tool.

    The first parameter must be a ``ToolContext``; the remaining annotated parameters
    become the tool's validated input schema. Write tools are gated by human approval.
    """

    def decorator(fn: F) -> F:
        setattr(fn, _SPEC_ATTR, build_spec(fn, name=name, description=description, write=write))
        return fn

    return decorator


def build_spec(fn: ToolFn, *, name: str | None, description: str | None, write: bool) -> ToolSpec:
    tool_name = name or fn.__name__
    if not inspect.iscoroutinefunction(fn):
        raise ToolDefinitionError(f"tool {tool_name!r} must be an async function")
    doc = description or inspect.getdoc(fn) or ""
    summary = doc.strip().split("\n\n", 1)[0].replace("\n", " ").strip()
    if not summary:
        raise ToolDefinitionError(f"tool {tool_name!r} needs a description or docstring")

    hints = get_type_hints(fn, include_extras=True)
    params = list(inspect.signature(fn).parameters.values())
    if not params or hints.get(params[0].name) is not ToolContext:
        raise ToolDefinitionError(f"tool {tool_name!r}: first parameter must be a ToolContext")

    fields: dict[str, Any] = {}
    for param in params[1:]:
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            raise ToolDefinitionError(f"tool {tool_name!r}: *args/**kwargs are not supported")
        if param.name not in hints:
            raise ToolDefinitionError(f"tool {tool_name!r}: parameter {param.name!r} is untyped")
        default = ... if param.default is param.empty else param.default
        if not isinstance(default, FieldInfo):
            default = Field(default)
        fields[param.name] = (hints[param.name], default)

    input_model = create_model(
        f"{_camel(tool_name)}Input",
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )
    return ToolSpec(
        name=tool_name, description=summary, write=write, fn=fn, input_model=input_model
    )


def collect_tools(namespace: Mapping[str, Any]) -> list[ToolSpec]:
    """Return the tool specs of every decorated function found in a module namespace."""
    seen: dict[str, ToolSpec] = {}
    for obj in namespace.values():
        spec = getattr(obj, _SPEC_ATTR, None)
        if isinstance(spec, ToolSpec):
            if spec.name in seen and seen[spec.name].fn is not spec.fn:
                raise ToolDefinitionError(f"duplicate tool name {spec.name!r}")
            seen[spec.name] = spec
    return list(seen.values())


def _camel(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))


CORE_TOOL_NAMES = frozenset({"search_documents", "get_document", "create_alert"})
