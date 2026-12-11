import uuid
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Alert

AlertSource = Literal["rule", "agent", "manual"]


async def record_alert(
    session: AsyncSession,
    *,
    pack: str,
    severity: str,
    message: str,
    source: AlertSource,
    rule_id: str | None = None,
    document_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
) -> Alert:
    alert = Alert(
        pack=pack,
        severity=severity,
        message=message,
        source=source,
        rule_id=rule_id,
        document_id=document_id,
        run_id=run_id,
        status="open",
    )
    session.add(alert)
    await session.flush()
    return alert
