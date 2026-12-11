from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import session_scope
from app.packs.registry import PackRegistry


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.sessionmaker):
        yield session


def get_pack_registry(request: Request) -> PackRegistry:
    registry: PackRegistry = request.app.state.packs
    return registry


SessionDep = Annotated[AsyncSession, Depends(get_session)]
PackRegistryDep = Annotated[PackRegistry, Depends(get_pack_registry)]
