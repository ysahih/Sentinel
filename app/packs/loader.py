import hashlib
import importlib
import logging
import sys
import types
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from app.agent.tools import ToolDefinitionError, ToolSpec, collect_tools
from app.core.errors import AppError
from app.packs.manifest import PackManifest, RecurrenceRule, ThresholdRule

MANIFEST_FILE = "pack.yaml"
DATA_DIR = "data"
_ROOT_PACKAGE = "sentinel_packs"

logger = logging.getLogger(__name__)


class PackLoadError(AppError):
    code = "pack_load_error"


@dataclass(frozen=True)
class Pack:
    manifest: PackManifest
    root: Path
    extraction_model: type[BaseModel] | None
    tools: dict[str, ToolSpec]
    prompts: dict[str, str]

    @property
    def name(self) -> str:
        return self.manifest.name

    @property
    def data_dir(self) -> Path:
        return self.root / DATA_DIR


def discover_pack_dirs(search_paths: Iterable[Path]) -> list[Path]:
    found: list[Path] = []
    for base in search_paths:
        if not base.is_dir():
            raise PackLoadError(f"pack search path {base} is not a directory")
        found.extend(sorted(p.parent for p in base.glob(f"*/{MANIFEST_FILE}")))
    return found


def load_pack(root: Path, reserved_tool_names: frozenset[str] = frozenset()) -> Pack:
    root = root.resolve()
    manifest = _read_manifest(root)
    package = _register_package(root, manifest.name)
    extraction_model = _load_extraction_model(root, package, manifest)
    pack = Pack(
        manifest=manifest,
        root=root,
        extraction_model=extraction_model,
        tools=_load_tools(root, package, manifest, reserved_tool_names),
        prompts=_load_prompts(root, manifest),
    )
    _check_data_layout(pack)
    logger.info("pack loaded", extra={"pack": pack.name, "tools": sorted(pack.tools)})
    return pack


def _read_manifest(root: Path) -> PackManifest:
    path = root / MANIFEST_FILE
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return PackManifest.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise PackLoadError(f"{path}: cannot read manifest: {exc}") from exc
    except ValidationError as exc:
        raise PackLoadError(f"{path}: invalid manifest:\n{exc}") from exc


def _register_package(root: Path, name: str) -> str:
    """Expose the pack folder as an importable package without touching sys.path."""
    if _ROOT_PACKAGE not in sys.modules:
        root_module = types.ModuleType(_ROOT_PACKAGE)
        root_module.__path__ = []
        sys.modules[_ROOT_PACKAGE] = root_module
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:8]
    package = f"{_ROOT_PACKAGE}.{name.replace('-', '_')}_{digest}"
    if package not in sys.modules:
        module = types.ModuleType(package)
        module.__path__ = [str(root)]
        module.__file__ = str(root / MANIFEST_FILE)
        sys.modules[package] = module
    return package


def _import(root: Path, package: str, module: str) -> types.ModuleType:
    try:
        return importlib.import_module(f"{package}.{module}")
    except Exception as exc:
        raise PackLoadError(f"{root}: cannot import module {module!r}: {exc}") from exc


def _load_extraction_model(
    root: Path, package: str, manifest: PackManifest
) -> type[BaseModel] | None:
    if manifest.extraction is None:
        return None
    module = _import(root, package, manifest.extraction.module)
    model: Any = getattr(module, manifest.extraction.attribute, None)
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise PackLoadError(
            f"{root}: extraction schema {manifest.extraction.schema_ref!r} is not a Pydantic model"
        )
    properties: dict[str, Any] = model.model_json_schema().get("properties", {})
    for name in manifest.filters:
        if name not in properties:
            raise PackLoadError(f"{root}: filter {name!r} is not a field of the schema")
    for rule in manifest.alerts:
        if rule.field not in properties:
            raise PackLoadError(f"{root}: alert {rule.id!r} uses unknown field {rule.field!r}")
        missing = rule.message_fields() - set(properties)
        if missing:
            raise PackLoadError(
                f"{root}: alert {rule.id!r} message uses unknown fields {sorted(missing)}"
            )
        if isinstance(rule, ThresholdRule) and not _is_numeric(properties[rule.field]):
            raise PackLoadError(f"{root}: threshold alert {rule.id!r} needs a numeric field")
        if isinstance(rule, RecurrenceRule) and rule.date_field is not None:
            date_prop = properties.get(rule.date_field)
            if date_prop is None or not _is_date(date_prop):
                raise PackLoadError(
                    f"{root}: recurrence alert {rule.id!r} date_field must be a date field"
                )
    return model


def _is_date(prop: dict[str, Any]) -> bool:
    options = [prop, *prop.get("anyOf", [])]
    return any(option.get("format") in {"date", "date-time"} for option in options)


def _is_numeric(prop: dict[str, Any]) -> bool:
    types_ = {prop.get("type")} | {option.get("type") for option in prop.get("anyOf", [])}
    return bool(types_ & {"integer", "number"})


def _load_tools(
    root: Path, package: str, manifest: PackManifest, reserved: frozenset[str]
) -> dict[str, ToolSpec]:
    if manifest.tools_module is None:
        return {}
    module = _import(root, package, manifest.tools_module)
    try:
        specs = collect_tools(vars(module))
    except ToolDefinitionError as exc:
        raise PackLoadError(f"{root}: {exc}") from exc
    clashes = {s.name for s in specs} & reserved
    if clashes:
        raise PackLoadError(f"{root}: tools shadow core tools {sorted(clashes)}")
    return {s.name: s for s in specs}


def _load_prompts(root: Path, manifest: PackManifest) -> dict[str, str]:
    prompts: dict[str, str] = {}
    for key, relative in manifest.prompts.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise PackLoadError(f"{root}: prompt {key!r} points outside the pack")
        try:
            prompts[key] = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise PackLoadError(f"{root}: cannot read prompt {key!r}: {exc}") from exc
    return prompts


def _check_data_layout(pack: Pack) -> None:
    if not pack.data_dir.is_dir():
        return
    declared = {t.name for t in pack.manifest.document_types}
    for child in pack.data_dir.iterdir():
        if child.is_dir() and child.name not in declared:
            raise PackLoadError(f"{pack.root}: data/{child.name} is not a declared document type")
