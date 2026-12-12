import string
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-z_][a-z0-9_]*$")]
AlertSeverity = Literal["info", "low", "medium", "high", "critical"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DocumentType(_Strict):
    name: Identifier
    description: str


class ExtractionConfig(_Strict):
    schema_ref: str = Field(alias="schema", pattern=r"^[a-z_][a-z0-9_]*:[A-Za-z_][A-Za-z0-9_]*$")
    applies_to: list[Identifier] = Field(min_length=1)

    @property
    def module(self) -> str:
        return self.schema_ref.split(":", 1)[0]

    @property
    def attribute(self) -> str:
        return self.schema_ref.split(":", 1)[1]


class _AlertRuleBase(_Strict):
    id: Slug
    field: Identifier
    severity: AlertSeverity
    message: str

    def message_fields(self) -> set[str]:
        return {name for _, name, _, _ in string.Formatter().parse(self.message) if name}


class MatchRule(_AlertRuleBase):
    """Fires when the extracted field equals one of ``values``."""

    type: Literal["match"]
    values: list[str | int] = Field(min_length=1)


class ThresholdRule(_AlertRuleBase):
    """Fires when the extracted numeric field is >= ``min``."""

    type: Literal["threshold"]
    min: float


class RecurrenceRule(_AlertRuleBase):
    """Fires when another document of the pack had the same field value within the window.

    The window is measured on ``date_field`` when given (a date field of the schema),
    otherwise on when the documents were ingested.
    """

    type: Literal["recurrence"]
    window_days: int = Field(gt=0, le=3650)
    date_field: Identifier | None = None


AlertRule = Annotated[MatchRule | ThresholdRule | RecurrenceRule, Field(discriminator="type")]


class PackManifest(_Strict):
    name: Slug
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    title: str
    description: str
    languages: list[Literal["en", "fr"]] = Field(min_length=1)
    document_types: list[DocumentType] = Field(min_length=1)
    extraction: ExtractionConfig | None = None
    filters: list[Identifier] = Field(default_factory=list)
    alerts: list[AlertRule] = Field(default_factory=list)
    prompts: dict[Identifier, str] = Field(default_factory=dict)
    tools_module: Identifier | None = Field(default=None, alias="tools")

    @model_validator(mode="after")
    def _check_references(self) -> "PackManifest":
        type_names = [t.name for t in self.document_types]
        if len(type_names) != len(set(type_names)):
            raise ValueError("document_types names must be unique")
        if self.extraction:
            unknown = set(self.extraction.applies_to) - set(type_names)
            if unknown:
                raise ValueError(
                    f"extraction.applies_to references unknown types {sorted(unknown)}"
                )
        elif self.filters or self.alerts:
            raise ValueError("filters and alerts require an extraction schema")
        rule_ids = [rule.id for rule in self.alerts]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("alert rule ids must be unique")
        if "system" not in self.prompts:
            raise ValueError("prompts.system is required")
        return self
