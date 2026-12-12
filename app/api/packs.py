from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import PackRegistryDep, Viewer
from app.packs.loader import Pack
from app.packs.manifest import AlertRule, DocumentType

router = APIRouter(prefix="/packs", tags=["packs"], dependencies=[Viewer])


class ToolInfo(BaseModel):
    name: str
    description: str
    write: bool
    input_schema: dict[str, Any]


class PackSummary(BaseModel):
    name: str
    title: str
    version: str
    description: str
    languages: list[str]
    document_types: list[DocumentType]
    filters: list[str]
    tools: list[str]


class PackDetail(PackSummary):
    extraction_schema: dict[str, Any] | None
    extraction_applies_to: list[str]
    alerts: list[AlertRule]
    tool_details: list[ToolInfo]


def _summary_fields(pack: Pack) -> dict[str, Any]:
    m = pack.manifest
    return {
        "name": m.name,
        "title": m.title,
        "version": m.version,
        "description": m.description,
        "languages": list(m.languages),
        "document_types": m.document_types,
        "filters": m.filters,
        "tools": sorted(pack.tools),
    }


@router.get("")
async def list_packs(registry: PackRegistryDep) -> list[PackSummary]:
    return [PackSummary(**_summary_fields(pack)) for pack in registry]


@router.get("/{pack_name}")
async def get_pack(pack_name: str, registry: PackRegistryDep) -> PackDetail:
    pack = registry.get(pack_name)
    extraction = pack.manifest.extraction
    return PackDetail(
        **_summary_fields(pack),
        extraction_schema=(
            pack.extraction_model.model_json_schema() if pack.extraction_model else None
        ),
        extraction_applies_to=list(extraction.applies_to) if extraction else [],
        alerts=pack.manifest.alerts,
        tool_details=[
            ToolInfo(
                name=spec.name,
                description=spec.description,
                write=spec.write,
                input_schema=spec.input_schema(),
            )
            for spec in sorted(pack.tools.values(), key=lambda s: s.name)
        ],
    )
