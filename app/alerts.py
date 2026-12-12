"""Alerts: recording them, and evaluating a pack's declarative rules against a document."""

import logging
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Alert, Document
from app.packs.manifest import AlertRule, MatchRule, RecurrenceRule, ThresholdRule

logger = logging.getLogger(__name__)

AlertSource = Literal["rule", "agent", "manual"]
AlertStatus = Literal["open", "acknowledged", "resolved"]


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


class _Blank(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "?"


def format_message(template: str, fields: Mapping[str, Any]) -> str:
    return template.format_map(_Blank({k: "?" if v is None else v for k, v in fields.items()}))


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.casefold() == b.casefold()
    return bool(a == b)


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def matches(rule: MatchRule | ThresholdRule, value: Any) -> bool:
    if value is None:
        return False
    if isinstance(rule, MatchRule):
        return any(_same(value, expected) for expected in rule.values)
    return isinstance(value, int | float) and not isinstance(value, bool) and value >= rule.min


def _reference_date(rule: RecurrenceRule, document: Document) -> date | None:
    if rule.date_field is None:
        return document.created_at.date() if document.created_at else date.today()
    return _as_date((document.extracted or {}).get(rule.date_field))


async def find_recurrence(
    session: AsyncSession, rule: RecurrenceRule, document: Document
) -> Document | None:
    """The closest other document of the pack sharing the field value inside the window."""
    fields = document.extracted or {}
    value = fields.get(rule.field)
    anchor = _reference_date(rule, document)
    if value is None or anchor is None:
        return None
    others = await session.scalars(
        select(Document).where(
            Document.pack == document.pack,
            Document.id != document.id,
            Document.extraction_status == "ok",
            Document.extracted[rule.field].astext == str(value),
        )
    )
    best: tuple[int, Document] | None = None
    for other in others:
        when = _reference_date(rule, other)
        if when is None:
            continue
        gap = abs((anchor - when).days)
        if gap <= rule.window_days and (best is None or gap < best[0]):
            best = (gap, other)
    return best[1] if best else None


async def _fires(session: AsyncSession, rule: AlertRule, document: Document) -> bool:
    if isinstance(rule, RecurrenceRule):
        return await find_recurrence(session, rule, document) is not None
    return matches(rule, (document.extracted or {}).get(rule.field))


async def evaluate_rules(
    session: AsyncSession, rules: list[AlertRule], document: Document
) -> list[Alert]:
    """Raise one alert per firing rule; a rule never fires twice for the same document."""
    if document.extraction_status != "ok" or not document.extracted:
        return []
    created: list[Alert] = []
    for rule in rules:
        if not await _fires(session, rule, document):
            continue
        statement = (
            insert(Alert)
            .values(
                id=uuid.uuid4(),
                pack=document.pack,
                severity=rule.severity,
                message=format_message(rule.message, document.extracted),
                source="rule",
                rule_id=rule.id,
                document_id=document.id,
                status="open",
            )
            .on_conflict_do_nothing(
                index_elements=["rule_id", "document_id"], index_where=text("source = 'rule'")
            )
            .returning(Alert.id)
        )
        alert_id = await session.scalar(statement)
        if alert_id is not None:
            alert = await session.get(Alert, alert_id)
            if alert is not None:
                created.append(alert)
                logger.info(
                    "alert raised",
                    extra={"pack": document.pack, "rule": rule.id, "alert_id": str(alert_id)},
                )
    await session.commit()
    return created
