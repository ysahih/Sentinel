import asyncio
import base64
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.webhooks import sign
from app.core.config import Settings
from app.db.models import Alert, Document, Job
from app.llm.base import LLMError
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.main import create_app
from app.worker import queue
from app.worker.runner import FolderWatcher, Worker
from tests.conftest import FIXTURE_PACKS_DIR, PACKS_DIR, REPO_ROOT
from tests.fakes import fields_responder

SECRET = "test-webhook-secret"


def providers() -> Providers:
    return Providers(chat=ScriptedChat(responder=fields_responder), embedder=HashEmbedding(1024))


def settings_for(url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "database_url": url,
        "packs_dirs": [PACKS_DIR, FIXTURE_PACKS_DIR],
        "max_upload_mb": 1,
        "mcp_http_enabled": False,
        "webhook_secret": SECRET,
        "worker_backoff_s": 0,
    }
    return Settings(**(values | overrides))


@pytest.fixture
async def app(postgres_url: str, db_session: AsyncSession) -> AsyncIterator[FastAPI]:
    application = create_app(settings_for(postgres_url), providers=providers())
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


@pytest.fixture
def worker(app: FastAPI) -> Worker:
    return Worker(
        sessionmaker=app.state.sessionmaker,
        registry=app.state.packs,
        providers=app.state.providers,
        settings=app.state.settings,
    )


def body_for(filename: str, content: bytes, document_type: str = "note") -> bytes:
    return json.dumps(
        {
            "filename": filename,
            "document_type": document_type,
            "content_base64": base64.b64encode(content).decode(),
        }
    ).encode()


async def deliver(
    client: AsyncClient,
    body: bytes,
    key: str,
    *,
    pack: str = "dummy",
    secret: str = SECRET,
    timestamp: str | None = None,
) -> Response:
    ts = timestamp or str(int(time.time()))
    return await client.post(
        f"/packs/{pack}/webhooks/documents",
        content=body,
        headers={
            "content-type": "application/json",
            "idempotency-key": key,
            "x-sentinel-timestamp": ts,
            "x-sentinel-signature": sign(secret, ts, body),
        },
    )


async def count(session: AsyncSession, model: type[Any]) -> int:
    session.expire_all()
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


def postmortem(incident_id: str, when: str, severity: str = "SEV3") -> bytes:
    return (
        f"# Postmortem {incident_id}\n\nincident_id: {incident_id}\n\nincident_date: {when}\n\n"
        f"severity: {severity}\n\nroot_cause_category: configuration\n\nPool exhausted.\n"
    ).encode()


async def test_five_concurrent_identical_webhooks_create_one_document(
    client: AsyncClient, worker: Worker, db_session: AsyncSession
) -> None:
    body = body_for("groceries.md", b"# Groceries\n\nBuy tomatoes and basil.")
    responses = await asyncio.gather(*(deliver(client, body, "delivery-1") for _ in range(5)))

    assert sorted(r.status_code for r in responses) == [200, 200, 200, 200, 202]
    payloads = [r.json() for r in responses]
    assert len({p["job"]["id"] for p in payloads}) == 1
    assert sum(not p["duplicate"] for p in payloads) == 1

    assert await worker.drain() == 1
    assert await count(db_session, Job) == 1
    assert await count(db_session, Document) == 1
    job = (await client.get(f"/jobs/{payloads[0]['job']['id']}")).json()
    assert job["status"] == "succeeded"
    assert job["result"]["outcome"] == "created"
    assert job["document_id"] == job["result"]["document_id"]


async def test_distinct_deliveries_of_one_file_still_make_one_document(
    client: AsyncClient, worker: Worker, db_session: AsyncSession
) -> None:
    body = body_for("same.md", b"# Same\n\nSame content.")
    responses = await asyncio.gather(*(deliver(client, body, f"key-{i}") for i in range(5)))
    assert {r.status_code for r in responses} == {202}
    assert await worker.drain() == 5
    assert await count(db_session, Document) == 1
    jobs = (await client.get("/packs/dummy/jobs")).json()
    outcomes = sorted(j["result"]["outcome"] for j in jobs)
    assert outcomes == ["created", "unchanged", "unchanged", "unchanged", "unchanged"]


async def test_reused_key_with_other_body_is_a_conflict(client: AsyncClient) -> None:
    assert (await deliver(client, body_for("a.md", b"# A\n\none"), "k")).status_code == 202
    response = await deliver(client, body_for("a.md", b"# A\n\ntwo"), "k")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "conflict")


async def test_webhook_rejections(client: AsyncClient) -> None:
    body = body_for("a.md", b"# A\n\ntext")
    assert (await deliver(client, body, "k", secret="wrong")).status_code == 401
    stale = str(int(time.time()) - 3600)
    assert (await deliver(client, body, "k", timestamp=stale)).status_code == 401
    unsigned = await client.post(
        "/packs/dummy/webhooks/documents", content=body, headers={"idempotency-key": "k"}
    )
    assert unsigned.status_code == 401
    no_key = await client.post("/packs/dummy/webhooks/documents", content=body)
    assert no_key.status_code == 422

    bad_type = await deliver(client, body_for("a.md", b"x", "invoice"), "k")
    assert (bad_type.status_code, bad_type.json()["error"]["code"]) == (422, "validation_failed")
    not_base64 = json.dumps(
        {"filename": "a.md", "document_type": "note", "content_base64": "@@@"}
    ).encode()
    assert (await deliver(client, not_base64, "k")).status_code == 422
    assert (await deliver(client, b"not json", "k")).status_code == 422
    big = body_for("big.md", b"a" * (1024 * 1024 + 1))
    assert (await deliver(client, big, "k")).status_code == 413
    huge = b"x" * (2 * 1024 * 1024)
    assert (await deliver(client, huge, "k")).status_code == 413
    assert (await deliver(client, body, "k", pack="nope")).status_code == 404


async def test_webhooks_disabled_without_secret(postgres_url: str, db_session: Any) -> None:
    application = create_app(settings_for(postgres_url, webhook_secret=None), providers=providers())
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://t") as c,
    ):
        response = await deliver(c, body_for("a.md", b"# A"), "k")
    assert response.status_code == 404
    assert "disabled" in response.json()["error"]["message"]


async def test_rules_raise_alerts_once(
    client: AsyncClient, worker: Worker, db_session: AsyncSession
) -> None:
    files = [
        ("pm-1.md", postmortem("PM-2026-101", "2026-03-01", "SEV1")),
        ("pm-2.md", postmortem("PM-2026-102", "2026-04-15")),
        ("pm-3.md", postmortem("PM-2026-103", "2026-11-30")),
    ]
    for i, (name, content) in enumerate(files):
        response = await deliver(
            client, body_for(name, content, "postmortem"), f"pm-{i}", pack="it-ops"
        )
        assert response.status_code == 202
        assert await worker.drain() == 1

    alerts = (await client.get("/packs/it-ops/alerts")).json()
    by_rule = sorted((a["rule_id"], a["message"]) for a in alerts)
    assert by_rule == [
        ("high-severity-incident", "SEV1 incident PM-2026-101 on payments-gateway"),
        (
            "recurring-root-cause",
            "Root cause 'configuration' recurred within 90 days (PM-2026-102)",
        ),
    ]

    edited = postmortem("PM-2026-102", "2026-04-15") + b"\nEdited.\n"
    forced = await client.post(
        "/packs/it-ops/documents",
        files={"file": ("pm-2.md", edited)},
        data={"document_type": "postmortem"},
    )
    assert forced.json()["outcome"] == "updated"
    assert forced.json()["alert_ids"] == []
    assert await count(db_session, Alert) == 2


async def test_alerts_api(client: AsyncClient, worker: Worker) -> None:
    note = b"# Urgent\n\ntopic: roof leak\n\npriority: 5\n"
    upload = await client.post(
        "/packs/dummy/documents",
        files={"file": ("urgent.md", note)},
        data={"document_type": "note"},
    )
    [alert_id] = upload.json()["alert_ids"]
    listed = (await client.get("/packs/dummy/alerts", params={"status": "open"})).json()
    assert [(a["id"], a["message"], a["severity"]) for a in listed] == [
        (alert_id, "Urgent note about roof leak", "high")
    ]
    document_id = upload.json()["document"]["id"]
    other = "00000000-0000-0000-0000-000000000000"
    by_document = {"status": "open", "document_id": document_id}
    assert [
        a["id"] for a in (await client.get("/packs/dummy/alerts", params=by_document)).json()
    ] == [alert_id]
    by_other = {"document_id": other}
    assert (await client.get("/packs/dummy/alerts", params=by_other)).json() == []
    patched = await client.patch(f"/alerts/{alert_id}", json={"status": "acknowledged"})
    assert patched.json()["status"] == "acknowledged"
    assert (await client.get("/packs/dummy/alerts", params={"status": "open"})).json() == []
    assert (await client.patch(f"/alerts/{alert_id}", json={"status": "gone"})).status_code == 422
    missing = "00000000-0000-0000-0000-000000000000"
    assert (
        await client.patch(f"/alerts/{missing}", json={"status": "resolved"})
    ).status_code == 404
    assert (await client.get(f"/jobs/{missing}")).status_code == 404


class FailingEmbedding:
    name = "failing"
    dimension = 1024

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> list[list[float]]:
        self.calls += 1
        raise LLMError("embedding backend down")


async def test_retries_then_fails(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession
) -> None:
    embedder = FailingEmbedding()
    flaky = Worker(
        sessionmaker=app.state.sessionmaker,
        registry=app.state.packs,
        providers=Providers(chat=ScriptedChat(responder=fields_responder), embedder=embedder),
        settings=app.state.settings,
    )
    job_id = (await deliver(client, body_for("a.md", b"# A\n\ntext"), "r")).json()["job"]["id"]
    assert await flaky.drain() == 3
    job = (await client.get(f"/jobs/{job_id}")).json()
    assert (job["status"], job["attempts"], embedder.calls) == ("failed", 3, 3)
    assert "embedding provider failed" in job["error"]

    bad = (await deliver(client, body_for("b.md", b"\x00\x01binary"), "b")).json()["job"]["id"]
    assert await flaky.drain() == 1
    job = (await client.get(f"/jobs/{bad}")).json()
    assert (job["status"], job["attempts"]) == ("failed", 1)
    failed = (await client.get("/packs/dummy/jobs", params={"status": "failed"})).json()
    assert {j["id"] for j in failed} == {job_id, bad}


async def test_backoff_and_expired_lease(app: FastAPI, client: AsyncClient) -> None:
    sessionmaker: async_sessionmaker[AsyncSession] = app.state.sessionmaker
    job_id = (await deliver(client, body_for("a.md", b"# A\n\ntext"), "lease")).json()["job"]["id"]
    async with sessionmaker() as session:
        claimed = await queue.claim(session, lease_s=60)
        assert claimed is not None
        claimed_id = claimed.id
        assert str(claimed_id) == job_id
        assert await queue.claim(session, lease_s=60) is None
        await session.execute(
            update(Job)
            .where(Job.id == claimed_id)
            .values(locked_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await session.commit()
        reclaimed = await queue.claim(session, lease_s=60)
        assert reclaimed is not None
        assert (reclaimed.id, reclaimed.attempts) == (claimed_id, 2)
        status = await queue.fail(session, claimed_id, "boom", retryable=True, backoff_s=30)
        assert status == "queued"
        assert await queue.claim(session, lease_s=60) is None


async def test_unknown_job_kind_fails(app: FastAPI, worker: Worker) -> None:
    async with app.state.sessionmaker() as session:
        enqueued = await queue.enqueue(
            session, pack="dummy", kind="mystery", source="api", dedup_key="m", payload={}
        )
    assert await worker.drain() == 1
    async with app.state.sessionmaker() as session:
        job = await session.get(Job, enqueued.job.id)
        assert job is not None
        assert (job.status, job.error) == ("failed", "unknown job kind 'mystery'")


async def test_folder_watch(
    app: FastAPI, worker: Worker, tmp_path: Path, db_session: AsyncSession
) -> None:
    inbox = tmp_path / "dummy" / "note"
    inbox.mkdir(parents=True)
    (tmp_path / "dummy" / "unknown-type").mkdir()
    (tmp_path / "dummy" / "unknown-type" / "x.md").write_text("# X")
    (tmp_path / "it-ops").mkdir()
    (inbox / "ignored.txt.bak").write_text("x")
    path = inbox / "garden.md"
    path.write_text("# Garden\n\ntopic: garden\n\npriority: 1\n")
    watcher = FolderWatcher(tmp_path, app.state.packs, app.state.sessionmaker)

    assert await watcher.scan() == 0, "a new file waits one scan to settle"
    assert await watcher.scan() == 1
    assert await watcher.scan() == 0
    assert await worker.drain() == 1
    assert await count(db_session, Document) == 1

    path.write_text("# Garden\n\ntopic: garden\n\npriority: 4\n")
    os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
    assert await watcher.scan() == 0
    assert await watcher.scan() == 1
    assert await worker.drain() == 1
    assert await count(db_session, Document) == 1
    assert await count(db_session, Alert) == 1

    fresh = FolderWatcher(tmp_path, app.state.packs, app.state.sessionmaker)
    await fresh.scan()
    assert await fresh.scan() == 0, "already queued content is not enqueued again"


async def test_embedded_worker_processes_webhooks(
    postgres_url: str, db_session: AsyncSession, tmp_path: Path
) -> None:
    (tmp_path / "dummy" / "note").mkdir(parents=True)
    (tmp_path / "dummy" / "note" / "w.md").write_text("# Watched\n\nWatched file.")
    application = create_app(
        settings_for(
            postgres_url,
            worker_embedded=True,
            worker_poll_interval_s=0.05,
            watch_dir=tmp_path,
            watch_interval_s=0.05,
        ),
        providers=providers(),
    )
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://t") as c,
    ):
        job_id = (await deliver(c, body_for("e.md", b"# E\n\nembedded"), "e")).json()["job"]["id"]
        for _ in range(200):
            jobs = (await c.get("/packs/dummy/jobs", params={"status": "succeeded"})).json()
            if {job_id} <= {j["id"] for j in jobs} and len(jobs) == 2:
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("embedded worker did not process both jobs")
        sources = sorted(j["source"] for j in jobs)
    assert sources == ["watch", "webhook"]
    assert await count(db_session, Document) == 2


def test_worker_process_stops_on_sigterm(postgres_url: str) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SENTINEL_DATABASE_URL": postgres_url,
        "SENTINEL_PACKS_DIRS": json.dumps([str(FIXTURE_PACKS_DIR)]),
        "SENTINEL_EMBEDDING_PROVIDER": "hash",
        "SENTINEL_LOG_LEVEL": "INFO",
        **{k: v for k, v in os.environ.items() if k.startswith("COVERAGE")},
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert process.stdout is not None
    deadline = time.monotonic() + 30
    started = False
    while time.monotonic() < deadline:
        line = process.stdout.readline()
        if "worker started" in line:
            started = True
            break
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=30) == 0
    assert started
