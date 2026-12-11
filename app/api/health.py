import logging
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.api.deps import SessionDep

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"
    version: str = __version__


class Readiness(BaseModel):
    status: Literal["ok", "degraded"]
    database: bool
    pgvector: bool


@router.get("/health")
async def health() -> Liveness:
    return Liveness()


@router.get("/health/ready")
async def ready(session: SessionDep, response: Response) -> Readiness:
    database = pgvector = False
    try:
        await session.execute(text("SELECT 1"))
        database = True
        result = await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
        pgvector = result.scalar_one_or_none() is not None
    except (SQLAlchemyError, OSError):
        logger.exception("readiness check failed")
    ok = database and pgvector
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(status="ok" if ok else "degraded", database=database, pgvector=pgvector)
