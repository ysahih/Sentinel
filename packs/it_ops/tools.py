import re
from collections import defaultdict
from datetime import date, timedelta
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.sdk import (
    DocumentRecord,
    Finding,
    PeriodError,
    ToolContext,
    ToolError,
    as_json,
    compare_documents,
    months_between,
    parse_period,
    tool,
)

from .schemas import IncidentRecord

RECURRENCE_WINDOW_DAYS = 90

Period = Annotated[
    str | None,
    Field(description="YYYY, YYYY-MM, YYYY-Qn, 'last N days' or 'YYYY-MM-DD..YYYY-MM-DD'"),
]


class IncidentSummary(BaseModel):
    incident_id: str
    title: str
    date: date
    service: str
    severity: str
    duration_minutes: int
    root_cause_category: str
    open_action_items: int
    document_id: str
    source: str


def _period(ctx: ToolContext, text: str | None) -> tuple[date, date] | None:
    try:
        return parse_period(text, today=ctx.today)
    except PeriodError as exc:
        raise ToolError(str(exc)) from exc


async def _incidents(
    ctx: ToolContext, *, service: str | None = None, period: str | None = None
) -> list[tuple[IncidentRecord, DocumentRecord]]:
    bounds = _period(ctx, period)
    out = []
    for record in await ctx.list_documents(document_type="postmortem"):
        if not record.extracted:
            continue
        incident = IncidentRecord.model_validate(record.extracted)
        if service and incident.service != service.strip().lower():
            continue
        if bounds and not bounds[0] <= incident.incident_date <= bounds[1]:
            continue
        out.append((incident, record))
    return sorted(out, key=lambda pair: pair[0].incident_date)


def _summary(incident: IncidentRecord, record: DocumentRecord) -> IncidentSummary:
    return IncidentSummary(
        incident_id=incident.incident_id,
        title=incident.title,
        date=incident.incident_date,
        service=incident.service,
        severity=incident.severity,
        duration_minutes=incident.duration_minutes,
        root_cause_category=incident.root_cause_category,
        open_action_items=sum(1 for a in incident.action_items if a.status != "done"),
        document_id=str(record.id),
        source=record.source_name,
    )


@tool()
async def list_incidents(
    ctx: ToolContext,
    service: Annotated[str | None, Field(description="Service name, e.g. payments-gateway")] = None,
    period: Period = None,
) -> list[IncidentSummary]:
    """List incidents from postmortems, optionally for one service and period."""
    return [_summary(i, r) for i, r in await _incidents(ctx, service=service, period=period)]


class GapReport(BaseModel):
    incident: dict[str, Any]
    runbook: dict[str, Any]
    gaps: list[Finding]
    verified_gaps: int


@tool()
async def compare_incident_to_runbook(
    ctx: ToolContext,
    incident_id: Annotated[str, Field(description="Postmortem id, e.g. PM-2026-034")],
    runbook_id: Annotated[str, Field(description="Runbook id, e.g. RB-001")],
) -> GapReport:
    """Compare what responders did in an incident with a runbook and list the gaps."""
    incident = await ctx.read_document(
        await ctx.find_document(incident_id, document_type="postmortem")
    )
    runbook = await ctx.read_document(await ctx.find_document(runbook_id, document_type="runbook"))
    gaps = await compare_documents(
        ctx,
        observed=incident,
        reference=runbook,
        instructions=(
            "The reference is an operational runbook; the observed document is an incident "
            "postmortem with a timeline. Report runbook steps, conditions, time limits and "
            "escalation rules that responders skipped, performed out of order, performed late "
            "or violated. Use the timeline to check time limits."
        ),
    )
    return GapReport(
        incident=incident.record.reference(),
        runbook=runbook.record.reference(),
        gaps=gaps,
        verified_gaps=sum(g.verified for g in gaps),
    )


class RecurringCause(BaseModel):
    root_cause_category: str
    occurrences: int
    incidents: list[IncidentSummary]
    shortest_gap_days: int
    within_window: bool = Field(description=f"Recurred within {RECURRENCE_WINDOW_DAYS} days")


@tool()
async def find_recurring_root_causes(
    ctx: ToolContext, period: Period = None
) -> list[RecurringCause]:
    """Find root-cause categories that occurred in more than one incident."""
    groups: dict[str, list[IncidentSummary]] = defaultdict(list)
    for incident, record in await _incidents(ctx, period=period):
        groups[incident.root_cause_category].append(_summary(incident, record))
    out = []
    for cause, items in groups.items():
        if len(items) < 2:
            continue
        gaps = [(b.date - a.date).days for a, b in pairwise(items)]
        out.append(
            RecurringCause(
                root_cause_category=cause,
                occurrences=len(items),
                incidents=items,
                shortest_gap_days=min(gaps),
                within_window=min(gaps) <= RECURRENCE_WINDOW_DAYS,
            )
        )
    return sorted(out, key=lambda c: (-c.occurrences, c.shortest_gap_days))


class ActionDraft(BaseModel):
    description: str
    owner_role: str = Field(description="Team or role, never a person's name")
    due_date: date
    priority: Literal["high", "medium", "low"]
    rationale: str = Field(description="Why this action closes the gap")
    policy_reference: str | None = Field(
        default=None, description="Policy clause the deadline comes from"
    )


class ActionDrafts(BaseModel):
    actions: list[ActionDraft] = Field(min_length=1, max_length=5)


@tool()
async def draft_postmortem_actions(
    ctx: ToolContext,
    gap: Annotated[str, Field(description="The gap or problem to address")],
    incident_id: Annotated[str | None, Field(description="Related postmortem id")] = None,
) -> ActionDrafts:
    """Draft structured corrective action items for a gap (draft only, nothing is saved)."""
    incident_text = ""
    if incident_id:
        record = await ctx.find_document(incident_id, document_type="postmortem")
        incident_text = f"Incident fields: {as_json(record.extracted)}\n"
    policies = await ctx.search(
        "postmortem action item deadline owner severity", document_types=["policy"], top_k=3
    )
    context = "\n\n".join(
        f"<document title='{h.document_title}'>\n{h.text}\n</document>" for h in policies
    )
    return await ctx.generate(
        ActionDrafts,
        instructions=(
            "You draft corrective action items for a blameless postmortem. Each action must be "
            "specific and verifiable, owned by a team or role (no personal names), and due "
            "within the deadline the policy sets for the incident's severity, counted from the "
            f"incident date. Today is {ctx.today.isoformat()}."
        ),
        content=f"{incident_text}Gap: {gap}\n\nPolicy excerpts:\n{context}",
    )


class SloMonth(BaseModel):
    month: str
    budget_minutes: float
    consumed_minutes: float
    consumed_percent: float
    status: Literal["ok", "warning", "breached"]
    incidents: list[IncidentSummary]


class SloReport(BaseModel):
    service: str
    slo_percent: float
    budget_minutes_per_30_days: float
    severity_weights: dict[str, float]
    months: list[SloMonth]
    policy: dict[str, Any]
    policy_quotes: list[str]


_BUDGET_ROW = re.compile(
    r"^(?P<service>[a-z0-9-]+)\s*\|\s*(?P<slo>[\d.]+)\s*%\s*\|\s*(?P<budget>[\d.]+)\s*minutes",
    re.MULTILINE,
)
_WEIGHT = re.compile(r"(SEV\d)(?:\s+and\s+(SEV\d))?\s*:\s*\**\s*(\d+\s*%|not counted)", re.I)


def _weights(text: str) -> tuple[dict[str, float], list[str]]:
    weights: dict[str, float] = {}
    quotes = []
    for line in text.splitlines():
        for m in _WEIGHT.finditer(line):
            raw = m[3].lower()
            value = 0.0 if raw == "not counted" else float(raw.rstrip("% ")) / 100
            for severity in filter(None, (m[1], m[2])):
                weights[severity.upper()] = value
            quotes.append(line.strip().lstrip("-* ").strip())
    return weights, quotes


@tool()
async def check_slo_breach(
    ctx: ToolContext,
    service: Annotated[str, Field(description="Service name, e.g. payments-gateway")],
    period: Period = None,
) -> SloReport:
    """Compute a service's error-budget consumption per calendar month from the SLO policy."""
    service = service.strip().lower()
    for policy in await ctx.list_documents(document_type="policy"):
        text = (await ctx.read_document(policy)).text
        row = next((m for m in _BUDGET_ROW.finditer(text) if m["service"] == service), None)
        if row is not None:
            break
    else:
        raise ToolError(f"no SLO found for service {service!r} in the policy documents")
    weights, weight_quotes = _weights(text)
    if not weights:
        raise ToolError("the SLO policy does not state how incident durations are counted")

    bounds = _period(ctx, period) or (ctx.today - timedelta(days=90), ctx.today)
    incidents = await _incidents(ctx, service=service)
    budget = float(row["budget"])
    months = []
    for year, month in months_between(*bounds):
        in_month = [
            (i, r)
            for i, r in incidents
            if (i.incident_date.year, i.incident_date.month) == (year, month)
        ]
        consumed = sum(i.duration_minutes * weights.get(i.severity, 0.0) for i, _ in in_month)
        percent = round(100 * consumed / budget, 1)
        months.append(
            SloMonth(
                month=f"{year}-{month:02d}",
                budget_minutes=budget,
                consumed_minutes=round(consumed, 1),
                consumed_percent=percent,
                status="breached" if percent > 100 else "warning" if percent >= 75 else "ok",
                incidents=[_summary(i, r) for i, r in in_month],
            )
        )
    return SloReport(
        service=service,
        slo_percent=float(row["slo"]),
        budget_minutes_per_30_days=budget,
        severity_weights=weights,
        months=months,
        policy=policy.reference(),
        policy_quotes=[row.group(0).strip(), *weight_quotes],
    )
