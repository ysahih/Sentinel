import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import ApiToken, hash_token
from app.core.config import Settings
from app.llm.base import Message
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.main import create_app
from integrations.n8n.envfile import prepare, read_env
from tests.conftest import FIXTURE_PACKS_DIR
from tests.fakes import grounded_responder

TOKENS = [
    ApiToken(name=role, role=role, sha256=hash_token(f"{role}-token"))  # type: ignore[arg-type]
    for role in ("viewer", "operator", "approver")
]


def bearer(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {role}-token"}


def respond(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    """Plans one alert, then finishes; any other prompt gets a grounded answer."""
    title = (schema or {}).get("title")
    if title == "_Plan":
        return json.dumps({"steps": ["alert"]})
    if "action" in (schema or {}).get("properties", {}):
        done = any("create_alert" in m.content for m in messages if m.role != "system")
        if done:
            return json.dumps({"thought": "d", "action": "finish", "arguments": {}, "answer": "ok"})
        return json.dumps(
            {
                "thought": "a",
                "action": "create_alert",
                "arguments": {"severity": "low", "message": "check"},
            }
        )
    return grounded_responder(messages, schema)


@asynccontextmanager
async def secured(
    url: str, tokens: Sequence[ApiToken] = TOKENS, **overrides: Any
) -> AsyncIterator[AsyncClient]:
    app = create_app(
        Settings(
            env="test",
            database_url=url,
            packs_dirs=[FIXTURE_PACKS_DIR],
            api_tokens=list(tokens),
            **overrides,
        ),
        providers=Providers(chat=ScriptedChat(responder=respond), embedder=HashEmbedding(1024)),
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        yield client


async def upload(api: AsyncClient, role: str) -> int:
    response = await api.post(
        "/packs/dummy/documents",
        files={"file": ("n.md", b"# Garden\n\nWater the tomatoes.", "text/markdown")},
        data={"document_type": "note"},
        headers=bearer(role),
    )
    return response.status_code


async def test_tokens_and_roles(postgres_url: str, db_session: AsyncSession) -> None:
    async with secured(postgres_url) as api:
        assert (await api.get("/health")).status_code == 200
        refused = await api.get("/packs")
        assert refused.status_code == 401
        assert refused.json()["error"]["code"] == "unauthorized"
        assert (
            await api.get("/packs", headers={"Authorization": "Bearer nope"})
        ).status_code == 401
        assert (await api.get("/packs", headers=bearer("viewer"))).status_code == 200

        me = await api.get("/auth/me", headers=bearer("operator"))
        assert me.json() == {"name": "operator", "role": "operator", "authenticated": True}

        assert await upload(api, "viewer") == 403
        assert await upload(api, "operator") == 201
        docs = (await api.get("/packs/dummy/documents", headers=bearer("viewer"))).json()
        doc = docs[0]["id"]
        assert (
            await api.delete(f"/packs/dummy/documents/{doc}", headers=bearer("viewer"))
        ).status_code == 403
        assert (
            await api.delete(f"/packs/dummy/documents/{doc}", headers=bearer("operator"))
        ).status_code == 204


async def test_anonymous_role_can_be_granted(postgres_url: str, db_session: AsyncSession) -> None:
    async with secured(postgres_url, anonymous_role="viewer") as api:
        me = await api.get("/auth/me")
        assert me.json() == {"name": "anonymous", "role": "viewer", "authenticated": False}
        assert (await api.get("/packs")).status_code == 200
        assert await upload(api, "nobody") == 401  # a presented token must be valid


async def test_only_approvers_approve_and_the_reviewer_is_recorded(
    postgres_url: str, db_session: AsyncSession
) -> None:
    async with secured(postgres_url) as api:
        start = {"task": "raise an alert", "wait": True}
        assert (
            await api.post("/packs/dummy/agent/runs", json=start, headers=bearer("viewer"))
        ).status_code == 403
        run = (
            await api.post("/packs/dummy/agent/runs", json=start, headers=bearer("operator"))
        ).json()
        assert run["status"] == "awaiting_approval"

        approval = f"/agent/runs/{run['id']}/approval"
        body = {"approved": True, "comment": "fine", "wait": True}
        denied = await api.post(approval, json=body, headers=bearer("operator"))
        assert denied.status_code == 403
        done = (await api.post(approval, json=body, headers=bearer("approver"))).json()
        step = next(s for s in done["steps"] if s["kind"] == "approval")
        assert step["input"] == {"approved": True, "comment": "fine", "reviewer": "approver"}


async def test_n8n_tokens_relay_approvals_only_with_the_approver_one(
    postgres_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    """The tokens `make n8n-up` creates: the operator one cannot approve, the approver one is
    recorded as the reviewer."""
    env_path = tmp_path / ".env"
    example = tmp_path / ".env.example"
    example.write_text("")
    prepare(env_path, example)
    env = read_env(env_path)
    tokens = [ApiToken.model_validate(t) for t in json.loads(env["SENTINEL_API_TOKENS"])]
    operator = {"Authorization": f"Bearer {env['N8N_SENTINEL_OPERATOR_TOKEN']}"}
    approver = {"Authorization": f"Bearer {env['N8N_SENTINEL_APPROVER_TOKEN']}"}
    async with secured(postgres_url, tokens) as api:
        start = {"task": "raise an alert", "wait": True}
        run = (await api.post("/packs/dummy/agent/runs", json=start, headers=operator)).json()
        assert run["status"] == "awaiting_approval"

        approval = f"/agent/runs/{run['id']}/approval"
        body = {"approved": True, "comment": "Approved from the chat link", "wait": True}
        assert (await api.post(approval, json=body)).status_code == 401
        assert (await api.post(approval, json=body, headers=operator)).status_code == 403
        done = (await api.post(approval, json=body, headers=approver)).json()
        step = next(s for s in done["steps"] if s["kind"] == "approval")
        assert step["input"]["reviewer"] == "n8n-approver"
        assert done["status"] == "completed"


async def test_rate_limit_returns_retry_after(postgres_url: str, db_session: AsyncSession) -> None:
    async with secured(postgres_url, rate_limit_per_minute=2) as api:
        ask = {"question": "When to water?"}
        for _ in range(2):
            ok = await api.post("/packs/dummy/chat", json=ask, headers=bearer("viewer"))
            assert ok.status_code == 200
        limited = await api.post("/packs/dummy/chat", json=ask, headers=bearer("viewer"))
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(limited.headers["retry-after"]) <= 61
        # the window is per identity
        other = await api.post("/packs/dummy/chat", json=ask, headers=bearer("operator"))
        assert other.status_code == 200


async def test_security_headers(postgres_url: str, db_session: AsyncSession) -> None:
    async with secured(postgres_url) as api:
        health = await api.get("/health")
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"
        assert health.headers["referrer-policy"] == "no-referrer"
        assert "content-security-policy" not in health.headers
        ui = await api.get("/ui/")
        assert "frame-ancestors 'none'" in ui.headers["content-security-policy"]


@pytest.mark.parametrize(("role", "status"), [(None, 401), ("viewer", 403)])
async def test_mcp_endpoint_needs_operator(
    postgres_url: str, db_session: AsyncSession, role: str | None, status: int
) -> None:
    async with secured(postgres_url, mcp_http_enabled=True) as api:
        response = await api.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "accept": "application/json, text/event-stream",
                **(bearer(role) if role else {}),
            },
        )
        assert response.status_code == status
