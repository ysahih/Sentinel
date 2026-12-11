import uuid
from datetime import date
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Boolean, ColumnElement, Float, Integer, Text, and_, cast, func, literal

from app.core.errors import ValidationFailedError
from app.db.models import Document

if TYPE_CHECKING:
    from app.packs.loader import Pack

Scalar = str | int | float | bool | date


class Range(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gte: Scalar | None = None
    lte: Scalar | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> "Range":
        if self.gte is None and self.lte is None:
            raise ValueError("a range needs gte and/or lte")
        return self


FieldFilter = Scalar | list[Scalar] | Range


class SearchFilters(BaseModel):
    """Restricts retrieval to documents; ``fields`` apply to pack-declared extracted fields."""

    model_config = ConfigDict(extra="forbid")

    document_types: list[str] | None = None
    document_ids: list[uuid.UUID] | None = None
    fields: dict[str, FieldFilter] = Field(default_factory=dict)

    def validate_for(self, pack: "Pack") -> None:
        unknown_fields = set(self.fields) - set(pack.manifest.filters)
        if unknown_fields:
            raise ValidationFailedError(
                f"unknown filter fields {sorted(unknown_fields)}; "
                f"pack {pack.name!r} allows {pack.manifest.filters}"
            )
        declared = {t.name for t in pack.manifest.document_types}
        unknown_types = set(self.document_types or []) - declared
        if unknown_types:
            raise ValidationFailedError(f"unknown document types {sorted(unknown_types)}")

    def clauses(self) -> list[ColumnElement[bool]]:
        clauses: list[ColumnElement[bool]] = []
        if self.document_types:
            clauses.append(Document.document_type.in_(self.document_types))
        if self.document_ids:
            clauses.append(Document.id.in_(self.document_ids))
        for name, value in self.fields.items():
            column = Document.extracted[name]
            if isinstance(value, Range):
                parts = []
                if value.gte is not None:
                    parts.append(column >= _jsonb(value.gte))
                if value.lte is not None:
                    parts.append(column <= _jsonb(value.lte))
                clauses.append(and_(*parts))
            elif isinstance(value, list):
                clauses.append(column.in_([_jsonb(v) for v in value]))
            else:
                clauses.append(column == _jsonb(value))
        return clauses


def _jsonb(value: Scalar) -> ColumnElement[Any]:
    plain = value.isoformat() if isinstance(value, date) else value
    return func.to_jsonb(cast(literal(plain), _sql_type(plain)))


def _sql_type(value: str | int | float | bool) -> Any:
    if isinstance(value, bool):
        return Boolean
    if isinstance(value, int):
        return Integer
    if isinstance(value, float):
        return Float
    return Text
