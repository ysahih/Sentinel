"""Prepare the local .env for the n8n profile without touching values that are already set."""

import json
import re
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

from app.core.auth import ApiToken, Role, hash_token

HEADER = "# n8n automation (written by `make n8n-up`, see docs/integrations/n8n.md)"


@dataclass(frozen=True)
class ServiceToken:
    """A Sentinel API token that n8n presents, and the .env variable that holds it."""

    variable: str
    name: str
    role: Role


SERVICE_TOKENS = (
    ServiceToken("N8N_SENTINEL_OPERATOR_TOKEN", "n8n-operator", "operator"),
    ServiceToken("N8N_SENTINEL_APPROVER_TOKEN", "n8n-approver", "approver"),
)


def read_env(path: Path) -> dict[str, str]:
    """The set (non-empty) values of a .env file."""
    return {key: value for key, value in dotenv_values(path).items() if value}


def write_values(path: Path, updates: dict[str, str]) -> None:
    """Replace each variable's line in place, or append it; other lines are kept as they are."""
    lines = path.read_text().splitlines()
    pending = dict(updates)
    for index, line in enumerate(lines):
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match and match.group(1) in pending:
            key = match.group(1)
            lines[index] = _line(key, pending.pop(key))
    if pending:
        if HEADER not in lines:
            lines += ["", HEADER]
        lines += [_line(key, value) for key, value in pending.items()]
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)


def _line(key: str, value: str) -> str:
    # Single quotes keep JSON and symbols literal for both python-dotenv and Docker Compose.
    return f"{key}='{value}'"


def prepare(path: Path, example: Path) -> list[str]:
    """Fill in what the n8n profile needs and report each change (never the secret values)."""
    notes: list[str] = []
    if not path.exists():
        shutil.copyfile(example, path)
        notes.append(f"created {path.name} from {example.name}")
    values = read_env(path)
    updates: dict[str, str] = {}
    if "N8N_ENCRYPTION_KEY" not in values:
        updates["N8N_ENCRYPTION_KEY"] = secrets.token_hex(32)
        notes.append("generated N8N_ENCRYPTION_KEY (keep it: n8n's credentials depend on it)")
    if "N8N_TEST_WEBHOOK_TOKEN" not in values:
        updates["N8N_TEST_WEBHOOK_TOKEN"] = secrets.token_urlsafe(32)
        notes.append("generated N8N_TEST_WEBHOOK_TOKEN for the workflows' test-mode webhooks")
    if "SENTINEL_WEBHOOK_SECRET" not in values:
        updates["SENTINEL_WEBHOOK_SECRET"] = secrets.token_urlsafe(32)
        notes.append("generated SENTINEL_WEBHOOK_SECRET, shared by Sentinel and n8n")

    listed = json.loads(values.get("SENTINEL_API_TOKENS", "[]"))
    entries = [ApiToken.model_validate(item) for item in listed]
    had_tokens = bool(entries)
    for service in SERVICE_TOKENS:
        current = values.get(service.variable)
        if current and any(entry.sha256 == hash_token(current) for entry in entries):
            continue
        token = secrets.token_urlsafe(32)
        entries = [entry for entry in entries if entry.name != service.name]
        entries.append(ApiToken(name=service.name, role=service.role, sha256=hash_token(token)))
        updates[service.variable] = token
        notes.append(f"created the Sentinel token {service.name} ({service.role})")
    if any(service.variable in updates for service in SERVICE_TOKENS):
        payload = [entry.model_dump() for entry in entries]
        updates["SENTINEL_API_TOKENS"] = json.dumps(payload, separators=(",", ":"))
        if not had_tokens and "SENTINEL_ANONYMOUS_ROLE" not in values:
            # Without tokens, anonymous callers had every role; keep that for local development.
            updates["SENTINEL_ANONYMOUS_ROLE"] = "approver"
            notes.append(
                "set SENTINEL_ANONYMOUS_ROLE=approver so local use without a token works as before"
            )
    if updates:
        write_values(path, updates)
    return notes
