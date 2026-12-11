"""Tools available to every pack."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.agent.context import ToolContext
from app.agent.tools import CORE_TOOL_NAMES, ToolSpec, collect_tools, tool
from app.alerts import record_alert


class SearchResultItem(BaseModel):
    document_id: str
    title: str
    source: str
    document_type: str
    page: int | None
    section: str
    text: str


@tool()
async def search_documents(
    ctx: ToolContext,
    query: Annotated[str, Field(description="Natural-language search query (FR or EN)")],
    document_types: Annotated[
        list[str] | None, Field(description="Restrict to these document types")
    ] = None,
    filters: Annotated[
        dict[str, Any] | None,
        Field(description="Filters on extracted fields declared by the pack, e.g. {'x': 'y'}"),
    ] = None,
    top_k: Annotated[int, Field(ge=1, le=12)] = 5,
) -> list[SearchResultItem]:
    """Search the pack's documents and return the most relevant passages."""
    hits = await ctx.search(query, document_types=document_types, fields=filters, top_k=top_k)
    return [
        SearchResultItem(
            document_id=str(h.document_id),
            title=h.document_title,
            source=h.source_name,
            document_type=h.document_type,
            page=h.page,
            section=" > ".join(h.section_path),
            text=h.text,
        )
        for h in hits
    ]


class DocumentContent(BaseModel):
    document_id: str
    title: str
    source: str
    document_type: str
    extracted: dict[str, Any] | None
    pages: list[dict[str, Any]]


@tool()
async def get_document(
    ctx: ToolContext,
    document: Annotated[str, Field(description="Document id, file name or identifier")],
    pages: Annotated[list[int] | None, Field(description="Only these pages (PDF)")] = None,
) -> DocumentContent:
    """Read a document's text (optionally some pages) and its extracted fields."""
    content = await ctx.read_document(document, pages=pages)
    record = content.record
    return DocumentContent(
        document_id=str(record.id),
        title=record.title,
        source=record.source_name,
        document_type=record.document_type,
        extracted=record.extracted,
        pages=[{"page": p.page, "text": p.text} for p in content.pages],
    )


class AlertCreated(BaseModel):
    alert_id: str
    severity: str
    message: str


@tool(write=True)
async def create_alert(
    ctx: ToolContext,
    severity: Literal["info", "low", "medium", "high", "critical"],
    message: Annotated[str, Field(min_length=3, max_length=1000)],
    document: Annotated[str | None, Field(description="Related document id or name")] = None,
) -> AlertCreated:
    """Raise an alert for the team. Requires human approval."""
    document_id = (await ctx.find_document(document)).id if document else None
    alert = await record_alert(
        ctx.session,
        pack=ctx.pack.name,
        severity=severity,
        message=message,
        source="agent",
        document_id=document_id,
        run_id=ctx.run_id,
    )
    await ctx.session.commit()
    return AlertCreated(alert_id=str(alert.id), severity=severity, message=message)


CORE_TOOLS: dict[str, ToolSpec] = {spec.name: spec for spec in collect_tools(globals())}
assert set(CORE_TOOLS) == CORE_TOOL_NAMES
