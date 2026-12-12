"""Golden evaluation sets, one per pack, stored in ``<pack>/evals/golden.yaml``."""

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

GOLDEN_FILE = Path("evals") / "golden.yaml"

Facts = list[list[str]]


def _alternatives(value: Any) -> Any:
    """Each fact is a list of acceptable alternatives; a bare string is one alternative."""
    if isinstance(value, list):
        return [[v] if isinstance(v, str) else v for v in value]
    return value


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tags: list[str] = Field(default_factory=list)


class QAItem(_Item):
    kind: Literal["qa"]
    question: str
    language: Literal["en", "fr"]
    answerable: bool = True
    expected_sources: list[str] = Field(
        default_factory=list, description="Prefixes of source file names that hold the answer"
    )
    facts: Facts = Field(default_factory=list)

    _facts = field_validator("facts", mode="before")(_alternatives)

    @model_validator(mode="after")
    def _consistent(self) -> "QAItem":
        if self.answerable and not (self.expected_sources and self.facts):
            raise ValueError(f"{self.id}: answerable items need expected_sources and facts")
        if not self.answerable and (self.expected_sources or self.facts):
            raise ValueError(f"{self.id}: unanswerable items take no sources or facts")
        return self


class AgentItem(_Item):
    kind: Literal["agent"]
    task: str
    expected_tools: Facts = Field(min_length=1, description="Each group: any of these tools")
    facts: Facts = Field(default_factory=list)
    expect_approval: bool = False

    _tools = field_validator("expected_tools", mode="before")(_alternatives)
    _facts = field_validator("facts", mode="before")(_alternatives)


class ExtractionItem(_Item):
    kind: Literal["extraction"]
    document: str = Field(description="Prefix of the data file name")
    fields: dict[str, Any] = Field(min_length=1)


Item = Annotated[QAItem | AgentItem | ExtractionItem, Field(discriminator="kind")]


class GoldenSet(BaseModel):
    items: list[Item]

    @model_validator(mode="after")
    def _unique_ids(self) -> "GoldenSet":
        ids = [i.id for i in self.items]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate item ids: {duplicates}")
        return self

    def of_kind[T: _Item](self, kind: type[T]) -> list[T]:
        return [i for i in self.items if isinstance(i, kind)]


def load_golden(pack_root: Path) -> GoldenSet:
    data = yaml.safe_load((pack_root / GOLDEN_FILE).read_text(encoding="utf-8"))
    return GoldenSet.model_validate({"items": data})
