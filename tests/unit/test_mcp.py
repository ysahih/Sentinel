from typing import Any, cast

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from app.agent.tools import CORE_TOOL_NAMES
from app.mcp.server import _parse_uri, build_server, build_tools, fixed_lifespan
from app.packs.registry import PackRegistry
from app.runtime import Runtime
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR

REGISTRY = PackRegistry.discover([PACKS_DIR, FIXTURE_PACKS_DIR], CORE_TOOL_NAMES)


def test_tool_catalogue_is_namespaced_and_read_only() -> None:
    tools = build_tools(REGISTRY)
    assert "it-ops__check_slo_breach" in tools
    assert "qhse__check_procedure_outdated" in tools
    assert "dummy__echo_topic" in tools
    for pack in ("it-ops", "qhse", "dummy"):
        for suffix in ("search_documents", "get_document", "ask", "run_agent"):
            assert f"{pack}__{suffix}" in tools
    assert not any(name.endswith("create_alert") for name in tools)
    assert "get_agent_run" in tools
    for tool in tools.values():
        described = tool.describe()
        assert described.annotations is not None
        assert described.annotations.read_only_hint is True
        assert len(described.name) <= 64
        assert described.input_schema["type"] == "object"
    assert tools["qhse__list_incidents"].describe().description.startswith("[QHSE Compliance]")


@pytest.fixture
def server() -> Any:
    return build_server(REGISTRY, fixed_lifespan(cast(Runtime, object())))


async def test_list_tools_over_mcp(server: Any) -> None:
    async with Client(server) as client:
        listed = await client.list_tools()
        assert client.server_info is not None
        assert client.server_info.name == "sentinel"
        assert "approve" in (client.instructions or "")
    names = {t.name for t in listed.tools}
    assert names == set(build_tools(REGISTRY))
    slo = next(t for t in listed.tools if t.name == "it-ops__check_slo_breach")
    assert slo.input_schema["required"] == ["service"]


async def test_unknown_tool_and_bad_arguments_are_tool_errors(server: Any) -> None:
    async with Client(server) as client:
        unknown = await client.call_tool("nope", {})
        bad = await client.call_tool("it-ops__check_slo_breach", {"unexpected": 1})
    assert unknown.is_error
    assert "unknown tool" in unknown.content[0].text  # type: ignore[union-attr]
    assert bad.is_error
    assert "invalid arguments" in bad.content[0].text  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "uri",
    ["http://x", "sentinel://it-ops/other/1", "sentinel://it-ops/documents/not-a-uuid"],
)
def test_parse_uri_rejects(uri: str) -> None:
    with pytest.raises(MCPError, match="unknown resource"):
        _parse_uri(uri)
