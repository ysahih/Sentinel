"""Signed, idempotent webhooks that queue documents for background processing.

Signature: ``X-Sentinel-Signature: sha256=<hex>`` where the digest is
``HMAC-SHA256(secret, f"{X-Sentinel-Timestamp}." + raw_body)``. Requests older or newer than
the tolerance are refused, which bounds replays. ``Idempotency-Key`` makes retries safe: the
same key and body return the original job, the same key with another body is a conflict.
"""

import base64
import binascii
import hashlib
import hmac
import time
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.deps import PackDep, SessionDep, SettingsDep
from app.core.errors import (
    NotFoundError,
    PayloadTooLargeError,
    UnauthorizedError,
    ValidationFailedError,
)
from app.worker import queue

router = APIRouter(tags=["webhooks"])
SIGNATURE_PREFIX = "sha256="


class DocumentEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    document_type: str = Field(min_length=1, max_length=64)
    content_base64: str = Field(min_length=1)


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    pack: str
    kind: str
    source: str
    status: str
    attempts: int
    max_attempts: int
    error: str | None
    result: dict[str, Any] | None
    document_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class WebhookAccepted(BaseModel):
    duplicate: bool
    job: JobOut


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return SIGNATURE_PREFIX + digest.hexdigest()


def verify_signature(
    secret: str, timestamp: str | None, signature: str | None, body: bytes, tolerance_s: int
) -> None:
    if not timestamp or not signature:
        raise UnauthorizedError("missing X-Sentinel-Timestamp or X-Sentinel-Signature")
    try:
        sent_at = int(timestamp)
    except ValueError as exc:
        raise UnauthorizedError("X-Sentinel-Timestamp must be Unix seconds") from exc
    if abs(time.time() - sent_at) > tolerance_s:
        raise UnauthorizedError("timestamp outside the allowed window")
    if not hmac.compare_digest(sign(secret, timestamp, body), signature):
        raise UnauthorizedError("invalid signature")


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise PayloadTooLargeError("request body too large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise PayloadTooLargeError("request body too large")
    return bytes(body)


@router.post(
    "/packs/{pack}/webhooks/documents",
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"description": "Duplicate delivery; the original job is returned"}},
)
async def receive_document(
    pack: PackDep,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=200)],
    x_sentinel_timestamp: Annotated[str | None, Header()] = None,
    x_sentinel_signature: Annotated[str | None, Header()] = None,
) -> WebhookAccepted:
    if settings.webhook_secret is None:
        raise NotFoundError("webhooks are disabled: set SENTINEL_WEBHOOK_SECRET")
    max_bytes = int(settings.max_upload_mb * 1024 * 1024)
    body = await _read_body(request, limit=max_bytes * 4 // 3 + 4096)
    verify_signature(
        settings.webhook_secret.get_secret_value(),
        x_sentinel_timestamp,
        x_sentinel_signature,
        body,
        settings.webhook_tolerance_s,
    )
    try:
        event = DocumentEvent.model_validate_json(body)
        content = base64.b64decode(event.content_base64, validate=True)
    except (ValidationError, binascii.Error, ValueError) as exc:
        raise ValidationFailedError(f"invalid webhook body: {exc}") from exc
    if len(content) > max_bytes:
        raise PayloadTooLargeError(f"file exceeds the {settings.max_upload_mb:g} MB limit")
    declared = {t.name for t in pack.manifest.document_types}
    if event.document_type not in declared:
        raise ValidationFailedError(
            f"document_type {event.document_type!r} is not declared by pack {pack.name!r}"
        )
    enqueued = await queue.enqueue(
        session,
        pack=pack.name,
        kind=queue.INGEST,
        source="webhook",
        dedup_key=f"webhook:{idempotency_key}",
        payload={
            "filename": event.filename.rsplit("/", 1)[-1],
            "document_type": event.document_type,
        },
        content=content,
        max_attempts=settings.worker_max_attempts,
    )
    if not enqueued.created:
        response.status_code = status.HTTP_200_OK
    return WebhookAccepted(duplicate=not enqueued.created, job=JobOut.model_validate(enqueued.job))
