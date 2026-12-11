import json
from collections.abc import Sequence
from typing import Any

from app.llm.base import Message
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat

EXTRACTION_REPLIES: dict[str, dict[str, Any]] = {
    "IncidentRecord": {
        "incident_id": "PM-2026-034",
        "title": "Pool exhaustion",
        "incident_date": "2026-09-08",
        "service": "payments-gateway",
        "severity": "SEV2",
        "duration_minutes": 48,
        "root_cause_category": "configuration",
        "action_items": [],
    },
    "IncidentReportFields": {
        "report_id": "INC-2026-019",
        "incident_date": "2026-04-22",
        "site": "montclar",
        "severity": 3,
        "category": "machinery",
        "people_involved": ["maintenance technician"],
        "lost_time": True,
    },
    "NoteFields": {"topic": "groceries", "priority": 1},
}


def extraction_responder(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    title = (schema or {}).get("title", "")
    return json.dumps(EXTRACTION_REPLIES.get(title, {}))


def fake_providers(dimension: int = 1024) -> Providers:
    return Providers(
        chat=ScriptedChat(responder=extraction_responder), embedder=HashEmbedding(dimension)
    )
