import asyncio
import json
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent.context import ToolContext, ToolError
from app.agent.graph import AgentDeps, AgentError, StepKind, build_graph
from app.agent.tools import ToolSpec, collect_tools, tool
from app.llm.base import ChatResult, LLMError, Message
from app.llm.fake import ScriptedChat


@tool()
async def lookup(ctx: ToolContext, key: str) -> dict[str, str]:
    """Look up a value."""
    if key == "missing":
        raise ToolError("no such key")
    return {"key": key, "value": f"value-of-{key}"}


@tool()
async def slow(ctx: ToolContext) -> str:
    """Never finishes in time."""
    await asyncio.sleep(10)
    return "late"


@tool()
async def broken(ctx: ToolContext) -> str:
    """Fails unexpectedly."""
    raise RuntimeError("boom")


@tool(write=True)
async def notify(ctx: ToolContext, message: str) -> dict[str, str]:
    """Send a notification."""
    if message == "fail":
        raise ToolError("channel closed")
    return {"sent": message}


TOOLS: dict[str, ToolSpec] = {s.name: s for s in collect_tools(globals())}


class MemoryRecorder:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    async def record(
        self,
        kind: StepKind,
        *,
        name: str | None = None,
        input: Mapping[str, Any] | None = None,
        output: Any = None,
        error: str | None = None,
        usage: ChatResult | None = None,
        latency_ms: float = 0.0,
    ) -> int:
        self.steps.append(
            {"kind": kind, "name": name, "input": input, "output": output, "error": error}
        )
        return len(self.steps) - 1

    def kinds(self) -> list[str]:
        return [s["kind"] for s in self.steps]


def plan(*steps: str) -> str:
    return json.dumps({"steps": list(steps) or ["do it"]})


def call(action: str, **arguments: Any) -> str:
    return json.dumps({"thought": f"use {action}", "action": action, "arguments": arguments})


def finish(answer: str, evidence: Sequence[int] = ()) -> str:
    return json.dumps(
        {
            "thought": "done",
            "action": "finish",
            "arguments": {},
            "answer": answer,
            "evidence": list(evidence),
        }
    )


def make(replies: Sequence[str], **overrides: Any) -> tuple[Any, Any, MemoryRecorder, ScriptedChat]:
    chat = ScriptedChat(replies)
    recorder = MemoryRecorder()
    ctx = ToolContext(pack=cast(Any, SimpleNamespace(name="p")), session=cast(Any, None))
    deps = AgentDeps(
        chat=chat,
        tools=overrides.pop("tools", TOOLS),
        ctx=ctx,
        recorder=recorder,
        instructions="You help with test documents.",
        **overrides,
    )
    graph = build_graph(InMemorySaver())
    config = {"configurable": {"thread_id": "t1", "agent": deps}, "recursion_limit": 60}
    return graph, config, recorder, chat


async def test_read_tool_then_grounded_answer() -> None:
    graph, config, rec, chat = make(
        [plan("lookup a"), call("lookup", key="a"), finish("value-of-a", [2])]
    )
    result = await graph.ainvoke({"task": "What is a?"}, config)
    assert rec.kinds() == ["plan", "decision", "tool", "decision", "verify", "respond"]
    assert rec.steps[2]["output"] == {"key": "a", "value": "value-of-a"}
    final = result["final"]
    assert final == {
        "answer": "value-of-a",
        "grounded": True,
        "evidence": [{"step": 2, "tool": "lookup", "arguments": {"key": "a"}}],
        "changes": [],
        "stop_reason": "finished",
        "tool_calls": 1,
    }
    system = chat.calls[1][0].content
    assert "lookup: Look up a value." in system
    assert "notify [write: needs human approval]" in system
    assert "Never say that something was done" in system
    assert "English" in system
    assert "[step 2] lookup" in chat.calls[2][1].content


async def test_french_task_gets_french_answer_instruction() -> None:
    graph, config, _, chat = make([plan(), finish("Rien")])
    await graph.ainvoke({"task": "Quelle est la valeur de la clé a ?"}, config)
    assert "Write the answer in French" in chat.calls[0][0].content


async def test_write_tool_pauses_for_approval_then_runs() -> None:
    graph, config, rec, _ = make([plan(), call("notify", message="hi"), finish("notified", [4])])
    await graph.ainvoke({"task": "notify the team"}, config)
    snapshot = await graph.aget_state(config)
    assert snapshot.interrupts[0].value == {
        "tool": "notify",
        "arguments": {"message": "hi"},
        "reason": "use notify",
    }
    assert rec.kinds() == ["plan", "decision", "verify"]
    assert rec.steps[2]["output"] == {"status": "awaiting_approval"}

    result = await graph.ainvoke(
        Command(resume={"approved": True, "comment": "ok", "reviewer": "ana"}), config
    )
    assert rec.kinds()[3:] == ["approval", "tool", "decision", "verify", "respond"]
    assert rec.steps[3]["input"] == {"approved": True, "comment": "ok", "reviewer": "ana"}
    assert rec.steps[4]["output"] == {"sent": "hi"}
    assert result["final"]["grounded"] is True
    assert result["final"]["changes"] == [
        {"step": 4, "tool": "notify", "arguments": {"message": "hi"}, "outcome": "applied"}
    ]


async def test_rejected_write_is_not_executed() -> None:
    graph, config, rec, chat = make([plan(), call("notify", message="hi"), finish("not sent")])
    await graph.ainvoke({"task": "notify"}, config)
    result = await graph.ainvoke(Command(resume={"approved": False, "comment": "no"}), config)
    assert "tool" not in rec.kinds()
    assert "rejected by the reviewer: no" in chat.calls[-1][1].content
    assert result["final"]["grounded"] is False
    assert [c["outcome"] for c in result["final"]["changes"]] == ["rejected"]


async def test_arguments_of_other_tools_are_dropped_before_validation() -> None:
    graph, config, rec, _ = make(
        [plan(), call("notify", message="hi", key=None, period=""), finish("x")]
    )
    await graph.ainvoke({"task": "notify"}, config)
    assert rec.steps[1]["output"]["dropped_arguments"] == ["key", "period"]
    snapshot = await graph.aget_state(config)
    assert snapshot.interrupts[0].value["arguments"] == {"message": "hi"}


async def test_failed_write_is_reported_as_not_applied() -> None:
    graph, config, _, _ = make([plan(), call("notify", message="fail"), finish("sent", [4])])
    await graph.ainvoke({"task": "notify"}, config)
    result = await graph.ainvoke(Command(resume={"approved": True}), config)
    assert [c["outcome"] for c in result["final"]["changes"]] == ["failed"]


async def test_invalid_write_arguments_are_sent_back_before_approval() -> None:
    graph, config, rec, chat = make(
        [plan(), call("notify"), call("notify", message="fixed"), finish("x")]
    )
    await graph.ainvoke({"task": "notify"}, config)
    assert rec.steps[2]["kind"] == "verify"
    assert "invalid arguments for notify" in rec.steps[2]["error"]
    assert "Feedback on your previous proposal" in chat.calls[2][1].content
    snapshot = await graph.aget_state(config)
    assert snapshot.interrupts[0].value["arguments"] == {"message": "fixed"}


@pytest.mark.parametrize(
    ("tools_reply", "expected"),
    [
        (call("lookup", key="missing"), "no such key"),
        (call("lookup"), "invalid arguments"),
        (call("broken"), "tool failed: RuntimeError"),
        (call("slow"), "tool timed out"),
    ],
)
async def test_tool_failures_become_observations(tools_reply: str, expected: str) -> None:
    graph, config, rec, chat = make([plan(), tools_reply, finish("could not")], tool_timeout_s=0.05)
    result = await graph.ainvoke({"task": "try"}, config)
    assert expected in rec.steps[2]["error"]
    assert "-> error" in chat.calls[2][1].content
    assert result["final"]["grounded"] is False


async def test_max_steps_forces_a_final_answer() -> None:
    graph, config, _, chat = make(
        [plan(), call("lookup", key="a"), call("lookup", key="b"), finish("partial", [2, 4])],
        max_steps=2,
    )
    result = await graph.ainvoke({"task": "loop"}, config)
    assert result["final"]["stop_reason"] == "max_steps"
    assert result["final"]["tool_calls"] == 2
    assert "step limit is reached" in chat.calls[3][1].content


async def test_ignoring_the_step_limit_fails_the_run() -> None:
    replies = [plan(), *[call("lookup", key=str(i)) for i in range(5)]]
    graph, config, _, _ = make(replies, max_steps=1)
    with pytest.raises(AgentError, match="no usable final answer"):
        await graph.ainvoke({"task": "loop"}, config)


async def test_answer_without_evidence_is_retried_once_then_flagged() -> None:
    graph, config, rec, chat = make(
        [plan(), call("lookup", key="a"), finish("a"), finish("still a", [99])]
    )
    result = await graph.ainvoke({"task": "a?"}, config)
    verifies = [s for s in rec.steps if s["kind"] == "verify"]
    assert verifies[0]["output"]["retry"] is True
    assert "cite the step numbers" in chat.calls[3][1].content
    assert verifies[1]["output"]["retry"] is False
    assert result["final"]["grounded"] is False
    assert result["final"]["evidence"] == []


async def test_unknown_action_is_fed_back() -> None:
    graph, config, rec, _ = make([plan(), call("delete_everything"), finish("ok")])
    await graph.ainvoke({"task": "x"}, config)
    assert rec.steps[1]["error"] == "unknown action 'delete_everything'"


async def test_unparseable_model_output_fails_after_retry() -> None:
    graph, config, _, chat = make(["not json", "{still not"])
    with pytest.raises(AgentError, match="did not match"):
        await graph.ainvoke({"task": "x"}, config)
    assert chat.calls[1][-1].content.startswith("Invalid output")


async def test_provider_error_fails_the_run() -> None:
    def down(messages: Sequence[Message], schema: dict[str, Any] | None) -> str:
        raise LLMError("connection refused")

    graph, config, _, chat = make([])
    chat._responder = down
    with pytest.raises(AgentError, match="language model unavailable"):
        await graph.ainvoke({"task": "x"}, config)


async def test_long_observations_are_truncated() -> None:
    @tool()
    async def big(ctx: ToolContext) -> str:
        """Returns a lot."""
        return "x" * 50_000

    tools = {**TOOLS, "big": collect_tools({"big": big})[0]}
    graph, config, _, chat = make([plan(), call("big"), finish("big", [2])], tools=tools)
    await graph.ainvoke({"task": "x"}, config)
    assert "[truncated" in chat.calls[2][1].content
    assert len(chat.calls[2][1].content) < 10_000
