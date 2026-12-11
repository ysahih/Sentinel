from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Severity = Literal["SEV1", "SEV2", "SEV3", "SEV4"]
RootCauseCategory = Literal[
    "deployment",
    "configuration",
    "capacity",
    "dependency",
    "database",
    "network",
    "certificate",
    "code_defect",
    "human_error",
]


class ActionItem(BaseModel):
    description: str
    owner_role: str = Field(description="Team or role accountable, never a person's name")
    due_date: date | None = None
    status: Literal["open", "in_progress", "done"] = "open"


class IncidentRecord(BaseModel):
    """Structured fields extracted from a postmortem."""

    incident_id: Annotated[str, Field(pattern=r"^PM-\d{4}-\d{3}$")]
    title: str
    incident_date: date
    service: str = Field(description="Primary affected service, lowercase kebab-case")
    severity: Severity
    duration_minutes: int = Field(ge=0, description="Customer impact duration")
    root_cause_category: RootCauseCategory
    action_items: list[ActionItem] = Field(default_factory=list)
