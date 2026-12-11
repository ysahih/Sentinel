from httpx import AsyncClient

from app import __version__


async def test_liveness(client: AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


async def test_readiness_reports_degraded_when_db_unreachable(client: AsyncClient) -> None:
    resp = await client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "database": False, "pgvector": False}
