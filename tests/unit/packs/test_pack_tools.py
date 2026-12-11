"""Pack tools against an in-memory document store (no database, scripted LLM)."""

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import BaseModel

from app.agent.context import DocumentRecord, DocumentText, PageText, ToolContext, ToolError
from app.agent.tools import CORE_TOOL_NAMES
from app.llm.fake import ScriptedChat
from app.packs.loader import Pack
from app.packs.registry import PackRegistry
from app.retrieval.search import SearchHit
from tests.conftest import PACKS_DIR

TODAY = date(2026, 12, 11)
REGISTRY = PackRegistry.discover([PACKS_DIR], CORE_TOOL_NAMES)

SLO_POLICY = """Service | Availability SLO | Error budget per 30 days
payments-gateway | 99.95 % | 21.6 minutes
catalog-search | 99.9 % | 43.2 minutes

Downtime is derived from incident customer-impact durations recorded in postmortems:

- SEV1 and SEV2: 100 % of the impact duration counts against the error budget.
- SEV3: 50 % of the impact duration counts (degraded but available).
- SEV4: not counted."""


@dataclass
class StoredDoc:
    record: DocumentRecord
    text: str


def stored(name: str, document_type: str, text: str = "", **extracted: Any) -> StoredDoc:
    record = DocumentRecord(
        id=uuid.uuid4(),
        title=name,
        source_name=f"{name}.pdf",
        document_type=document_type,
        extracted=extracted or None,
        page_count=1,
    )
    return StoredDoc(record, text or f"{name} body")


@dataclass
class FakeContext(ToolContext):
    docs: list[StoredDoc] = field(default_factory=list)
    searches: list[str] = field(default_factory=list)

    async def list_documents(
        self, *, document_type: str | None = None, fields: Mapping[str, Any] | None = None
    ) -> list[DocumentRecord]:
        return [d.record for d in self.docs if document_type in (None, d.record.document_type)]

    async def find_document(
        self, reference: str, *, document_type: str | None = None
    ) -> DocumentRecord:
        for d in self.docs:
            if reference in d.record.title and document_type in (None, d.record.document_type):
                return d.record
        raise ToolError(f"no document matches {reference!r}")

    async def read_document(
        self, document: DocumentRecord | str, *, pages: Sequence[int] | None = None
    ) -> DocumentText:
        record = document if isinstance(document, DocumentRecord) else None
        text = next(d.text for d in self.docs if record is None or d.record.id == record.id)
        assert record is not None
        return DocumentText(record=record, pages=[PageText(page=1, text=text)])

    async def search(
        self,
        query: str,
        *,
        document_types: Sequence[str] | None = None,
        fields: Mapping[str, Any] | None = None,
        top_k: int = 6,
    ) -> list[SearchHit]:
        self.searches.append(query)
        return [
            SearchHit(
                chunk_id=uuid.uuid4(),
                document_id=d.record.id,
                document_title=d.record.title,
                source_name=d.record.source_name,
                document_type=d.record.document_type,
                page=1,
                page_end=None,
                section_path=[],
                text=d.text,
                score=1.0,
            )
            for d in self.docs
            if not document_types or d.record.document_type in document_types
        ][:top_k]


def pm(
    incident_id: str, day: str, service: str, severity: str, minutes: int, cause: str
) -> StoredDoc:
    return stored(
        incident_id,
        "postmortem",
        incident_id=incident_id,
        title=f"{service} incident",
        incident_date=day,
        service=service,
        severity=severity,
        duration_minutes=minutes,
        root_cause_category=cause,
        action_items=[
            {"description": "fix", "owner_role": "SRE", "status": "done"},
            {"description": "test", "owner_role": "SRE", "status": "open"},
        ],
    )


IT_DOCS = [
    pm("PM-2026-034", "2026-09-08", "payments-gateway", "SEV2", 48, "configuration"),
    pm("PM-2026-044", "2026-10-09", "payments-gateway", "SEV1", 62, "deployment"),
    pm("PM-2026-050", "2026-10-20", "payments-gateway", "SEV3", 10, "capacity"),
    pm("PM-2026-051", "2026-10-25", "payments-gateway", "SEV4", 300, "capacity"),
    pm("PM-2026-055", "2026-11-24", "payments-gateway", "SEV2", 41, "configuration"),
    pm("PM-2026-031", "2026-03-02", "catalog-search", "SEV3", 30, "configuration"),
    stored("POL-001 SLO", "policy", SLO_POLICY),
    stored(
        "RB-001 Pool exhaustion", "runbook", "Step 1. Page the database on-call within 10 minutes."
    ),
]


def it_ops(
    chat: ScriptedChat | None = None, docs: list[StoredDoc] | None = None
) -> tuple[Pack, FakeContext]:
    pack = REGISTRY.get("it-ops")
    ctx = FakeContext(
        pack=pack,
        session=cast(Any, None),
        chat=chat,
        today=TODAY,
        docs=IT_DOCS if docs is None else docs,
    )
    return pack, ctx


async def run(pack: Pack, ctx: ToolContext, name: str, **arguments: Any) -> Any:
    result = await pack.tools[name].invoke(ctx, arguments)
    if isinstance(result, list):
        return [r.model_dump(mode="json") for r in result]
    assert isinstance(result, BaseModel)
    return result.model_dump(mode="json")


async def test_list_incidents_filters_by_service_and_period() -> None:
    pack, ctx = it_ops()
    out = await run(pack, ctx, "list_incidents", service="Payments-Gateway", period="2026-10")
    assert [i["incident_id"] for i in out] == ["PM-2026-044", "PM-2026-050", "PM-2026-051"]
    assert out[0]["open_action_items"] == 1
    assert len(await run(pack, ctx, "list_incidents")) == 6


async def test_list_incidents_rejects_bad_period() -> None:
    pack, ctx = it_ops()
    with pytest.raises(ToolError, match="unrecognised period"):
        await run(pack, ctx, "list_incidents", period="last autumn")


async def test_check_slo_breach_weights_severities_per_policy() -> None:
    pack, ctx = it_ops()
    out = await run(pack, ctx, "check_slo_breach", service="payments-gateway", period="2026-Q4")
    assert out["budget_minutes_per_30_days"] == 21.6
    assert out["severity_weights"] == {"SEV1": 1.0, "SEV2": 1.0, "SEV3": 0.5, "SEV4": 0.0}
    months = {m["month"]: m for m in out["months"]}
    assert months["2026-10"]["consumed_minutes"] == 67.0  # 62 + 10 * 50 % + 300 * 0
    assert months["2026-10"]["consumed_percent"] == 310.2
    assert months["2026-10"]["status"] == "breached"
    assert months["2026-11"]["consumed_minutes"] == 41.0
    assert months["2026-12"]["status"] == "ok"
    assert out["policy_quotes"][0] == "payments-gateway | 99.95 % | 21.6 minutes"
    assert (
        "SEV3: 50 % of the impact duration counts (degraded but available)." in out["policy_quotes"]
    )


async def test_check_slo_breach_default_period_and_warning_level() -> None:
    docs = [pm("PM-2026-060", "2026-12-01", "catalog-search", "SEV2", 33, "network"), IT_DOCS[6]]
    pack, ctx = it_ops(docs=docs)
    out = await run(pack, ctx, "check_slo_breach", service="catalog-search")
    assert [m["month"] for m in out["months"]] == ["2026-09", "2026-10", "2026-11", "2026-12"]
    assert out["months"][-1]["status"] == "warning"  # 33 / 43.2 = 76 %


async def test_check_slo_breach_unknown_service_or_missing_weights() -> None:
    pack, ctx = it_ops()
    with pytest.raises(ToolError, match="no SLO found"):
        await run(pack, ctx, "check_slo_breach", service="unknown-service")
    table_only = stored("POL-001", "policy", SLO_POLICY.split("\n\n")[0])
    pack, ctx = it_ops(docs=[table_only])
    with pytest.raises(ToolError, match="does not state"):
        await run(pack, ctx, "check_slo_breach", service="payments-gateway")


async def test_find_recurring_root_causes() -> None:
    pack, ctx = it_ops()
    out = await run(pack, ctx, "find_recurring_root_causes", period="2026")
    by_cause = {c["root_cause_category"]: c for c in out}
    assert by_cause["configuration"]["occurrences"] == 3
    assert by_cause["configuration"]["shortest_gap_days"] == 77
    assert by_cause["configuration"]["within_window"] is True
    assert by_cause["capacity"]["shortest_gap_days"] == 5
    assert "deployment" not in by_cause
    q4 = await run(pack, ctx, "find_recurring_root_causes", period="2026-Q4")
    assert [c["root_cause_category"] for c in q4] == ["capacity"]


async def test_compare_incident_to_runbook_uses_both_documents() -> None:
    reply = {
        "findings": [
            {
                "requirement": "Page the database on-call within 10 minutes",
                "observed": "Not paged",
                "severity": "high",
                "reference_quote": "Page the database on-call within 10 minutes",
            }
        ]
    }
    chat = ScriptedChat([json.dumps(reply)])
    pack, ctx = it_ops(chat)
    out = await run(
        pack, ctx, "compare_incident_to_runbook", incident_id="PM-2026-034", runbook_id="RB-001"
    )
    assert out["verified_gaps"] == 1
    assert out["incident"]["title"] == "PM-2026-034"
    assert out["runbook"]["title"] == "RB-001 Pool exhaustion"
    assert "timeline" in chat.calls[0][0].content


async def test_compare_incident_to_runbook_unknown_runbook() -> None:
    pack, ctx = it_ops(ScriptedChat())
    with pytest.raises(ToolError, match="RB-999"):
        await run(
            pack, ctx, "compare_incident_to_runbook", incident_id="PM-2026-034", runbook_id="RB-999"
        )


async def test_draft_postmortem_actions() -> None:
    reply = {
        "actions": [
            {
                "description": "Add a config linter to the deploy pipeline",
                "owner_role": "Platform team",
                "due_date": "2026-12-31",
                "priority": "high",
                "rationale": "Stops bad pool settings",
                "policy_reference": None,
            }
        ]
    }
    chat = ScriptedChat([json.dumps(reply)])
    pack, ctx = it_ops(chat)
    out = await run(
        pack,
        ctx,
        "draft_postmortem_actions",
        gap="pool size not validated",
        incident_id="PM-2026-034",
    )
    assert out["actions"][0]["owner_role"] == "Platform team"
    prompt = chat.calls[0][1].content
    assert '"incident_id": "PM-2026-034"' in prompt
    assert "Policy excerpts" in prompt
    assert "POL-001 SLO" in prompt


INC = stored(
    "INC-2026-012",
    "incident_report",
    "The technician climbed without checking the harness.",
    report_id="INC-2026-012",
    incident_date="2026-03-17",
    site="bellerive",
    severity=4,
    category="fall_from_height",
    people_involved=["technician"],
    lost_time=True,
)
PROCEDURE = stored(
    "PRO-SST-01",
    "procedure",
    "| Date d'application | 2023-05-10 |\nRéférence | PRO-SST-01\nDate d'application | 2023-05-10\n"
    "Les points d'ancrage sont vérifiés tous les 24 mois.",
)
REGULATION = stored(
    "REG-01",
    "regulation",
    "Entrée en vigueur | 2026-09-01\nLes points d'ancrage font l'objet d'une vérification "
    "au moins une fois tous les douze mois.",
)
QHSE_DOCS = [
    INC,
    stored(
        "INC-2026-041",
        "incident_report",
        report_id="INC-2026-041",
        incident_date="2026-09-03",
        site="montclar",
        severity=1,
        category="slip_trip",
        lost_time=False,
    ),
    PROCEDURE,
    REGULATION,
]


def qhse(chat: ScriptedChat | None = None) -> tuple[Pack, FakeContext]:
    pack = REGISTRY.get("qhse")
    return pack, FakeContext(
        pack=pack, session=cast(Any, None), chat=chat, today=TODAY, docs=QHSE_DOCS
    )


async def test_qhse_list_incidents() -> None:
    pack, ctx = qhse()
    assert [i["report_id"] for i in await run(pack, ctx, "list_incidents")] == [
        "INC-2026-012",
        "INC-2026-041",
    ]
    out = await run(pack, ctx, "list_incidents", site="montclar", period="2026-Q3")
    assert [i["report_id"] for i in out] == ["INC-2026-041"]
    assert await run(pack, ctx, "list_incidents", site="bellerive", period="2026-Q3") == []
    with pytest.raises(ToolError):
        await run(pack, ctx, "list_incidents", period="soon")


ANCHOR_GAP = {
    "findings": [
        {
            "requirement": "Anchor points checked every 12 months",
            "observed": "Procedure says every 24 months",
            "severity": "high",
            "reference_quote": "au moins une fois tous les douze mois",
            "observed_quote": "vérifiés tous les 24 mois",
        }
    ]
}


async def test_check_procedure_outdated() -> None:
    pack, ctx = qhse(ScriptedChat([json.dumps(ANCHOR_GAP)]))
    out = await run(
        pack, ctx, "check_procedure_outdated", procedure_id="PRO-SST-01", regulation_id="REG-01"
    )
    assert out["procedure_effective"] == "2023-05-10"
    assert out["regulation_applicable"] == "2026-09-01"
    assert out["predates_regulation"] is True
    assert out["verified_gaps"] == 1
    assert out["outdated"] is True


async def test_procedure_not_outdated_without_verified_gaps() -> None:
    pack, ctx = qhse(ScriptedChat([json.dumps({"findings": []})]))
    out = await run(
        pack, ctx, "check_procedure_outdated", procedure_id="PRO-SST-01", regulation_id="REG-01"
    )
    assert out["outdated"] is False


async def test_compare_incident_to_procedure_and_draft_capa() -> None:
    gap = {
        "findings": [
            {
                "requirement": "Check harness",
                "observed": "Harness not checked",
                "severity": "high",
                "reference_quote": "Les points d'ancrage sont vérifiés",
                "observed_quote": "climbed without checking the harness",
            }
        ]
    }
    capa = {
        "actions": [
            {
                "action": "Retrain",
                "type": "corrective",
                "owner_role": "Site HSE manager",
                "deadline": "2027-01-15",
                "justification": "Immediate cause",
            },
            {
                "action": "Daily harness log",
                "type": "preventive",
                "owner_role": "Team leader",
                "deadline": "2027-02-01",
                "justification": "Prevents recurrence",
            },
        ]
    }
    pack, ctx = qhse(ScriptedChat([json.dumps(gap), json.dumps(capa)]))
    out = await run(
        pack,
        ctx,
        "compare_incident_to_procedure",
        incident_id="INC-2026-012",
        procedure_id="PRO-SST-01",
    )
    assert out["verified_gaps"] == 1
    plan = await run(pack, ctx, "draft_capa", gap="harness not checked", incident_id="INC-2026-012")
    assert [a["type"] for a in plan["actions"]] == ["corrective", "preventive"]
    assert ctx.searches == ["corrective action deadline responsible harness not checked"]


def test_pack_tool_names_match_spec() -> None:
    assert sorted(REGISTRY.get("it-ops").tools) == [
        "check_slo_breach",
        "compare_incident_to_runbook",
        "draft_postmortem_actions",
        "find_recurring_root_causes",
        "list_incidents",
    ]
    assert sorted(REGISTRY.get("qhse").tools) == [
        "check_procedure_outdated",
        "compare_incident_to_procedure",
        "draft_capa",
        "list_incidents",
    ]
    assert not any(s.write for p in ("it-ops", "qhse") for s in REGISTRY.get(p).tools.values())


def test_fake_context_is_a_tool_context() -> None:
    assert isinstance(
        FakeContext(pack=cast(Any, SimpleNamespace(name="x")), session=cast(Any, None)), ToolContext
    )
