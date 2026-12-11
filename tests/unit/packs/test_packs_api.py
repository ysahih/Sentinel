import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.tools import ToolContext
from app.core.config import Settings
from app.main import create_app
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR


async def test_list_repo_packs(client: AsyncClient) -> None:
    resp = await client.get("/packs")
    assert resp.status_code == 200
    body = resp.json()
    assert [p["name"] for p in body] == ["it-ops", "qhse"]
    it_ops = body[0]
    assert it_ops["languages"] == ["en", "fr"]
    assert {t["name"] for t in it_ops["document_types"]} == {
        "runbook",
        "postmortem",
        "policy",
        "architecture",
    }
    assert it_ops["filters"] == ["service", "severity", "root_cause_category"]


async def test_pack_detail_includes_schema_and_alerts(client: AsyncClient) -> None:
    resp = await client.get("/packs/qhse")
    assert resp.status_code == 200
    body = resp.json()
    assert body["extraction_applies_to"] == ["incident_report"]
    assert "site" in body["extraction_schema"]["properties"]
    assert [a["id"] for a in body["alerts"]] == ["severe-incident", "known-major-risk"]


async def test_unknown_pack_returns_404(client: AsyncClient) -> None:
    resp = await client.get("/packs/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


@pytest.fixture
async def dropin_client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    """A pack copied into an arbitrary folder is served with no change to app/."""
    extra = tmp_path / "third_party_packs"
    shutil.copytree(FIXTURE_PACKS_DIR / "dummy", extra / "dummy")
    app = create_app(
        Settings(
            env="test",
            database_url="postgresql+asyncpg://u:p@127.0.0.1:1/none",
            packs_dirs=[PACKS_DIR, extra],
        )
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.app_state = app.state  # type: ignore[attr-defined]
        yield c


async def test_dropin_pack_is_discovered_served_and_runnable(dropin_client: AsyncClient) -> None:
    names = [p["name"] for p in (await dropin_client.get("/packs")).json()]
    assert names == ["dummy", "it-ops", "qhse"]

    detail = (await dropin_client.get("/packs/dummy")).json()
    tools = {t["name"]: t for t in detail["tool_details"]}
    assert tools["flag_note"]["write"] is True
    assert tools["echo_topic"]["input_schema"]["properties"]["topic"]["description"] == (
        "Topic to echo"
    )

    pack = dropin_client.app_state.packs.get("dummy")  # type: ignore[attr-defined]
    ctx = ToolContext(pack="dummy", session=None)  # type: ignore[arg-type]
    result = await pack.tools["echo_topic"].invoke(ctx, {"topic": "ab", "times": 2})
    assert result.model_dump() == {"topic": "dummy:abab", "priority": 2}
