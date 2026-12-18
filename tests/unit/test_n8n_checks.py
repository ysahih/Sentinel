import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from integrations.n8n import __main__ as cli
from integrations.n8n.checks import (
    SENTINEL_URL,
    check_credentials,
    check_directory,
    leaks,
    workflows_with_test_mode,
)
from integrations.n8n.workflow_files import load_stubs
from tests.conftest import REPO_ROOT

WORKFLOWS = sorted((cli.HERE / "workflows").glob("*.json"))


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((cli.HERE / "workflows" / name).read_text())
    return data


@pytest.fixture
def copy_dir(tmp_path: Path) -> Path:
    target = tmp_path / "n8n"
    (target / "workflows").mkdir(parents=True)
    shutil.copy(cli.HERE / "credentials.json", target)
    for path in WORKFLOWS:
        shutil.copy(path, target / "workflows")
    return target


def _edit(directory: Path, name: str, change: Any) -> None:
    path = directory / "workflows" / name
    workflow = json.loads(path.read_text())
    change(workflow)
    path.write_text(json.dumps(workflow, indent=2))


def _node(workflow: dict[str, Any], name: str) -> dict[str, Any]:
    return next(node for node in workflow["nodes"] if node["name"] == name)


def test_repository_n8n_files_pass_every_check() -> None:
    assert len(WORKFLOWS) == 6
    assert check_directory(cli.HERE) == []


def test_compose_pins_the_n8n_image() -> None:
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    assert re.search(r"image: n8nio/n8n:\d+\.\d+\.\d+\n", compose)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('"url": "https://discord.com/api/webhooks/123456/abc"', "a Discord webhook"),
        ('"url": "https://hooks.slack.com/services/T0/B0/x"', "a Slack webhook"),
        ('"value": "Bearer 9f8e7d6c5b4a39281706f5e4d3c2b1a0"', "a bearer token"),
        ('"key": "AIzaSyA1234567890abcdefghijklmnopqrstu"', "a Google API key"),
        ('"secret": "GOCSPX-abcdefghijklmnop"', "a Google OAuth secret"),
        ('"token": "hf_abcdefghijklmnopqrstuvwxyz"', "an API key"),
        ('"dsn": "postgresql://user:hunter2@db.internal/app"', "a password in a URL"),
        ('"meta": {"instanceId": "x"}', "an n8n instance id"),
        ('"secret": "Zt3kq9V0xYp2Lw8sRb6NcU1mHa4Ej7Df5Gi"', "a token-like string"),
        ('"to": "jane.doe@gmail.com"', "an email address"),
        ('"url": "https://n8n.mycompany.fr/webhook/x"', "names the host 'n8n.mycompany.fr'"),
    ],
)
def test_leaks_finds_secrets_addresses_and_real_urls(text: str, expected: str) -> None:
    assert any(expected in leak for leak in leaks(text)), list(leaks(text))


def test_leaks_allows_local_hosts_uuids_and_example_addresses() -> None:
    text = json.dumps(
        {
            "id": "03293033-b887-5282-887b-6c25cf1b4dc8",
            "urls": ["http://localhost:5678/", "http://api:8000", "http://host.docker.internal"],
            "from": "digest@example.com",
            "url": SENTINEL_URL + "/packs",
        }
    )
    assert list(leaks(text)) == []


def test_check_credentials_wants_placeholders() -> None:
    stubs = load_stubs(cli.HERE / "credentials.json")
    assert list(check_credentials(stubs)) == []
    leaked = copy.deepcopy(stubs)
    leaked[0]["data"]["value"] = "Bearer literal"
    assert [p for p in check_credentials(leaked) if "not a ${VARIABLE} placeholder" in p]


def test_a_leaked_value_fails_the_directory_check(copy_dir: Path) -> None:
    def leak(workflow: dict[str, Any]) -> None:
        _node(workflow, "Post to chat")["parameters"]["url"] = (
            "https://discord.com/api/webhooks/1234567890/secret"
        )

    _edit(copy_dir, "w1-inbox-to-sentinel.json", leak)
    problems = [str(p) for p in check_directory(copy_dir)]
    assert "workflows/w1-inbox-to-sentinel.json: contains a Discord webhook" in problems


def test_http_nodes_calling_sentinel_need_base_url_retries_timeout_and_error_handling(
    copy_dir: Path,
) -> None:
    def break_it(workflow: dict[str, Any]) -> None:
        node = _node(workflow, "Get job")
        node["parameters"]["url"] = "http://localhost:8000/jobs/1"
        node["retryOnFail"] = False
        del node["parameters"]["options"]["timeout"]
        del node["onError"]

    _edit(copy_dir, "w1-inbox-to-sentinel.json", break_it)
    messages = {p.message for p in check_directory(copy_dir)}
    prefix = "node 'Get job' "
    assert prefix + f"calls Sentinel without the base URL: start the URL with {SENTINEL_URL}" in (
        messages
    )
    assert prefix + "does not retry: turn on Retry On Fail with at least 2 tries" in messages
    assert prefix + "has no timeout" in messages
    assert prefix + "has no error handling: choose an On Error setting" in messages


def test_a_sentinel_route_without_credentials_still_needs_the_base_url(copy_dir: Path) -> None:
    def break_it(workflow: dict[str, Any]) -> None:
        _node(workflow, "Post to chat")["parameters"]["url"] = "http://api:8000/packs/x/alerts"

    _edit(copy_dir, "w1-inbox-to-sentinel.json", break_it)
    messages = {p.message for p in check_directory(copy_dir)}
    assert "node 'Post to chat' calls what looks like a Sentinel route without the base URL" in (
        messages
    )


def test_unknown_credentials_instance_state_and_dangling_connections_are_reported(
    copy_dir: Path,
) -> None:
    def break_it(workflow: dict[str, Any]) -> None:
        _node(workflow, "Get job")["credentials"]["httpHeaderAuth"]["name"] = "My token"
        workflow["pinData"] = {}
        workflow["active"] = True
        workflow["connections"]["Ghost"] = {"main": [[{"node": "Report", "type": "main"}]]}

    _edit(copy_dir, "w1-inbox-to-sentinel.json", break_it)
    messages = {p.message for p in check_directory(copy_dir)}
    assert "node 'Get job' uses the credential 'My token', which is not in credentials.json" in (
        messages
    )
    assert "holds instance state ['pinData']: export it with `make n8n-export`" in messages
    assert "is stored active" in messages
    assert "connects a node that does not exist: 'Ghost'" in messages


def test_test_modes_include_triggers_that_call_a_workflow_with_one() -> None:
    workflows = [_load(path.name) for path in WORKFLOWS]
    assert workflows_with_test_mode(workflows) == {w["id"] for w in workflows}
    w1 = _load("w1-inbox-to-sentinel.json")
    imap = _load("w1-inbox-trigger-imap.json")
    w1["nodes"] = [n for n in w1["nodes"] if n["name"] != "Test request"]
    assert workflows_with_test_mode([w1, imap]) == set()


def test_a_workflow_without_test_mode_fails(copy_dir: Path) -> None:
    def drop(workflow: dict[str, Any]) -> None:
        _node(workflow, "Test request")["parameters"]["authentication"] = "none"

    _edit(copy_dir, "w3-weekly-digest.json", drop)
    problems = [p for p in check_directory(copy_dir) if "has no test mode" in p.message]
    assert [p.path for p in problems] == ["workflows/w3-weekly-digest.json"]


def test_invalid_json_is_reported(copy_dir: Path) -> None:
    (copy_dir / "workflows" / "broken.json").write_text("{")
    assert any("is not valid JSON" in str(p) for p in check_directory(copy_dir))


def test_cli_check_reports_problems(
    copy_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["check"]) == 0
    assert "no problem found" in capsys.readouterr().err
    (copy_dir / "workflows" / "broken.json").write_text("{")
    monkeypatch.setattr(cli, "HERE", copy_dir)
    assert cli.main(["check"]) == 1
    assert "broken.json: is not valid JSON" in capsys.readouterr().err
