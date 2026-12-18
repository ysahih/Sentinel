"""Static checks on the n8n files in the repository: no leaked secrets, and the rules every
workflow follows (Sentinel base URL, retries, timeouts, a test mode).

``python -m integrations.n8n check`` runs them; CI and ``make n8n-export`` fail on any problem.
"""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from integrations.n8n.workflow_files import PLACEHOLDER, WORKFLOW_FIELDS

SENTINEL_URL = "={{ $env.SENTINEL_URL }}"
SENTINEL_CREDENTIALS = {"sentinelOperator", "sentinelApprover"}
TEST_TOKEN_CREDENTIAL = "n8nWebhookToken"  # noqa: S105 - a credential id, not its value
TEST_PATH = re.compile(r"^sentinel/[a-z0-9-]+-test$")
SENTINEL_ROUTE = re.compile(r"/(packs|jobs|agent|mcp)\b")
HTTP_REQUEST = "n8n-nodes-base.httpRequest"

# Hosts a URL in these files may name: the machine itself, the compose network, documentation.
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal", "api", "example.com"}
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org"}
URL = re.compile(r"https?://([A-Za-z0-9.-]+)(?::\d+)?[^\s\"'`<>)\]]*")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
SECRET_SHAPES = {
    "a Discord webhook": re.compile(r"discord(?:app)?\.com/api/webhooks/\d+", re.I),
    "a Slack webhook": re.compile(r"hooks\.slack\.com/services/", re.I),
    "a Slack token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "a Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    "a Google OAuth secret": re.compile(r"\bGOCSPX-[0-9A-Za-z_-]{10,}"),
    "an API key": re.compile(r"\b(?:sk|hf|ghp|gho|glpat)[-_][A-Za-z0-9_-]{20,}"),
    "a private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "a JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
    "a bearer token": re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{16,}"),
    "a password in a URL": re.compile(r"[a-z][a-z0-9+.-]*://[^\s:/@\"']+:[^\s@/\"']+@", re.I),
    "an n8n instance id": re.compile(r"\"instanceId\"\s*:"),
}
UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
# Long unbroken runs of token characters with a digit: generated secrets, hashes, API keys.
TOKEN = re.compile(r"(?<![A-Za-z0-9_-])(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{32,}")


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


def leaks(text: str) -> Iterator[str]:
    """What in ``text`` looks like a secret, a personal address or a real webhook URL."""
    for label, pattern in SECRET_SHAPES.items():
        if pattern.search(text):
            yield f"contains {label}"
    # Node and webhook ids are UUIDs that n8n generates; they identify nothing outside the file.
    if TOKEN.search(UUID.sub("", text)):
        yield "contains a token-like string"
    for match in URL.finditer(text):
        if match.group(1).lower() not in ALLOWED_HOSTS:
            yield f"names the host {match.group(1)!r} (allowed: {', '.join(sorted(ALLOWED_HOSTS))})"
    for match in EMAIL.finditer(text):
        if match.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
            yield "contains an email address"


def check_credentials(stubs: list[dict[str, Any]]) -> Iterator[str]:
    """Stub values are placeholders for .env variables; only header names are written out."""
    for stub in stubs:
        for key, value in _strings(stub["data"]):
            if key != "name" and not PLACEHOLDER.search(value):
                yield f"credential {stub['name']!r}: {key} is not a ${{VARIABLE}} placeholder"


def check_workflow(
    workflow: dict[str, Any], stubs: dict[str, str], with_test_mode: set[str]
) -> Iterator[str]:
    """The rules for one workflow; ``stubs`` maps credential ids to names."""
    extra = set(workflow) - {*WORKFLOW_FIELDS, "active"}
    if extra:
        yield f"holds instance state {sorted(extra)}: export it with `make n8n-export`"
    if workflow.get("active"):
        yield "is stored active"
    nodes: list[dict[str, Any]] = workflow["nodes"]
    names = [node["name"] for node in nodes]
    if len(names) != len(set(names)):
        yield "has two nodes with the same name"
    for source, outputs in workflow["connections"].items():
        targets = {
            link["node"] for kind in outputs.values() for branch in kind for link in branch or []
        }
        for name in sorted(({source} | targets) - set(names)):
            yield f"connects a node that does not exist: {name!r}"
    for node in nodes:
        for problem in _check_node(node, stubs):
            yield f"node {node['name']!r} {problem}"
    if workflow["id"] not in with_test_mode:
        yield (
            "has no test mode: add a webhook `sentinel/<name>-test` with the credential "
            "'n8n webhook token', or call a workflow that has one"
        )


def workflows_with_test_mode(workflows: Iterable[dict[str, Any]]) -> set[str]:
    """Ids of the workflows that have a test mode, their own or the one of a workflow they call."""
    workflows = list(workflows)
    found = {w["id"] for w in workflows if any(_is_test_webhook(n) for n in w["nodes"])}
    calls = {w["id"]: _called_workflows(w) for w in workflows}
    changed = True
    while changed:
        changed = False
        for workflow_id, called in calls.items():
            if workflow_id not in found and called & found:
                found.add(workflow_id)
                changed = True
    return found


def check_directory(directory: Path) -> list[Problem]:
    """Every check, over ``credentials.json`` and ``workflows/*.json`` in ``directory``."""
    problems: list[Problem] = []
    credentials = directory / "credentials.json"
    files = [credentials, *sorted((directory / "workflows").glob("*.json"))]
    parsed: dict[Path, Any] = {}
    for path in files:
        relative = path.relative_to(directory).as_posix()
        text = path.read_text()
        problems += [Problem(relative, leak) for leak in dict.fromkeys(leaks(text))]
        try:
            parsed[path] = json.loads(text)
        except json.JSONDecodeError as exc:
            problems.append(Problem(relative, f"is not valid JSON: {exc}"))
    stubs = parsed.get(credentials, [])
    problems += [Problem("credentials.json", p) for p in check_credentials(stubs)]
    workflows = {path: data for path, data in parsed.items() if path != credentials}
    with_test_mode = workflows_with_test_mode(workflows.values())
    names = {stub["id"]: stub["name"] for stub in stubs}
    for path, workflow in workflows.items():
        relative = path.relative_to(directory).as_posix()
        problems += [Problem(relative, p) for p in check_workflow(workflow, names, with_test_mode)]
    return problems


def _check_node(node: dict[str, Any], stubs: dict[str, str]) -> Iterator[str]:
    for ref in (node.get("credentials") or {}).values():
        if stubs.get(ref.get("id")) != ref.get("name"):
            yield f"uses the credential {ref.get('name')!r}, which is not in credentials.json"
    parameters = node["parameters"]
    url = str(parameters.get("url") or parameters.get("endpointUrl") or "")
    credentials = {ref.get("id") for ref in (node.get("credentials") or {}).values()}
    calls_sentinel = bool(credentials & SENTINEL_CREDENTIALS) or "SENTINEL_URL" in url
    if url and calls_sentinel and not url.startswith(SENTINEL_URL):
        yield f"calls Sentinel without the base URL: start the URL with {SENTINEL_URL}"
    if url and not calls_sentinel and SENTINEL_ROUTE.search(url) and "$env." not in url:
        yield "calls what looks like a Sentinel route without the base URL"
    if node["type"] != HTTP_REQUEST:
        return
    if not node.get("retryOnFail") or int(node.get("maxTries", 0)) < 2:
        yield "does not retry: turn on Retry On Fail with at least 2 tries"
    options = parameters.get("options") or {}
    if not options.get("timeout"):
        yield "has no timeout"
    if not node.get("onError"):
        yield "has no error handling: choose an On Error setting"


def _is_test_webhook(node: dict[str, Any]) -> bool:
    parameters = node["parameters"]
    return (
        node["type"] == "n8n-nodes-base.webhook"
        and bool(TEST_PATH.match(str(parameters.get("path", ""))))
        and parameters.get("authentication") == "headerAuth"
        and (node.get("credentials") or {}).get("httpHeaderAuth", {}).get("id")
        == TEST_TOKEN_CREDENTIAL
    )


def _called_workflows(workflow: dict[str, Any]) -> set[str]:
    called = set()
    for node in workflow["nodes"]:
        if node["type"] == "n8n-nodes-base.executeWorkflow":
            target = node["parameters"].get("workflowId")
            called.add(str(target.get("value") if isinstance(target, dict) else target))
    return called


def _strings(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, dict):
        for child_key, child in value.items():
            yield from _strings(child, child_key)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child, key)
    elif isinstance(value, str) and value:
        yield key, value
