"""One path for every new document: index, extract, then check the pack's alert rules."""

from dataclasses import dataclass, field

from app.alerts import evaluate_rules
from app.db.models import Alert
from app.ingestion.pipeline import Ingestor, IngestResult
from app.packs.loader import Pack


@dataclass(frozen=True)
class ProcessResult:
    ingest: IngestResult
    alerts: list[Alert] = field(default_factory=list)


async def process_document(
    ingestor: Ingestor,
    pack: Pack,
    *,
    filename: str,
    content: bytes,
    document_type: str,
    force: bool = False,
) -> ProcessResult:
    result = await ingestor.ingest(
        pack, filename=filename, content=content, document_type=document_type, force=force
    )
    if result.outcome == "unchanged":
        return ProcessResult(result)
    alerts = await evaluate_rules(ingestor.session, pack.manifest.alerts, result.document)
    return ProcessResult(result, alerts)
