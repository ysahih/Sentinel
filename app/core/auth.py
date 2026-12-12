"""Bearer-token access control with three roles, and a per-identity rate limiter.

Tokens are configured as SHA-256 hashes (``SENTINEL_API_TOKENS``), so the plaintext never
sits in the environment of the server. Roles are ordered: an approver can do everything an
operator can, and an operator everything a viewer can.
"""

import hashlib
import hmac
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError, UnauthorizedError

Role = Literal["viewer", "operator", "approver"]
RANK: dict[Role, int] = {"viewer": 0, "operator": 1, "approver": 2}


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ApiToken(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, max_length=64)
    role: Role
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Principal:
    name: str
    role: Role
    authenticated: bool

    def require(self, role: Role) -> None:
        if RANK[self.role] < RANK[role]:
            raise ForbiddenError(f"this action needs the {role} role; {self.name} is {self.role}")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(
    tokens: list[ApiToken], anonymous_role: Role | None, authorization: str | None
) -> Principal:
    """Resolve the caller. A presented token must be valid; without one, the anonymous role
    applies, or the request is refused when there is none."""
    if authorization:
        scheme, _, credential = authorization.partition(" ")
        if scheme.lower() != "bearer" or not credential:
            raise UnauthorizedError("use an 'Authorization: Bearer <token>' header")
        digest = hash_token(credential.strip())
        for token in tokens:
            if hmac.compare_digest(token.sha256, digest):
                return Principal(token.name, token.role, authenticated=True)
        raise UnauthorizedError("unknown or revoked token")
    if anonymous_role is None:
        raise UnauthorizedError("an access token is required")
    return Principal("anonymous", anonymous_role, authenticated=False)


@dataclass
class RateLimiter:
    """Sliding one-minute window per key, in process memory (one replica)."""

    per_minute: int
    _hits: dict[str, deque[float]] = field(default_factory=dict)

    def check(self, key: str, now: float | None = None) -> None:
        if self.per_minute <= 0:
            return
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            retry_after = max(1, int(60 - (now - hits[0])) + 1)
            raise RateLimitedError(
                f"limit of {self.per_minute} requests per minute reached", retry_after
            )
        hits.append(now)
