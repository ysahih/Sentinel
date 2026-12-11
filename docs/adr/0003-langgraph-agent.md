# ADR 0003: LangGraph for the agent, with schema-constrained decisions

- Status: accepted
- Date: 2026-12-11

## Context

The agent has to plan, call tools, verify its proposals, pause for human approval before any write action, and stop within a step budget. A run that is waiting for approval can wait for hours, so its state has to survive process restarts. Every step (decisions, tool calls, tokens, latency) must be stored for inspection. The agent must work with every configured chat provider, including a 7B local model served by Ollama.

## Decision

**Orchestration: LangGraph, and only for the agent.** The graph is `plan → decide → act | verify → approval → respond`:

- `decide` returns either a tool call or `finish`. Read tools go to `act` and back to `decide`. Write tools and `finish` go to `verify`.
- `verify` validates write arguments against the tool's schema before a human sees them. For a final answer, it checks that the cited step numbers are real, successful observations. It asks the model to correct itself once, and otherwise marks the answer `grounded: false`.
- `approval` calls LangGraph's `interrupt()`. The API resumes it with `Command(resume={"approved": ..., "comment": ...})`. A rejected action is never executed; the model sees the rejection as an observation.
- State is checkpointed with `AsyncPostgresSaver` in the same database, so runs awaiting approval survive restarts (covered by an integration test). On startup, runs left `running` by a dead process are marked failed.
- Guards: a step budget (`SENTINEL_AGENT_MAX_STEPS`); once it is reached, only `finish` is allowed. Per-tool timeouts, a run timeout, observation truncation, and tool exceptions turned into observations instead of crashes. Provider retries and 429 backoff live in the LLM layer.

Ingestion and retrieval stay plain Python (ADR 0001). LangGraph is used for what it is good at: explicit state, interrupts and checkpoints.

**Tool selection: JSON-schema-constrained decisions instead of native function calling.** Each `decide` call sends the tool catalogue (name, description, argument schema, write flag) in the system prompt. It requests a JSON object whose `action` is an enum of tool names plus `finish`. Ollama, Gemini and the other providers all support schema-constrained output, so the same graph and prompts run unchanged on every provider. With a 7B model, the enum removes hallucinated tool names; malformed output gets one corrective retry.

The trace is written by a `StepRecorder` (one row per step in `agent_steps`, with token and latency totals on `agent_runs`). It is independent of LangGraph's checkpoints, which hold resumable state, not an audit log.

### Write tools and MCP

The MCP server (M6) exposes read tools only. An MCP client could confirm a write through elicitation, but the confirming party may itself be a model, and the approval would not appear in Sentinel's trace. Write actions therefore stay inside agent runs: MCP clients can start a run (`<pack>__run_agent`) and read it back, but approval always goes through Sentinel's API.

## Alternatives considered

- **Hand-written loop**: simple, but approval pauses across restarts would need custom state persistence and resume logic. LangGraph's checkpointer and `interrupt` provide this.
- **Native function calling**: richer for providers that support it well. But support and quality vary across providers and small local models (parallel calls, argument formatting), and it would mean one code path per provider.
- **LangChain agents / CrewAI**: higher-level abstractions that hide the control flow we need to test and trace step by step.

## Consequences

- Tools are plain async functions with typed parameters (`@tool` in `app.sdk`); the same specs are exposed over MCP (M6).
- One extra planning call per run; observed latency with qwen2.5:7b on a laptop is 20 to 60 s per run.
- The final answer cites trace steps, not document passages. Specialised tools return their own verified quotes (for example, `compare_documents` checks every quote against the source text).
- `setup()` of the Postgres checkpointer builds indexes concurrently, which waits for open transactions. Tests create the tables up front; in deployments it runs at startup before traffic.
