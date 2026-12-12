import { Fragment, useState, type FormEvent, type ReactNode } from "react";

import { api, type Citation, type GroundedAnswer, type PackSummary } from "../api";
import { seconds } from "../format";

const EXAMPLES: Record<string, string[]> = {
  "it-ops": [
    "What is the error budget per 30 days for payments-gateway?",
    "Quelle est la procédure si le pool de connexions est saturé ?",
  ],
  qhse: [
    "Who must sign a work-at-height permit?",
    "Quel est le délai pour enregistrer une non-conformité ?",
  ],
};

export function AskPage({ pack }: { pack: PackSummary }) {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState<string>();
  const [answer, setAnswer] = useState<GroundedAnswer>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const ask = async (text: string) => {
    if (!text.trim()) return;
    setBusy(true);
    setError(undefined);
    setAnswer(undefined);
    setAsked(text);
    try {
      setAnswer(await api.ask(pack.name, text));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void ask(question);
  };

  return (
    <section className="ask">
      <h1 className="page-title">Ask {pack.title}</h1>
      <p className="lede">
        Answers come only from this pack's documents, in French or English. Each claim links to
        the passage it was taken from.
      </p>
      <form className="question" onSubmit={submit}>
        <label htmlFor="question" className="visually-hidden">
          Question
        </label>
        <textarea
          id="question"
          rows={2}
          value={question}
          placeholder="Ask about a procedure, an incident, a policy…"
          onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) submit(event);
          }}
        />
        <button type="submit" disabled={busy || !question.trim()}>
          {busy ? "Searching…" : "Ask"}
        </button>
      </form>
      {!asked && (EXAMPLES[pack.name] ?? []).length > 0 && (
        <div className="examples">
          <span>Try:</span>
          {(EXAMPLES[pack.name] ?? []).map((example) => (
            <button
              key={example}
              type="button"
              className="link"
              onClick={() => {
                setQuestion(example);
                void ask(example);
              }}
            >
              {example}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="error">
          The question could not be answered: {error}
        </p>
      )}
      {busy && <p className="pending">Searching the documents and checking quotes…</p>}
      {answer && <AnswerView answer={answer} />}
    </section>
  );
}

function AnswerView({ answer }: { answer: GroundedAnswer }) {
  const [active, setActive] = useState<string>();
  const order = citationOrder(answer);

  if (!answer.found) {
    return (
      <article className="answer not-found" aria-live="polite">
        <p className="answer-text">{answer.answer || "The documents do not answer this question."}</p>
        <p className="meta">
          Searched {answer.sources.length} passages. Nothing in them answers the question, so no
          answer was made up.
        </p>
      </article>
    );
  }

  return (
    <article className="answer" aria-live="polite">
      <div className="answer-body">
        <p className="answer-text">{renderMarkers(answer.answer, order, active, setActive)}</p>
        {!answer.grounded && (
          <p className="warning">
            None of the quotes could be matched to a source passage. Check the documents before
            relying on this answer.
          </p>
        )}
        <p className="meta">
          Answered by {answer.usage.model} in {seconds(answer.usage.latency_ms)}, confidence{" "}
          {answer.confidence}.
          {answer.dropped_citations.length > 0 &&
            ` ${answer.dropped_citations.length} quote(s) were removed because the source does not contain them.`}
        </p>
      </div>
      <ol className="margin" aria-label="Sources">
        {order.map((sourceId, index) => {
          const citations = answer.citations.filter((c) => c.source_id === sourceId);
          const first = citations[0];
          if (!first) return null;
          return (
            <li
              key={sourceId}
              id={`note-${sourceId}`}
              className={active === sourceId ? "note active" : "note"}
              onMouseEnter={() => setActive(sourceId)}
              onMouseLeave={() => setActive(undefined)}
            >
              <span className="note-number">{index + 1}</span>
              <div>
                <p className="note-source">
                  {first.document_title}
                  <Location citation={first} />
                </p>
                {citations.map((c) => (
                  <blockquote key={c.quote}>{c.quote}</blockquote>
                ))}
              </div>
            </li>
          );
        })}
      </ol>
    </article>
  );
}

function Location({ citation }: { citation: Citation }) {
  const parts = [];
  if (citation.page) parts.push(`p. ${citation.page}`);
  const section = citation.section_path.at(-1);
  if (section) parts.push(section);
  return parts.length ? <span className="note-location">{parts.join(", ")}</span> : null;
}

function citationOrder(answer: GroundedAnswer): string[] {
  const cited = new Set(answer.citations.map((c) => c.source_id));
  const order: string[] = [];
  for (const match of answer.answer.matchAll(/\[(S\d+)\]/g)) {
    const id = match[1];
    if (id && cited.has(id) && !order.includes(id)) order.push(id);
  }
  for (const c of answer.citations) if (!order.includes(c.source_id)) order.push(c.source_id);
  return order;
}

function renderMarkers(
  text: string,
  order: string[],
  active: string | undefined,
  setActive: (id: string | undefined) => void,
): ReactNode[] {
  return text.split(/(\[S\d+\])/g).map((part, i) => {
    const id = /^\[(S\d+)\]$/.exec(part)?.[1];
    if (!id) return <Fragment key={i}>{part}</Fragment>;
    const number = order.indexOf(id) + 1;
    if (number === 0) return null;
    return (
      <a
        key={i}
        href={`#note-${id}`}
        className={active === id ? "marker active" : "marker"}
        aria-label={`Source ${number}`}
        onMouseEnter={() => setActive(id)}
        onMouseLeave={() => setActive(undefined)}
        onFocus={() => setActive(id)}
        onBlur={() => setActive(undefined)}
      >
        {number}
      </a>
    );
  });
}
