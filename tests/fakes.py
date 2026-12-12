import json
import re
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
        chat=ScriptedChat(responder=grounded_responder), embedder=HashEmbedding(dimension)
    )


def grounded_responder(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    """Answers by quoting the first 40 characters of source S1, like a well-behaved model."""
    if (schema or {}).get("title") != "_LLMAnswer":
        return extraction_responder(messages, schema)
    match = re.search(r'<source id="S1"[^\n]*>\n(.*?)\n</source>', messages[-1].content, re.S)
    if match is None:
        return json.dumps({"answer": "", "found": False, "confidence": "high", "citations": []})
    quote = match.group(1)[:40]
    return json.dumps(
        {
            "answer": "Answer based on [S1].",
            "found": True,
            "confidence": "high",
            "citations": [{"source": "S1", "quote": quote}],
        }
    )


def fields_responder(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    """Extraction defaults overridden by ``key: value`` lines found in the document."""
    title = (schema or {}).get("title", "")
    if title == "_LLMAnswer":
        return grounded_responder(messages, schema)
    fields = dict(EXTRACTION_REPLIES.get(title, {}))
    document = messages[-1].content.split("<document>", 1)[-1]
    for key, value in re.findall(r"^(\w+): (.+)$", document, re.M):
        if key in fields:
            fields[key] = int(value) if value.isdigit() else value.strip()
    return json.dumps(fields)
