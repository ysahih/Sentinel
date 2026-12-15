import io
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest

from app.core.auth import authenticate, hash_token
from integrations.n8n import __main__ as cli
from integrations.n8n.envfile import prepare, read_env, write_values
from integrations.n8n.workflow_files import (
    PLACEHOLDER,
    WorkflowExportError,
    credential_ids,
    export_archive,
    file_name,
    load_stubs,
    render_credentials,
    sanitize,
)

STUBS: list[dict[str, Any]] = [
    {
        "id": "sentinelOperator",
        "name": "Sentinel operator",
        "type": "httpHeaderAuth",
        "data": {"name": "Authorization", "value": "Bearer ${OPERATOR}"},
    },
    {
        "id": "discordWebhook",
        "name": "Discord",
        "type": "discordWebhookApi",
        "data": {"webhookUri": "${DISCORD_URL}"},
    },
]


def _tokens(env: dict[str, str]) -> list[Any]:
    from app.core.auth import ApiToken

    return [ApiToken.model_validate(item) for item in json.loads(env["SENTINEL_API_TOKENS"])]


def test_prepare_creates_env_and_service_tokens_that_authenticate(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text("SENTINEL_ENV=dev\nSENTINEL_WEBHOOK_SECRET=\n")
    env_path = tmp_path / ".env"

    notes = prepare(env_path, example)

    env = read_env(env_path)
    assert env["SENTINEL_ENV"] == "dev"
    assert len(env["SENTINEL_WEBHOOK_SECRET"]) >= 16
    assert len(env["N8N_ENCRYPTION_KEY"]) == 64
    tokens = _tokens(env)
    operator = authenticate(tokens, None, f"Bearer {env['N8N_SENTINEL_OPERATOR_TOKEN']}")
    approver = authenticate(tokens, None, f"Bearer {env['N8N_SENTINEL_APPROVER_TOKEN']}")
    assert (operator.name, operator.role) == ("n8n-operator", "operator")
    assert (approver.name, approver.role) == ("n8n-approver", "approver")
    # Local use without a token keeps working as it did before any token existed.
    assert env["SENTINEL_ANONYMOUS_ROLE"] == "approver"
    assert env_path.stat().st_mode & 0o777 == 0o600
    # Notes name what changed, never a secret value.
    assert not any(env["N8N_SENTINEL_OPERATOR_TOKEN"] in note for note in notes)
    assert env_path.read_text().count("SENTINEL_WEBHOOK_SECRET=") == 1


def test_prepare_is_idempotent_and_keeps_existing_tokens(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text("")
    env_path = tmp_path / ".env"
    existing = {"name": "ana", "role": "viewer", "sha256": hash_token("ana-token")}
    env_path.write_text(f"SENTINEL_API_TOKENS='{json.dumps([existing])}'\n")

    prepare(env_path, example)
    first = env_path.read_text()
    assert prepare(env_path, example) == []
    assert env_path.read_text() == first

    env = read_env(env_path)
    assert [token.name for token in _tokens(env)] == ["ana", "n8n-operator", "n8n-approver"]
    # Tokens already existed, so anonymous access is not widened.
    assert "SENTINEL_ANONYMOUS_ROLE" not in env


def test_prepare_replaces_a_service_token_whose_hash_was_removed(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text("")
    env_path = tmp_path / ".env"
    prepare(env_path, example)
    old = read_env(env_path)["N8N_SENTINEL_OPERATOR_TOKEN"]
    write_values(env_path, {"SENTINEL_API_TOKENS": "[]"})

    prepare(env_path, example)

    env = read_env(env_path)
    assert env["N8N_SENTINEL_OPERATOR_TOKEN"] != old
    assert sorted(token.name for token in _tokens(env)) == ["n8n-approver", "n8n-operator"]


def test_render_credentials_fills_values_and_keeps_incomplete_existing_ones() -> None:
    rendered, untouched = render_credentials(STUBS, {"OPERATOR": 'tok"en'}, {"discordWebhook"})
    assert rendered == [{**STUBS[0], "data": {"name": "Authorization", "value": 'Bearer tok"en'}}]
    assert untouched == ["Discord"]


def test_render_credentials_creates_missing_incomplete_ones_empty() -> None:
    rendered, untouched = render_credentials(STUBS, {}, existing={"sentinelOperator"})
    # The operator stub is incomplete too, and n8n has it already: left alone.
    assert untouched == ["Sentinel operator"]
    assert rendered == [{**STUBS[1], "data": {"webhookUri": ""}}]


def test_credential_ids_reads_an_export_or_a_message() -> None:
    assert credential_ids('[{"id": "a", "data": "x"}, {"name": "no id"}]') == {"a"}
    assert credential_ids("No credentials found with specified filters") == set()


def test_repository_stubs_hold_placeholders_only() -> None:
    stubs = load_stubs(Path(cli.HERE / "credentials.json"))
    assert {stub["name"] for stub in stubs} >= {"Sentinel operator", "Sentinel approver"}
    for stub in stubs:
        # Every text value comes from the environment (a default may be written here), except
        # the header name of header credentials, which is not a secret.
        values = [v for k, v in stub["data"].items() if isinstance(v, str) and k != "name"]
        assert values
        assert all(PLACEHOLDER.search(value) for value in values), stub["name"]


def _workflow(**overrides: Any) -> dict[str, Any]:
    workflow: dict[str, Any] = {
        "id": "w1InboxToSentinel",
        "name": "W1 · Inbox to Sentinel",
        "active": True,
        "versionId": "abc",
        "createdAt": "2026-12-15T00:00:00Z",
        "shared": [{"projectId": "personal"}],
        "pinData": {"Webhook": [{"json": {"email": "someone@example.org"}}]},
        "staticData": {"lastUid": 42},
        "meta": {"instanceId": "1234"},
        "settings": {"executionOrder": "v1"},
        "connections": {},
        "nodes": [
            {
                "name": "Upload",
                "type": "n8n-nodes-base.httpRequest",
                "credentials": {"httpHeaderAuth": {"id": "Xy12", "name": "Sentinel operator"}},
            }
        ],
    }
    workflow.update(overrides)
    return workflow


def test_sanitize_keeps_definition_and_maps_credentials_to_stubs() -> None:
    clean = sanitize(_workflow(), STUBS)
    assert set(clean) == {"id", "name", "nodes", "connections", "settings", "active"}
    assert clean["active"] is False
    assert clean["nodes"][0]["credentials"] == {
        "httpHeaderAuth": {"id": "sentinelOperator", "name": "Sentinel operator"}
    }


def test_sanitize_refuses_a_credential_without_stub() -> None:
    node = {"name": "Mail", "credentials": {"imap": {"id": "9", "name": "My Gmail"}}}
    with pytest.raises(WorkflowExportError, match="My Gmail"):
        sanitize(_workflow(nodes=[node]), STUBS)


def test_file_name_is_a_slug_of_the_workflow_name() -> None:
    assert file_name("W1 · Inbox to Sentinel") == "w1-inbox-to-sentinel.json"
    with pytest.raises(WorkflowExportError):
        file_name("···")


def _archive(*workflows: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        tar.addfile(tarfile.TarInfo("./"))
        for index, workflow in enumerate(workflows):
            data = json.dumps(workflow).encode()
            info = tarfile.TarInfo(f"./{index}.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_export_archive_writes_one_sanitized_file_per_workflow(tmp_path: Path) -> None:
    second = _workflow(id="w3", name="W3 · Weekly digest", nodes=[])
    written = export_archive(_archive(_workflow(), second), STUBS, tmp_path)
    assert written == ["w1-inbox-to-sentinel.json", "w3-weekly-digest.json"]
    stored = (tmp_path / "w1-inbox-to-sentinel.json").read_text()
    assert stored.endswith("}\n")
    assert "someone@example.org" not in stored
    assert "instanceId" not in stored


def test_export_archive_refuses_two_workflows_with_one_file_name(tmp_path: Path) -> None:
    with pytest.raises(WorkflowExportError, match="rename"):
        export_archive(_archive(_workflow(), _workflow(id="other")), STUBS, tmp_path)


def test_cli_env_credentials_and_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env.example").write_text("")
    here = tmp_path / "n8n"
    (here / "workflows").mkdir(parents=True)
    (here / "credentials.json").write_text(json.dumps(STUBS))
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "HERE", here)
    monkeypatch.delenv("OPERATOR", raising=False)
    monkeypatch.delenv("DISCORD_URL", raising=False)

    assert cli.main(["env"]) == 0
    assert "created .env" in capsys.readouterr().err

    write_values(tmp_path / ".env", {"OPERATOR": "from-dotenv"})
    monkeypatch.setenv("DISCORD_URL", "https://discord.test/hook")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["credentials"]) == 0
    out = capsys.readouterr()
    assert [item["id"] for item in json.loads(out.out)] == ["sentinelOperator", "discordWebhook"]
    assert "from-dotenv" in out.out
    assert out.err == ""

    monkeypatch.delenv("DISCORD_URL")
    monkeypatch.setattr("sys.stdin", io.StringIO('[{"id": "discordWebhook"}]'))
    cli.main(["credentials"])
    assert "kept 'Discord' as it is in n8n" in capsys.readouterr().err

    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(_archive(_workflow()))))
    assert cli.main(["export"]) == 0
    assert "wrote workflows/w1-inbox-to-sentinel.json" in capsys.readouterr().err
    assert (here / "workflows" / "w1-inbox-to-sentinel.json").exists()


def test_cli_export_reports_an_empty_export(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"")))
    assert cli.main(["export"]) == 1
    assert "exported nothing" in capsys.readouterr().err


def test_render_credentials_uses_defaults_for_unset_variables() -> None:
    stub = {
        "id": "inboxImap",
        "name": "Inbox (IMAP)",
        "type": "imap",
        "data": {"user": "${USER_VAR}", "host": "${HOST_VAR:-imap.example.test}", "port": 993},
    }
    assert render_credentials([stub], {"USER_VAR": "me"})[0][0]["data"] == {
        "user": "me",
        "host": "imap.example.test",
        "port": 993,
    }
    assert render_credentials([stub], {"HOST_VAR": "h"}, {"inboxImap"}) == ([], ["Inbox (IMAP)"])
