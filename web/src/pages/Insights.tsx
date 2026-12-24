import { useState } from "react";
import { Link } from "react-router-dom";

import { api, type Insights, type PackSummary } from "../api";
import { seconds } from "../format";
import { useLoad } from "../hooks";

const PERIODS = [7, 30, 90];

/** Bottom to top in the chart; the class carries the colour. */
const OUTCOMES = [
  { key: "completed", label: "Completed" },
  { key: "unfinished", label: "Not finished" },
  { key: "failed", label: "Failed" },
] as const;

const SEVERITIES = ["critical", "high", "medium", "low", "info"];

const number = new Intl.NumberFormat();
const shortDay = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
const dayLabel = (iso: string) => shortDay.format(new Date(`${iso}T00:00:00Z`));

export function InsightsPage({ pack }: { pack: PackSummary }) {
  const [days, setDays] = useState(7);
  const insights = useLoad(() => api.insights(pack.name, days), [pack.name, days]);

  return (
    <section>
      <h1 className="page-title">Insights</h1>
      <p className="lede">
        How the agent performs, how often a person overrules it, and what still needs attention.
      </p>
      <div className="periods" role="group" aria-label="Period">
        {PERIODS.map((n) => (
          <button
            key={n}
            type="button"
            className="secondary"
            aria-pressed={days === n}
            onClick={() => setDays(n)}
          >
            {n} days
          </button>
        ))}
      </div>
      {insights.error && (
        <p role="alert" className="error">
          Insights could not be loaded: {insights.error}
        </p>
      )}
      {insights.data && <Report data={insights.data} pack={pack.name} />}
    </section>
  );
}

function Report({ data, pack }: { data: Insights; pack: string }) {
  const { agent, reviews, alerts, documents } = data;
  const ended = agent.completed + agent.failed;
  const decided = reviews.approved + reviews.rejected;
  const open = Object.values(alerts.open_by_severity).reduce((sum, n) => sum + n, 0);
  const severities = SEVERITIES.filter((s) => alerts.open_by_severity[s]);

  return (
    <>
      <dl className="tiles">
        <Tile label="Runs completed" value={share(agent.completed, ended)}>
          {ended ? `${agent.completed} of ${ended} finished runs` : "No finished run yet"}
          {agent.awaiting_approval > 0 && (
            <>
              . <Link to={`/${pack}/agent`}>{agent.awaiting_approval} waiting for approval</Link>
            </>
          )}
        </Tile>
        <Tile label="Answers backed by evidence" value={share(agent.grounded, agent.completed)}>
          {agent.completed
            ? `${agent.grounded} of ${agent.completed} completed runs`
            : "No completed run yet"}
        </Tile>
        <Tile label="Actions approved" value={share(reviews.approved, decided)}>
          {decided ? `${reviews.approved} approved, ${reviews.rejected} rejected` : "No decision yet"}
        </Tile>
        <Tile
          label="Typical model time"
          value={agent.median_model_ms === null ? "–" : seconds(agent.median_model_ms)}
        >
          Median per run, {number.format(agent.tokens)} tokens in all
        </Tile>
        <Tile label="Open alerts" value={number.format(open)}>
          {severities.length > 0 && (
            <>
              <Link to={`/${pack}/alerts`}>
                {severities.map((s) => `${alerts.open_by_severity[s]} ${s}`).join(", ")}
              </Link>
              .{" "}
            </>
          )}
          {alerts.raised} raised in this period
        </Tile>
        <Tile label="Documents" value={number.format(documents.total)}>
          {documents.added} added in this period
          {documents.extraction_failed > 0 && `, ${documents.extraction_failed} without fields`}
        </Tile>
      </dl>
      <DailyRuns daily={data.daily} />
    </>
  );
}

function Tile({ label, value, children }: { label: string; value: string; children: React.ReactNode }) {
  return (
    <div className="tile">
      <dt>{label}</dt>
      <dd>
        <span className="tile-value">{value}</span>
        <span className="meta">{children}</span>
      </dd>
    </div>
  );
}

function DailyRuns({ daily }: { daily: Insights["daily"] }) {
  const days = daily.map((d) => ({ ...d, total: d.completed + d.unfinished + d.failed }));
  const max = Math.max(...days.map((d) => d.total));
  if (max === 0) return <p className="empty">The agent has not run in this period.</p>;

  // Enough date labels to read the axis, few enough not to collide.
  const every = Math.ceil(days.length / 5);
  return (
    <figure className="chart">
      <figcaption>
        <h2 className="section-title">Agent runs per day</h2>
        <ul className="legend">
          {OUTCOMES.map((o) => (
            <li key={o.key} className={o.key}>
              {o.label}
            </li>
          ))}
        </ul>
      </figcaption>
      <div className="plot" aria-hidden="true">
        <span className="plot-max">{max}</span>
        {days.map((d, i) => (
          <div key={d.day} className="column">
            <div className="stack" style={{ height: `${(100 * d.total) / max}%` }}>
              {OUTCOMES.filter((o) => d[o.key] > 0).map((o) => (
                <span key={o.key} className={`segment ${o.key}`} style={{ flexGrow: d[o.key] }} />
              ))}
            </div>
            <span className="column-label">
              {(days.length - 1 - i) % every === 0 ? dayLabel(d.day) : ""}
            </span>
            {d.total > 0 && (
              <div className="tip">
                <strong>{dayLabel(d.day)}</strong>
                {OUTCOMES.filter((o) => d[o.key] > 0).map((o) => (
                  <span key={o.key}>
                    {d[o.key]} {o.label.toLowerCase()}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
      <details>
        <summary>Show the numbers</summary>
        <table className="ledger">
          <thead>
            <tr>
              <th>Day</th>
              {OUTCOMES.map((o) => (
                <th key={o.key} className="num">
                  {o.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {days
              .filter((d) => d.total > 0)
              .map((d) => (
                <tr key={d.day}>
                  <th scope="row">{dayLabel(d.day)}</th>
                  {OUTCOMES.map((o) => (
                    <td key={o.key} className="num">
                      {d[o.key]}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function share(part: number, whole: number): string {
  return whole === 0 ? "–" : `${Math.round((100 * part) / whole)}%`;
}
