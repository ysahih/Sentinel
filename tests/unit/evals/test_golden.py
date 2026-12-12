from collections import Counter

import pytest
from pydantic import TypeAdapter, ValidationError

from app.agent.tools import CORE_TOOL_NAMES
from app.evals.dataset import AgentItem, ExtractionItem, GoldenSet, QAItem, load_golden
from app.ingestion.loaders import EXTENSIONS
from app.packs.registry import PackRegistry
from tests.conftest import PACKS_DIR

REGISTRY = PackRegistry.discover([PACKS_DIR], CORE_TOOL_NAMES)
PACKS = ["it-ops", "qhse"]


@pytest.mark.parametrize("name", PACKS)
def test_golden_set_shape(name: str) -> None:
    golden = load_golden(REGISTRY.get(name).root)
    kinds = Counter(type(i).__name__ for i in golden.items)
    assert len(golden.items) == 40
    assert kinds == {"QAItem": 26, "AgentItem": 8, "ExtractionItem": 6}
    qa = golden.of_kind(QAItem)
    assert sum(i.answerable for i in qa) == 20
    assert {i.language for i in qa} == {"en", "fr"}
    assert any("cross_lingual" in i.tags for i in qa)
    assert any("prompt_injection" in i.tags for i in qa)
    assert any(i.expect_approval for i in golden.of_kind(AgentItem))


@pytest.mark.parametrize("name", PACKS)
def test_golden_references_exist(name: str) -> None:
    pack = REGISTRY.get(name)
    golden = load_golden(pack.root)
    files = [p.name for p in pack.data_dir.glob("*/*") if p.suffix.lower() in EXTENSIONS]
    for item in golden.of_kind(QAItem):
        for prefix in item.expected_sources:
            assert any(f.startswith(prefix) for f in files), (item.id, prefix)
    tools = set(pack.tools) | CORE_TOOL_NAMES
    for agent in golden.of_kind(AgentItem):
        for group in agent.expected_tools:
            assert set(group) <= tools, (agent.id, group)
    model = pack.extraction_model
    assert model is not None
    for extraction in golden.of_kind(ExtractionItem):
        assert sum(f.startswith(extraction.document) for f in files) == 1
        for field, value in extraction.fields.items():
            annotation = model.model_fields[field].annotation
            TypeAdapter(annotation).validate_python(value)


def test_dataset_validation() -> None:
    with pytest.raises(ValidationError, match="need expected_sources and facts"):
        GoldenSet.model_validate(
            {"items": [{"id": "a", "kind": "qa", "question": "q", "language": "en"}]}
        )
    with pytest.raises(ValidationError, match="take no sources"):
        GoldenSet.model_validate(
            {
                "items": [
                    {
                        "id": "a",
                        "kind": "qa",
                        "question": "q",
                        "language": "en",
                        "answerable": False,
                        "facts": ["x"],
                    }
                ]
            }
        )
    item = {
        "id": "a",
        "kind": "agent",
        "task": "t",
        "expected_tools": ["x", ["y", "z"]],
        "facts": ["f"],
    }
    with pytest.raises(ValidationError, match="duplicate item ids"):
        GoldenSet.model_validate({"items": [item, item]})
    parsed = GoldenSet.model_validate({"items": [item]}).of_kind(AgentItem)[0]
    assert parsed.expected_tools == [["x"], ["y", "z"]]
    assert parsed.facts == [["f"]]
