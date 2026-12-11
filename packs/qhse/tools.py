import re
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.sdk import (
    DocumentRecord,
    DocumentText,
    Finding,
    PeriodError,
    ToolContext,
    ToolError,
    as_json,
    compare_documents,
    parse_period,
    tool,
)

from .schemas import IncidentReportFields

Period = Annotated[
    str | None,
    Field(description="YYYY, YYYY-MM, YYYY-Qn, 'last N days' or 'YYYY-MM-DD..YYYY-MM-DD'"),
]


class IncidentSummary(BaseModel):
    report_id: str
    date: date
    site: str
    severity: int
    category: str
    lost_time: bool
    document_id: str
    title: str
    source: str


@tool()
async def list_incidents(
    ctx: ToolContext,
    site: Annotated[str | None, Field(description="Site: bellerive, montclar or hautval")] = None,
    period: Period = None,
) -> list[IncidentSummary]:
    """List incident reports, optionally for one site and period."""
    try:
        bounds = parse_period(period, today=ctx.today)
    except PeriodError as exc:
        raise ToolError(str(exc)) from exc
    out = []
    for record in await ctx.list_documents(document_type="incident_report"):
        if not record.extracted:
            continue
        fields = IncidentReportFields.model_validate(record.extracted)
        if site and fields.site != site.strip().lower():
            continue
        if bounds and not bounds[0] <= fields.incident_date <= bounds[1]:
            continue
        out.append(_summary(fields, record))
    return sorted(out, key=lambda i: i.date)


def _summary(fields: IncidentReportFields, record: DocumentRecord) -> IncidentSummary:
    return IncidentSummary(
        report_id=fields.report_id,
        date=fields.incident_date,
        site=fields.site,
        severity=fields.severity,
        category=fields.category,
        lost_time=fields.lost_time,
        document_id=str(record.id),
        title=record.title,
        source=record.source_name,
    )


class GapReport(BaseModel):
    incident: dict[str, Any]
    procedure: dict[str, Any]
    gaps: list[Finding]
    verified_gaps: int


@tool()
async def compare_incident_to_procedure(
    ctx: ToolContext,
    incident_id: Annotated[str, Field(description="Incident report id, e.g. INC-2026-012")],
    procedure_id: Annotated[str, Field(description="Procedure id, e.g. PRO-SST-01")],
) -> GapReport:
    """Compare what happened in an incident with a procedure and list the deviations."""
    incident = await ctx.read_document(
        await ctx.find_document(incident_id, document_type="incident_report")
    )
    procedure = await ctx.read_document(
        await ctx.find_document(procedure_id, document_type="procedure")
    )
    gaps = await compare_documents(
        ctx,
        observed=incident,
        reference=procedure,
        instructions=(
            "The reference is a controlled health, safety or quality procedure; the observed "
            "document is an incident report. Report procedure requirements (controls, "
            "verifications, permits, equipment, time limits, records) that the report shows "
            "were not applied, applied late or applied incorrectly."
        ),
    )
    return GapReport(
        incident=incident.record.reference(),
        procedure=procedure.record.reference(),
        gaps=gaps,
        verified_gaps=sum(g.verified for g in gaps),
    )


class CapaAction(BaseModel):
    action: str = Field(description="Specific, verifiable action")
    type: Literal["corrective", "preventive"]
    owner_role: str = Field(description="Role or function, never a person's name")
    deadline: date
    justification: str = Field(description="Why this action addresses the root cause")


class CapaPlan(BaseModel):
    actions: list[CapaAction] = Field(min_length=1, max_length=5)


@tool()
async def draft_capa(
    ctx: ToolContext,
    gap: Annotated[str, Field(description="The deviation or nonconformity to address")],
    incident_id: Annotated[str | None, Field(description="Related incident report id")] = None,
) -> CapaPlan:
    """Draft a corrective and preventive action plan for a gap (draft only, nothing is saved)."""
    incident = ""
    if incident_id:
        record = await ctx.find_document(incident_id, document_type="incident_report")
        incident = f"Incident fields: {as_json(record.extracted)}\n"
    rules = await ctx.search(
        f"corrective action deadline responsible {gap}",
        document_types=["procedure"],
        top_k=3,
    )
    context = "\n\n".join(
        f"<document title='{h.document_title}'>\n{h.text}\n</document>" for h in rules
    )
    return await ctx.generate(
        CapaPlan,
        instructions=(
            "You draft a CAPA plan (corrective and preventive actions) in the style of "
            "ISO 45001 §10.2 / ISO 9001 §10.2. Include at least one corrective action that "
            "removes the immediate cause and one preventive action that stops recurrence. "
            "Owners are roles, never personal names. Deadlines must follow any time limit "
            f"stated in the procedure excerpts. Today is {ctx.today.isoformat()}. Write in the "
            "language of the gap description."
        ),
        content=f"{incident}Gap: {gap}\n\nProcedure excerpts:\n{context}",
    )


class OutdatedReport(BaseModel):
    procedure: dict[str, Any]
    regulation: dict[str, Any]
    procedure_effective: date | None
    regulation_applicable: date | None
    predates_regulation: bool | None
    gaps: list[Finding]
    verified_gaps: int
    outdated: bool = Field(
        description="True when the procedure predates the regulation and has verified gaps"
    )


_DATE_ROW = r"^(?:{labels})\s*\|\s*(\d{{4}}-\d{{2}}-\d{{2}})"
_EFFECTIVE = re.compile(
    _DATE_ROW.format(labels="Date d'application|Effective date|Date de mise à jour"),
    re.MULTILINE | re.IGNORECASE,
)
_APPLICABLE = re.compile(
    _DATE_ROW.format(labels="Entrée en vigueur|Applicable from|Date d'application"),
    re.MULTILINE | re.IGNORECASE,
)


def _date(pattern: re.Pattern[str], document: DocumentText) -> date | None:
    match = pattern.search(document.text)
    return date.fromisoformat(match.group(1)) if match else None


@tool()
async def check_procedure_outdated(
    ctx: ToolContext,
    procedure_id: Annotated[str, Field(description="Procedure id, e.g. PRO-SST-01")],
    regulation_id: Annotated[str, Field(description="Regulation id, e.g. REG-01")],
) -> OutdatedReport:
    """Check whether a procedure still meets a regulation's requirements."""
    procedure = await ctx.read_document(
        await ctx.find_document(procedure_id, document_type="procedure")
    )
    regulation = await ctx.read_document(
        await ctx.find_document(regulation_id, document_type="regulation")
    )
    gaps = await compare_documents(
        ctx,
        observed=procedure,
        reference=regulation,
        instructions=(
            "The reference is a regulation; the observed document is an internal procedure. "
            "Report regulatory requirements (frequencies, records, verifications, training, "
            "equipment) that the procedure is missing, states less strictly, or contradicts."
        ),
    )
    effective = _date(_EFFECTIVE, procedure)
    applicable = _date(_APPLICABLE, regulation)
    predates = effective < applicable if effective and applicable else None
    verified = sum(g.verified for g in gaps)
    return OutdatedReport(
        procedure=procedure.record.reference(),
        regulation=regulation.record.reference(),
        procedure_effective=effective,
        regulation_applicable=applicable,
        predates_regulation=predates,
        gaps=gaps,
        verified_gaps=verified,
        outdated=predates is not False and verified > 0,
    )
