"""CI subset of the evaluation suite: real corpora and golden sets, mocked language model.

Retrieval runs for real (keyword search plus hash embeddings), so its scores are a
regression guard. The LLM-dependent suites run with deterministic fakes to check the
harness end to end without a model or API key.
"""

import json
import os
import re
import subprocess
import sys
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.tools import CORE_TOOL_NAMES
from app.core.config import Settings
from app.evals.dataset import ExtractionItem, load_golden
from app.evals.runner import EvalConfig, evaluate
from app.ingestion.loaders import EXTENSIONS
from app.ingestion.pipeline import Ingestor
from app.llm.base import Message
from app.llm.factory import Providers
from app.llm.fake import HashEmbedding, ScriptedChat
from app.packs.registry import PackRegistry
from app.runtime import Runtime, open_runtime
from tests.conftest import PACKS_DIR, REPO_ROOT
from tests.fakes import extraction_responder, grounded_responder

REGISTRY = PackRegistry.discover([PACKS_DIR], CORE_TOOL_NAMES)
GOLDEN = {name: load_golden(REGISTRY.get(name).root) for name in ("it-ops", "qhse")}

# Keyword recall@8 measured at 0.95 for both packs; the floor tolerates one lost item.
# Scores with real models are in docs/evals.md.
MIN_KEYWORD_RECALL = {"it-ops": 0.9, "qhse": 0.9}


@pytest.fixture
async def corpus(db_session: AsyncSession) -> AsyncSession:
    chat = ScriptedChat(responder=extraction_responder)
    ingestor = Ingestor(db_session, embedder=HashEmbedding(1024), chat=chat)
    for name in GOLDEN:
        pack = REGISTRY.get(name)
        for path in sorted(pack.data_dir.glob("*/*")):
            if path.suffix.lower() in EXTENSIONS:
                await ingestor.ingest(
                    pack,
                    filename=path.name,
                    content=path.read_bytes(),
                    document_type=path.parent.name,
                )
    return db_session


def oracle(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
    """Extraction replies with the golden fields; agent decisions follow a fixed script."""
    title = (schema or {}).get("title", "")
    content = messages[-1].content
    if title in ("IncidentRecord", "IncidentReportFields"):
        for golden in GOLDEN.values():
            for item in golden.of_kind(ExtractionItem):
                if re.search(rf"\b{item.document}\b", content):
                    return json.dumps({"title": item.document, **item.fields})
    if title == "_Plan":
        return json.dumps({"steps": ["check"]})
    if "action" in (schema or {}).get("properties", {}):
        if "[step 2] check_slo_breach" in content:
            return json.dumps(
                {
                    "thought": "done",
                    "action": "finish",
                    "arguments": {},
                    "answer": "The SLO was breached: 62 minutes consumed.",
                    "evidence": [2],
                }
            )
        return json.dumps(
            {
                "thought": "check",
                "action": "check_slo_breach",
                "arguments": {"service": "payments-gateway", "period": "2026-10"},
                "answer": "",
                "evidence": [],
            }
        )
    return grounded_responder(messages, schema)


@pytest.fixture
async def runtime(postgres_url: str, corpus: AsyncSession) -> AsyncIterator[Runtime]:
    settings = Settings(env="test", database_url=postgres_url, packs_dirs=[PACKS_DIR])
    providers = Providers(chat=ScriptedChat(responder=oracle), embedder=HashEmbedding(1024))
    async with open_runtime(settings, REGISTRY, providers=providers) as rt:
        yield rt


@pytest.mark.parametrize("name", ["it-ops", "qhse"])
async def test_keyword_retrieval_regression(runtime: Runtime, name: str) -> None:
    result = await evaluate(
        runtime,
        REGISTRY.get(name),
        GOLDEN[name],
        suites=["retrieval"],
        config=EvalConfig(mode="keyword"),
    )
    metrics = result["suites"]["retrieval"]["metrics"]
    assert metrics["n"] == 20
    assert metrics["recall_at_k"] >= MIN_KEYWORD_RECALL[name], metrics


async def test_harness_with_mocked_model(runtime: Runtime) -> None:
    result = await evaluate(
        runtime,
        REGISTRY.get("it-ops"),
        GOLDEN["it-ops"],
        suites=["qa", "agent", "extraction"],
        limit=1,
    )
    suites = result["suites"]
    assert result["chat_model"] == "fake/scripted"
    assert suites["qa"]["metrics"]["citation_validity"] == 1.0
    assert suites["qa"]["items"][0]["grounded"] is True
    agent = suites["agent"]["items"][0]
    assert agent["tools_called"] == ["check_slo_breach"]
    assert agent["success"] is True, agent
    assert suites["extraction"]["metrics"] == suites["extraction"]["metrics"] | {
        "n": 1,
        "field_accuracy": 1.0,
        "document_exact_match": 1.0,
        "failures": 0,
    }


async def test_approval_items_are_rejected_after_scoring(runtime: Runtime) -> None:
    golden = GOLDEN["it-ops"]
    approval_item = next(i for i in golden.items if getattr(i, "expect_approval", False))
    script = [
        json.dumps(
            {
                "thought": "alert",
                "action": "create_alert",
                "arguments": {"severity": "high", "message": "SLO breached"},
                "answer": "",
                "evidence": [],
            }
        ),
        json.dumps(
            {
                "thought": "done",
                "action": "finish",
                "arguments": {},
                "answer": "Breached; alert proposed.",
                "evidence": [],
            }
        ),
    ]

    def respond(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
        if (schema or {}).get("title") == "_Plan":
            return json.dumps({"steps": ["alert"]})
        return script.pop(0)

    runtime.providers.chat._responder = respond  # type: ignore[attr-defined]
    subset = type(golden)(items=[approval_item])
    result = await evaluate(runtime, REGISTRY.get("it-ops"), subset, suites=["agent"])
    item = result["suites"]["agent"]["items"][0]
    assert item["approval_requested"] is True
    assert item["approval_ok"] is True
    assert item["status"] == "completed"
    assert item["tools_called"] == []


def test_command_line_run_and_report(postgres_url: str, tmp_path: Path) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SENTINEL_DATABASE_URL": postgres_url,
        "SENTINEL_EMBEDDING_PROVIDER": "hash",
        "SENTINEL_AGENT_CHECKPOINTER": "memory",
        "SENTINEL_LOG_LEVEL": "WARNING",
        **{k: v for k, v in os.environ.items() if k.startswith("COVERAGE")},
    }
    run = subprocess.run(  # noqa: S603 - fixed arguments plus a pytest tmp_path
        [
            sys.executable,
            "-m",
            "app.evals",
            "run",
            "--pack",
            "it-ops",
            "--suites",
            "retrieval",
            "--mode",
            "keyword",
            "--limit",
            "2",
            "--out",
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert run.stdout.startswith("retrieval {")
    [saved] = tmp_path.glob("*-it-ops-*-keyword-k8.json")
    assert json.loads(saved.read_text())["suites"]["retrieval"]["metrics"]["n"] == 2

    report = subprocess.run(  # noqa: S603 - fixed arguments plus a pytest tmp_path
        [sys.executable, "-m", "app.evals", "report", str(saved)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert "### retrieval" in report.stdout
    assert saved.name in report.stdout
