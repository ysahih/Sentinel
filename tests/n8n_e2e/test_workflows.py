"""The n8n workflows' test modes, run in a real n8n against the scripted Sentinel.

Run by ``integrations/n8n/e2e.sh`` (``make n8n-e2e``), which starts Postgres, Sentinel, n8n and
sets the variables read here; skipped otherwise. The chat webhook n8n posts to is a local sink.
"""

import base64
import json
import os
import re
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from integrations.n8n.envfile import read_env
from tests.conftest import REPO_ROOT
from tests.e2e_server import ALERT_MESSAGE

pytestmark = pytest.mark.skipif(
    not os.environ.get("N8N_E2E_URL"), reason="needs the stack of integrations/n8n/e2e.sh"
)

TEST_PATHS = ("sentinel/w1-test", "sentinel/w2-test", "sentinel/w3-test")
# Approval links ignore bots (link previews); a person opens them in a browser.
BROWSER = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0"}
POSTMORTEM = """# Postmortem PM-2026-990: payment timeouts

incident_id: PM-2026-990
title: Payment timeouts after a pool change
incident_date: 2026-12-01
service: payments-gateway
severity: SEV1
root_cause_category: configuration

The connection pool was lowered during a release and requests timed out for 35 minutes.
"""


class Sink:
    """Collects what n8n posts to the chat webhook."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def add(self, body: dict[str, Any]) -> None:
        with self._lock:
            self.posts.append(body)

    def wait_for(self, pattern: str, timeout: float = 60) -> list[str]:
        """Every message matching ``pattern`` once there is at least one."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                found = [
                    str(p.get("content", ""))
                    for p in self.posts
                    if re.search(pattern, str(p.get("content", "")))
                ]
            if found:
                return found
            time.sleep(0.5)
        raise AssertionError(f"no chat message matches {pattern!r}: {self.posts}")


@pytest.fixture(scope="module")
def sink() -> Iterator[Sink]:
    collected = Sink()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            collected.add(json.loads(self.rfile.read(length) or b"{}"))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    host = os.environ.get("E2E_SINK_HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, int(os.environ.get("E2E_SINK_PORT", "8767"))), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield collected
    server.shutdown()


@pytest.fixture(scope="module")
def env() -> dict[str, str]:
    return read_env(Path(os.environ.get("E2E_ENV_FILE", REPO_ROOT / ".env")))


@pytest.fixture(scope="module")
def n8n(env: dict[str, str]) -> Iterator[httpx.Client]:
    headers = {"X-Test-Token": env["N8N_TEST_WEBHOOK_TOKEN"]}
    with httpx.Client(base_url=os.environ["N8N_E2E_URL"], headers=headers, timeout=300) as client:
        # Published workflows register their webhooks a few seconds after `n8n publish:workflow`.
        deadline = time.monotonic() + 60
        for path in TEST_PATHS:
            while client.post(f"/webhook/{path}", headers={"X-Test-Token": ""}).status_code == 404:
                assert time.monotonic() < deadline, f"/webhook/{path} is not registered"
                time.sleep(1)
        yield client


@pytest.fixture(scope="module")
def sentinel(env: dict[str, str]) -> Iterator[httpx.Client]:
    headers = {"Authorization": f"Bearer {env['N8N_SENTINEL_OPERATOR_TOKEN']}"}
    url = os.environ.get("E2E_SENTINEL_URL", "http://127.0.0.1:8766")
    with httpx.Client(base_url=url, headers=headers, timeout=30) as client:
        yield client


def test_w1_indexes_a_redelivered_attachment_once_and_reports_its_alert(
    n8n: httpx.Client, sentinel: httpx.Client, sink: Sink
) -> None:
    email = {
        "message_id": "<pm-2026-990@example.com>",
        "from": "oncall@example.com",
        "subject": "Postmortem PM-2026-990",
        "filename": "PM-2026-990-payment-timeouts.md",
        "content_base64": base64.b64encode(POSTMORTEM.encode()).decode(),
    }
    first = n8n.post("/webhook/sentinel/w1-test", json=email).json()
    again = n8n.post("/webhook/sentinel/w1-test", json=email).json()

    expected = "SEV1 incident PM-2026-990 on payments-gateway"
    assert first["status"] == "indexed", first
    assert (first["pack"], first["document_type"], first["duplicate"]) == (
        "it-ops",
        "postmortem",
        False,
    )
    assert {"severity": "high", "message": expected} in [
        {"severity": a["severity"], "message": a["message"]} for a in first["alerts"]
    ]
    assert again["status"] == "indexed"
    assert again["duplicate"] is True
    assert again["document_id"] == first["document_id"]

    documents = sentinel.get("/packs/it-ops/documents").json()
    assert [d["source_name"] for d in documents].count(email["filename"]) == 1
    alerts = sentinel.get(
        "/packs/it-ops/alerts", params={"document_id": first["document_id"]}
    ).json()
    assert expected in [a["message"] for a in alerts]

    posted = sink.wait_for(r"PM-2026-990-payment-timeouts\.md")
    assert any(f"[high] {expected}" in text and "Indexed in it-ops" in text for text in posted)
    assert any("Already received" in text for text in sink.wait_for("Already received"))


def _decide(
    n8n: httpx.Client, sentinel: httpx.Client, sink: Sink, incident: str, decision: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Starts W2 for ``incident``, opens the link from the chat message; returns outcome, run."""
    request = n8n.post(
        "/webhook/sentinel/w2-test", json={"incident_id": incident, "pack": "it-ops"}
    ).json()
    assert request["status"] == "awaiting_approval", request
    assert request["action"]["tool"] == "create_alert"
    message = sink.wait_for(rf"Approval needed\*\* for incident {incident}\b")[-1]
    link = re.search(rf"{decision.title()}: (\S+)", message)
    assert link is not None, message
    assert link.group(1) == request[f"{decision}_url"]

    outcome = httpx.get(link.group(1), headers=BROWSER, timeout=300).json()
    run = sentinel.get(f"/agent/runs/{request['run_id']}").json()
    return outcome, run


def test_w2_relays_approve_and_reject_from_the_chat_link(
    n8n: httpx.Client, sentinel: httpx.Client, sink: Sink
) -> None:
    outcome, run = _decide(n8n, sentinel, sink, "PM-2026-034", "approve")
    assert (outcome["status"], outcome["decided"]) == ("completed", "approved"), outcome
    assert [(c["tool"], c["outcome"]) for c in outcome["changes"]] == [("create_alert", "applied")]
    approval = next(s for s in run["steps"] if s["kind"] == "approval")
    assert approval["input"]["reviewer"] == "n8n-approver"
    assert approval["input"]["approved"] is True
    posted = sink.wait_for(r"\*\*Incident PM-2026-034\*\* \(it-ops\): run completed")
    assert any("create_alert" in text and "applied" in text for text in posted)

    outcome, run = _decide(n8n, sentinel, sink, "PM-2026-044", "reject")
    assert (outcome["status"], outcome["decided"]) == ("completed", "rejected"), outcome
    assert [(c["tool"], c["outcome"]) for c in outcome["changes"]] == [("create_alert", "rejected")]
    approval = next(s for s in run["steps"] if s["kind"] == "approval")
    assert approval["input"]["reviewer"] == "n8n-approver"
    assert approval["input"]["approved"] is False
    posted = sink.wait_for(r"\*\*Incident PM-2026-044\*\* \(it-ops\): run completed")
    assert any("rejected" in text for text in posted)

    alerts = sentinel.get("/packs/it-ops/alerts").json()
    assert [a["message"] for a in alerts].count(ALERT_MESSAGE) == 1


def test_w3_digest_covers_both_packs_with_citations(n8n: httpx.Client, sink: Sink) -> None:
    digest = n8n.post("/webhook/sentinel/w3-test").json()
    sections = {s["pack"]: s for s in digest["packs"]}
    assert set(sections) == {"it-ops", "qhse"}, digest
    assert digest["citation_count"] >= 1
    for section in sections.values():
        assert section["new_documents"], section
        assert section["answer"], section
    assert any(s["citations"] for s in sections.values())
    assert "<h1>Sentinel weekly digest</h1>" in digest["html"]
    posted = sink.wait_for(r"Sentinel weekly digest")
    assert any("__" in text and "qhse" in text.lower() for text in posted)
