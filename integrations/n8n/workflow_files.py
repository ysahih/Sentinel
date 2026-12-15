"""Move credentials and workflows between the repository and a running n8n.

Credential stubs name the .env variables that hold their values, as ``${NAME}`` or
``${NAME:-default}``; values are filled in at import time and never written to the repository.
Exported workflows are reduced to what the repository needs, and every credential they use must
be one of the stubs.
"""

import io
import json
import re
import tarfile
from collections.abc import Collection, Mapping
from functools import partial
from pathlib import Path
from typing import Any

PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::-([^}]*))?\}")
# Top-level workflow fields kept in the repository; the rest is instance state (timestamps,
# version ids, sharing, pinned test data, polling state).
WORKFLOW_FIELDS = ("id", "name", "nodes", "connections", "settings")


class WorkflowExportError(ValueError):
    """An exported workflow cannot be stored as it is."""


def load_stubs(path: Path) -> list[dict[str, Any]]:
    stubs: list[dict[str, Any]] = json.loads(path.read_text())
    return stubs


def render_credentials(
    stubs: list[dict[str, Any]], env: Mapping[str, str], existing: Collection[str] = ()
) -> tuple[list[dict[str, Any]], list[str]]:
    """The stubs to import, with their placeholders filled in, and the names left as they are.

    A complete stub is always imported. One with an unset variable is imported with that value
    empty only when n8n does not have it yet, so workflows that use it can be published; when
    n8n has it, it is left alone, so a re-import never blanks values entered in the editor.
    """
    rendered, untouched = [], []
    for stub in stubs:
        text = json.dumps(stub["data"])
        values = {name: env.get(name) or default for name, default in PLACEHOLDER.findall(text)}
        if not all(values.values()) and stub["id"] in existing:
            untouched.append(stub["name"])
            continue
        data = PLACEHOLDER.sub(partial(_fill, values), text)
        rendered.append({**stub, "data": json.loads(data)})
    return rendered, untouched


def credential_ids(export: str) -> set[str]:
    """Ids in the output of ``n8n export:credentials --all``, which may be a message instead."""
    try:
        items = json.loads(export)
    except json.JSONDecodeError:
        return set()
    return {str(item["id"]) for item in items if isinstance(item, dict) and "id" in item}


def _fill(values: Mapping[str, str], match: re.Match[str]) -> str:
    # Escaped as a JSON string body, so quotes and backslashes in a value stay valid JSON.
    return json.dumps(values[match.group(1)])[1:-1]


def file_name(workflow_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", workflow_name.lower()).strip("-")
    if not slug:
        raise WorkflowExportError(f"workflow name {workflow_name!r} gives an empty file name")
    return f"{slug}.json"


def sanitize(workflow: dict[str, Any], stubs: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep the stored fields, and point each credential at its stub by name."""
    by_name = {stub["name"]: stub for stub in stubs}
    clean = {field: workflow[field] for field in WORKFLOW_FIELDS if field in workflow}
    clean["active"] = False
    for node in clean.get("nodes", []):
        for kind, reference in node.get("credentials", {}).items():
            stub = by_name.get(reference.get("name"))
            if stub is None:
                raise WorkflowExportError(
                    f"{workflow.get('name')!r}, node {node.get('name')!r}: credential "
                    f"{reference.get('name')!r} has no stub in credentials.json"
                )
            node["credentials"][kind] = {"id": stub["id"], "name": stub["name"]}
    return clean


def export_archive(archive: bytes, stubs: list[dict[str, Any]], target: Path) -> list[str]:
    """Write each workflow of an ``n8n export:workflow --separate`` tar into ``target``."""
    written: list[str] = []
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if not (member.isfile() and member.name.endswith(".json")):
                continue
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            workflow = sanitize(json.load(extracted), stubs)
            name = file_name(workflow["name"])
            if name in written:
                raise WorkflowExportError(f"two workflows map to {name}: rename one")
            text = json.dumps(workflow, indent=2, ensure_ascii=False) + "\n"
            (target / name).write_text(text)
            written.append(name)
    return sorted(written)
