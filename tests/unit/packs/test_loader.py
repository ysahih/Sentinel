import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from app.packs.loader import PackLoadError, discover_pack_dirs, load_pack
from app.packs.registry import PackRegistry
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR

DUMMY = FIXTURE_PACKS_DIR / "dummy"

EditManifest = Callable[[dict[str, object]], None]


@pytest.fixture
def dummy_copy(tmp_path: Path) -> Path:
    target = tmp_path / "packs" / "dummy"
    shutil.copytree(DUMMY, target)
    return target


def _edit_manifest(root: Path, edit: EditManifest) -> None:
    path = root / "pack.yaml"
    data = yaml.safe_load(path.read_text())
    edit(data)
    path.write_text(yaml.safe_dump(data))


def test_load_dummy_pack() -> None:
    pack = load_pack(DUMMY)
    assert pack.name == "dummy"
    assert pack.root == DUMMY.resolve()
    assert pack.extraction_model is not None
    assert pack.extraction_model.__name__ == "NoteFields"
    assert sorted(pack.tools) == ["echo_topic", "flag_note"]
    assert pack.tools["flag_note"].write is True
    assert pack.prompts["system"].startswith("You are a helpful assistant")
    assert pack.data_dir == DUMMY.resolve() / "data"


def test_loading_twice_is_stable() -> None:
    assert sorted(load_pack(DUMMY).tools) == sorted(load_pack(DUMMY).tools)


def test_repo_packs_load() -> None:
    registry = PackRegistry.discover([PACKS_DIR])
    assert registry.names() == ["it-ops", "qhse"]
    for pack in registry:
        assert pack.extraction_model is not None
        assert "system" in pack.prompts


def test_invalid_yaml(dummy_copy: Path) -> None:
    (dummy_copy / "pack.yaml").write_text("name: [unclosed")
    with pytest.raises(PackLoadError, match="cannot read manifest"):
        load_pack(dummy_copy)


def test_invalid_manifest(dummy_copy: Path) -> None:
    _edit_manifest(dummy_copy, lambda d: d.update(version="one"))
    with pytest.raises(PackLoadError, match="invalid manifest"):
        load_pack(dummy_copy)


def test_schema_must_be_pydantic_model(dummy_copy: Path) -> None:
    (dummy_copy / "schemas.py").write_text("NoteFields = dict\n")
    (dummy_copy / "tools.py").write_text("")
    with pytest.raises(PackLoadError, match="not a Pydantic model"):
        load_pack(dummy_copy)


def test_broken_module_import(dummy_copy: Path) -> None:
    (dummy_copy / "schemas.py").write_text("raise RuntimeError('boom')\n")
    with pytest.raises(PackLoadError, match="cannot import module 'schemas': boom"):
        load_pack(dummy_copy)


def test_filter_must_exist_in_schema(dummy_copy: Path) -> None:
    _edit_manifest(dummy_copy, lambda d: d.update(filters=["nope"]))
    with pytest.raises(PackLoadError, match="filter 'nope'"):
        load_pack(dummy_copy)


def test_alert_field_must_exist(dummy_copy: Path) -> None:
    def edit(d: dict[str, object]) -> None:
        d["alerts"] = [
            {
                "id": "a",
                "type": "match",
                "field": "nope",
                "values": ["x"],
                "severity": "low",
                "message": "m",
            }
        ]

    _edit_manifest(dummy_copy, edit)
    with pytest.raises(PackLoadError, match="unknown field 'nope'"):
        load_pack(dummy_copy)


def test_alert_message_placeholders_must_exist(dummy_copy: Path) -> None:
    def edit(d: dict[str, object]) -> None:
        d["alerts"] = [
            {
                "id": "a",
                "type": "match",
                "field": "topic",
                "values": ["x"],
                "severity": "low",
                "message": "{missing}",
            }
        ]

    _edit_manifest(dummy_copy, edit)
    with pytest.raises(PackLoadError, match="unknown fields"):
        load_pack(dummy_copy)


def test_threshold_requires_numeric_field(dummy_copy: Path) -> None:
    def edit(d: dict[str, object]) -> None:
        d["alerts"] = [
            {
                "id": "a",
                "type": "threshold",
                "field": "topic",
                "min": 1,
                "severity": "low",
                "message": "m",
            }
        ]

    _edit_manifest(dummy_copy, edit)
    with pytest.raises(PackLoadError, match="numeric"):
        load_pack(dummy_copy)


def test_prompt_cannot_escape_pack(dummy_copy: Path) -> None:
    _edit_manifest(dummy_copy, lambda d: d.update(prompts={"system": "../../etc/passwd"}))
    with pytest.raises(PackLoadError, match="outside the pack"):
        load_pack(dummy_copy)


def test_missing_prompt_file(dummy_copy: Path) -> None:
    _edit_manifest(dummy_copy, lambda d: d.update(prompts={"system": "prompts/none.md"}))
    with pytest.raises(PackLoadError, match="cannot read prompt"):
        load_pack(dummy_copy)


def test_tools_cannot_shadow_core_tools(dummy_copy: Path) -> None:
    with pytest.raises(PackLoadError, match="shadow core tools"):
        load_pack(dummy_copy, reserved_tool_names=frozenset({"echo_topic"}))


def test_invalid_tool_definition(dummy_copy: Path) -> None:
    (dummy_copy / "tools.py").write_text(
        "from app.sdk import ToolContext, tool\n\n"
        "@tool(name='a')\nasync def x(ctx: ToolContext) -> None:\n    '''X.'''\n\n"
        "@tool(name='a')\nasync def y(ctx: ToolContext) -> None:\n    '''Y.'''\n"
    )
    with pytest.raises(PackLoadError, match="duplicate tool name"):
        load_pack(dummy_copy)


def test_data_subfolders_must_be_document_types(dummy_copy: Path) -> None:
    (dummy_copy / "data" / "invoices").mkdir()
    with pytest.raises(PackLoadError, match="data/invoices"):
        load_pack(dummy_copy)


def test_pack_without_extraction_or_tools(dummy_copy: Path) -> None:
    def edit(d: dict[str, object]) -> None:
        for key in ("extraction", "tools", "filters", "alerts"):
            d.pop(key)

    _edit_manifest(dummy_copy, edit)
    shutil.rmtree(dummy_copy / "data")
    pack = load_pack(dummy_copy)
    assert pack.extraction_model is None
    assert pack.tools == {}


def test_search_path_must_exist(tmp_path: Path) -> None:
    with pytest.raises(PackLoadError, match="not a directory"):
        discover_pack_dirs([tmp_path / "missing"])


def test_duplicate_pack_names_rejected(dummy_copy: Path) -> None:
    with pytest.raises(PackLoadError, match="defined twice"):
        PackRegistry.discover([FIXTURE_PACKS_DIR, dummy_copy.parent])


@pytest.mark.parametrize("date_field", ["topic", "missing"])
def test_recurrence_date_field_must_be_a_date(dummy_copy: Path, date_field: str) -> None:
    def edit(d: dict[str, object]) -> None:
        d["alerts"] = [
            {
                "id": "a",
                "type": "recurrence",
                "field": "topic",
                "window_days": 30,
                "date_field": date_field,
                "severity": "low",
                "message": "m",
            }
        ]

    _edit_manifest(dummy_copy, edit)
    with pytest.raises(PackLoadError, match="date_field"):
        load_pack(dummy_copy)
