from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import PrincipalDep
from app.core.auth import Role

router = APIRouter(tags=["auth"])


class Me(BaseModel):
    name: str
    role: Role
    authenticated: bool


@router.get("/auth/me")
async def me(principal: PrincipalDep) -> Me:
    """Who the caller is: the token's name and role, or the anonymous role."""
    return Me(name=principal.name, role=principal.role, authenticated=principal.authenticated)
