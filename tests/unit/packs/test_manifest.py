from typing import Any

import pytest
from pydantic import ValidationError

from app.packs.manifest import MatchRule, PackManifest, RecurrenceRule


def _base(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": "demo-pack",
        "version": "1.0.0",
        "title": "Demo",
        "description": "d",
        "languages": ["en", "fr"],
        "document_types": [{"name": "memo", "description": "m"}],
        "extraction": {"schema": "schemas:Fields", "applies_to": ["memo"]},
        "filters": ["owner"],
        "alerts": [
            {
                "id": "r1",
                "type": "recurrence",
                "field": "kind",
                "window_days": 30,
                "severity": "low",
                "message": "{kind} again",
            },
            {
                "id": "r2",
                "type": "match",
                "field": "kind",
                "values": ["x"],
                "severity": "high",
                "message": "m",
            },
        ],
        "prompts": {"system": "prompts/system.md"},
        "tools": "tools",
    }
    data.update(overrides)
    return data


def test_valid_manifest_parses_aliases_and_rule_types() -> None:
    m = PackManifest.model_validate(_base())
    assert m.extraction is not None
    assert (m.extraction.module, m.extraction.attribute) == ("schemas", "Fields")
    assert m.tools_module == "tools"
    assert isinstance(m.alerts[0], RecurrenceRule)
    assert isinstance(m.alerts[1], MatchRule)
    assert m.alerts[0].message_fields() == {"kind"}


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"name": "Bad Name"}, "name"),
        ({"version": "1.0"}, "version"),
        ({"languages": ["de"]}, "languages"),
        ({"document_types": []}, "document_types"),
        ({"unknown_key": 1}, "unknown_key"),
        ({"prompts": {}}, "prompts.system is required"),
        ({"extraction": {"schema": "schemas:Fields", "applies_to": ["nope"]}}, "unknown types"),
        ({"extraction": {"schema": "no-colon", "applies_to": ["memo"]}}, "schema"),
        ({"extraction": None}, "require an extraction schema"),
        (
            {
                "document_types": [
                    {"name": "a", "description": ""},
                    {"name": "a", "description": ""},
                ],
                "extraction": None,
                "filters": [],
                "alerts": [],
            },
            "unique",
        ),
        ({"alerts": [_base()["alerts"][1], _base()["alerts"][1]]}, "ids must be unique"),
        (
            {
                "alerts": [
                    {"id": "x", "type": "magic", "field": "f", "severity": "low", "message": "m"}
                ]
            },
            "magic",
        ),
    ],
)
def test_invalid_manifests_rejected(overrides: dict[str, Any], error: str) -> None:
    with pytest.raises(ValidationError, match=error):
        PackManifest.model_validate(_base(**overrides))
