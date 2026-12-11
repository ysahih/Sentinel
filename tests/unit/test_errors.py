from fastapi import FastAPI
from httpx import AsyncClient

from app.core.errors import NotFoundError


async def test_app_error_rendered_as_json(app: FastAPI, client: AsyncClient) -> None:
    @app.get("/boom")
    async def boom() -> None:
        raise NotFoundError("nothing here")

    resp = await client.get("/boom")
    assert resp.status_code == 404
    assert resp.json() == {"error": {"code": "not_found", "message": "nothing here"}}
