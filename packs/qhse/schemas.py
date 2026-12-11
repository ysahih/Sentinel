from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Category = Literal[
    "fall_from_height",
    "slip_trip",
    "machinery",
    "chemical_exposure",
    "manual_handling",
    "fire",
    "vehicle",
    "quality_defect",
    "environmental",
]


class IncidentReportFields(BaseModel):
    """Structured fields extracted from an incident or accident report."""

    report_id: Annotated[str, Field(pattern=r"^INC-\d{4}-\d{3}$")]
    incident_date: date
    site: Literal["bellerive", "montclar", "hautval"]
    severity: int = Field(ge=1, le=5, description="1 = no injury / minor, 5 = fatal")
    category: Category
    people_involved: list[str] = Field(
        default_factory=list, description="Roles only (e.g. 'maintenance technician'), no names"
    )
    lost_time: bool = Field(description="Whether the incident caused lost work time")
