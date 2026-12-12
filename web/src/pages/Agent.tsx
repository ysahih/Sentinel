import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, type Change, type PackSummary, type Run, type Step } from "../api";
import { seconds, summarize, when } from "../format";
import { useLoad } from "../hooks";
import { useCan, useMe } from "../session";

const ACTIVE = new Set(["queued", "running"]);

const STATUS_LABEL: Record<string, string> = {
  queued: "Queued",
  running: "Working",
  awaiting_approval: "Needs your approval",
  completed: "Completed",
  failed: "Failed",
};

export function AgentPage({ pack }: { pack: PackSummary }) {
  const canOperate = useCan("operator");
  const { runId } = useParams();
  const runs = useLoad(() => api.runs(pack.name), [pack.name, runId]);

  return (
    <section className="agent">
      <h1 className="page-title">Agent</h1>
      <p className="lede">
        Describe a task. The agent uses the pack's tools and pauses for your approval before it
        changes anything.
      </p>
      <div className="agent-layout">
        <div className="agent-side">
          {canOperate ? (
            <TaskForm pack={pack} onStarted={runs.reload} />
          ) : (
            <p className="quiet">Starting a task needs the operator role; you are signed in as a viewer.</p>
          )}
          <h2 className="section-title">Recent runs</h2>
          {runs.data?.length === 0 && <p className="empty">No runs yet.</p>}
          <ul className="run-list">
            {runs.data?.map((run) => (
              <li key={run.id}>
                <Link
                  to={`/${pack.name}/agent/${run.id}`}
                  aria-current={run.id === runId ? "page" : undefined}
                >
                  <span className="run-task">{run.task}</span>
                  <span className={`status ${run.status}`}>
                    {STATUS_LABEL[run.status] ?? run.status}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
        <div className="agent-main">
          {runId ? (
            <RunView key={runId} runId={runId} onChange={runs.reload} />
          ) : (
            <p className="empty">Start a task or open a recent run to see its steps.</p>
          )}
        </div>
      </div>
    </section>
  );
}

function TaskForm({ pack, onStarted }: { pack: PackSummary; onStarted: () => void }) {
  const navigate = useNavigate();
  const [task, setTask] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const run = await api.startRun(pack.name, task.trim());
      setTask("");
      onStarted();
      navigate(`/${pack.name}/agent/${run.id}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="task" onSubmit={submit}>
      <label htmlFor="task">Task</label>
      <textarea
        id="task"
        rows={4}
        value={task}
        onChange={(event) => setTask(event.target.value)}
        placeholder="Compare incident PM-2026-034 with runbook RB-001 and raise an alert if steps were missed"
      />
      <button type="submit" disabled={busy || task.trim().length < 3}>
        {busy ? "Starting…" : "Start task"}
      </button>
      {error && (
        <p role="alert" className="error">
          The task could not start: {error}
        </p>
      )}
    </form>
  );
}

function RunView({ runId, onChange }: { runId: string; onChange: () => void }) {
  const run = useLoad(() => api.run(runId), [runId], {
    pollMs: 1500,
    keepPolling: (r) => ACTIVE.has(r.status),
  });
  const status = run.data?.status;
  const seen = useRef(status);
  useEffect(() => {
    if (status && seen.current && status !== seen.current) onChange();
    seen.current = status;
  }, [status, onChange]);
  if (run.error) {
    return (
      <p role="alert" className="error">
        This run could not be loaded: {run.error}
      </p>
    );
  }
  if (!run.data) return <p className="pending">Loading the run…</p>;
  const data = run.data;

  return (
    <article className="run">
      <header className="run-header">
        <p className="run-task-full">{data.task}</p>
        <p className="meta">
          <span className={`status ${data.status}`}>{STATUS_LABEL[data.status] ?? data.status}</span>{" "}
          Started {when(data.created_at)} with {data.model}.{" "}
          {plural(data.usage.tool_calls, "tool call")} in {seconds(data.usage.duration_ms)}.
        </p>
      </header>
      {data.status === "awaiting_approval" && data.pending_action && (
        <Approval
          run={data}
          onDecided={() => {
            run.reload();
            onChange();
          }}
        />
      )}
      {data.final?.answer && (
        <section className="final">
          <h2 className="section-title">Answer</h2>
          <p className="answer-text">{data.final.answer}</p>
          {data.final.grounded === false && (
            <p className="warning">This answer does not cite a successful tool result.</p>
          )}
          {data.final.changes && <Changes changes={data.final.changes} />}
        </section>
      )}
      {data.error && (
        <p role="alert" className="error">
          The run stopped: {data.error}
        </p>
      )}
      <h2 className="section-title">Steps</h2>
      <ol className="timeline">
        {data.steps.map((step) => (
          <StepItem key={step.index} step={step} />
        ))}
        {ACTIVE.has(data.status) && <li className="step working">Working on the next step…</li>}
      </ol>
    </article>
  );
}

function StepItem({ step }: { step: Step }) {
  const [open, setOpen] = useState(false);
  const title = stepTitle(step);
  const detail = step.error ?? stepDetail(step);
  const expandable = (step.input !== null || step.output !== null) && step.kind !== "plan";
  return (
    <li className={`step ${step.kind}${step.error ? " has-error" : ""}`}>
      <div className="step-head">
        <span className="step-title">{title}</span>
        <span className="step-time">{seconds(step.latency_ms)}</span>
      </div>
      {detail && <p className="step-detail">{detail}</p>}
      {expandable && (
        <>
          <button type="button" className="link" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? "Hide" : "Show"} details
          </button>
          {open && <pre className="step-json">{JSON.stringify({ input: step.input, output: step.output }, null, 2)}</pre>}
        </>
      )}
    </li>
  );
}

function stepTitle(step: Step): string {
  switch (step.kind) {
    case "plan":
      return "Planned the task";
    case "decision":
      return step.name === "finish" ? "Decided to answer" : `Chose ${step.name}`;
    case "tool":
      return `Ran ${step.name}`;
    case "verify":
      return `Checked ${step.name ?? "the answer"}`;
    case "approval":
      return `Your decision on ${step.name}`;
    case "respond":
      return "Wrote the final answer";
    default:
      return step.name ? `${step.kind}: ${step.name}` : step.kind;
  }
}

function stepDetail(step: Step): string {
  switch (step.kind) {
    case "plan": {
      const plan = step.output as { steps?: string[] } | null;
      return (plan?.steps ?? []).map((s, i) => `${i + 1}. ${s}`).join("  ");
    }
    case "verify": {
      const output = step.output as { status?: string; grounded?: boolean; evidence?: number[] } | null;
      if (output?.status === "awaiting_approval") return "Arguments are valid. Waiting for your decision.";
      if (output?.grounded) return `The answer relies on step ${(output.evidence ?? []).map((i) => i + 1).join(", ")}.`;
      if (output?.grounded === false) return "The answer does not rely on a successful step.";
      return "";
    }
    case "decision":
      return (step.output as { thought?: string } | null)?.thought ?? "";
    case "approval": {
      const input = step.input as { approved?: boolean; comment?: string; reviewer?: string } | null;
      const by = input?.reviewer ? ` by ${input.reviewer}` : "";
      const verdict = input?.approved ? `Approved${by}.` : `Rejected${by}.`;
      return input?.comment ? `${verdict} ${input.comment}` : verdict;
    }
    case "respond":
      return "";
    default:
      return summarize(step.output);
  }
}

function Approval({ run, onDecided }: { run: Run; onDecided: () => void }) {
  const canApprove = useCan("approver");
  const me = useMe();
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const action = run.pending_action!;

  const decide = async (approved: boolean) => {
    setBusy(true);
    setError(undefined);
    try {
      await api.decide(run.id, approved, comment || undefined);
      onDecided();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="approval" aria-labelledby="approval-title">
      <h2 id="approval-title">The agent wants to run {action.tool}</h2>
      {action.reason && <p className="approval-reason">{action.reason}</p>}
      <dl className="fields">
        {Object.entries(action.arguments).map(([key, value]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
          </div>
        ))}
      </dl>
      {canApprove ? (
        <ApprovalForm comment={comment} setComment={setComment} busy={busy} decide={decide} />
      ) : (
        <p className="quiet">
          Waiting for an approver. You are signed in as {me?.name} with the {me?.role} role, which
          cannot approve actions.
        </p>
      )}
      {error && (
        <p role="alert" className="error">
          The decision was not saved: {error}
        </p>
      )}
    </section>
  );
}

function ApprovalForm({
  comment,
  setComment,
  busy,
  decide,
}: {
  comment: string;
  setComment: (value: string) => void;
  busy: boolean;
  decide: (approved: boolean) => Promise<void>;
}) {
  return (
    <>
      <label className="approval-comment">
        <span>Comment for the run log (optional)</span>
        <input value={comment} onChange={(event) => setComment(event.target.value)} />
      </label>
      <div className="approval-actions">
        <button type="button" disabled={busy} onClick={() => void decide(true)}>
          Approve and run
        </button>
        <button type="button" className="secondary" disabled={busy} onClick={() => void decide(false)}>
          Reject
        </button>
      </div>
    </>
  );
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

const OUTCOME: Record<Change["outcome"], string> = {
  applied: "made after approval",
  rejected: "rejected by the reviewer, not made",
  failed: "failed, not made",
};

function Changes({ changes }: { changes: Change[] }) {
  if (changes.length === 0) {
    return <p className="changes-none">No changes were made to your data.</p>;
  }
  return (
    <div className="changes">
      <h3 className="changes-title">Changes</h3>
      <ul>
        {changes.map((c) => (
          <li key={c.step} className={`change ${c.outcome}`}>
            <code>{c.tool}</code> {OUTCOME[c.outcome]}
            {typeof c.arguments.message === "string" && `: “${c.arguments.message}”`}
          </li>
        ))}
      </ul>
    </div>
  );
}
