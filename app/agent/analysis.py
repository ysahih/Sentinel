"""Generic document-against-reference gap analysis with verified quotes."""

from typing import Literal

from pydantic import BaseModel, Field

from app.agent.context import DocumentText, ToolContext
from app.retrieval.citations import quote_in_source

MAX_CHARS = 9_000


class _Finding(BaseModel):
    requirement: str = Field(description="What the reference document requires, in one sentence")
    observed: str = Field(description="What the observed document shows instead")
    severity: Literal["high", "medium", "low"]
    reference_quote: str = Field(description="Verbatim quote from the reference document")
    observed_quote: str | None = Field(
        default=None, description="Verbatim quote from the observed document, if any"
    )


class _Findings(BaseModel):
    findings: list[_Finding]


class Evidence(BaseModel):
    document_id: str
    title: str
    page: int | None
    quote: str
    verified: bool


class Finding(BaseModel):
    requirement: str
    observed: str
    severity: Literal["high", "medium", "low"]
    reference: Evidence
    evidence: Evidence | None
    verified: bool


async def compare_documents(
    ctx: ToolContext, *, observed: DocumentText, reference: DocumentText, instructions: str
) -> list[Finding]:
    """List requirements of ``reference`` that ``observed`` shows were not met.

    Quotes are checked against both texts; ``verified`` is true only when the reference
    quote, and the observed quote if given, are found verbatim.
    """
    content = (
        f'<document role="reference" title="{reference.record.title}">\n'
        f"{reference.text[:MAX_CHARS]}\n</document>\n\n"
        f'<document role="observed" title="{observed.record.title}">\n'
        f"{observed.text[:MAX_CHARS]}\n</document>"
    )
    system = (
        "You compare an observed document against a reference document and list gaps: "
        "requirements of the reference that the observed document shows were not met, met "
        "late, or not addressed. Only report gaps supported by the text. Quote both documents "
        "verbatim (short quotes, copied exactly). Do not report requirements that were met.\n\n"
        f"{instructions}"
    )
    result = await ctx.generate(_Findings, instructions=system, content=content)
    findings = []
    for item in result.findings:
        ref_ok = quote_in_source(item.reference_quote, reference.text)
        reference_evidence = Evidence(
            document_id=str(reference.record.id),
            title=reference.record.title,
            page=reference.locate(item.reference_quote),
            quote=item.reference_quote,
            verified=ref_ok,
        )
        evidence = None
        obs_ok = True
        if item.observed_quote:
            obs_ok = quote_in_source(item.observed_quote, observed.text)
            evidence = Evidence(
                document_id=str(observed.record.id),
                title=observed.record.title,
                page=observed.locate(item.observed_quote),
                quote=item.observed_quote,
                verified=obs_ok,
            )
        findings.append(
            Finding(
                requirement=item.requirement,
                observed=item.observed,
                severity=item.severity,
                reference=reference_evidence,
                evidence=evidence,
                verified=ref_ok and obs_ok,
            )
        )
    return findings
