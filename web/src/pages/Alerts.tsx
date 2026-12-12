import { useState } from "react";
import { Link } from "react-router-dom";

import { api, type Alert, type PackSummary } from "../api";
import { when } from "../format";
import { useLoad } from "../hooks";
import { useCan } from "../session";

const VIEWS: { status: Alert["status"]; label: string }[] = [
  { status: "open", label: "Open" },
  { status: "acknowledged", label: "Acknowledged" },
  { status: "resolved", label: "Resolved" },
];

export function AlertsPage({ pack }: { pack: PackSummary }) {
  const canOperate = useCan("operator");
  const [view, setView] = useState<Alert["status"]>("open");
  const alerts = useLoad(() => api.alerts(pack.name), [pack.name]);
  const [error, setError] = useState<string>();
  const counts = Object.fromEntries(
    VIEWS.map((v) => [v.status, alerts.data?.filter((a) => a.status === v.status).length ?? 0]),
  );
  const shown = alerts.data?.filter((a) => a.status === view) ?? [];

  const move = async (alert: Alert, status: Alert["status"]) => {
    setError(undefined);
    try {
      await api.setAlertStatus(alert.id, status);
      alerts.reload();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  };

  return (
    <section>
      <h1 className="page-title">Alerts</h1>
      <p className="lede">
        Raised by the pack's rules when a new document matches them, or by the agent after you
        approve it.
      </p>
      <div className="tabs" role="tablist" aria-label="Alert status">
        {VIEWS.map((v) => (
          <button
            key={v.status}
            type="button"
            role="tab"
            aria-selected={view === v.status}
            onClick={() => setView(v.status)}
          >
            {v.label} <span className="count">{counts[v.status]}</span>
          </button>
        ))}
      </div>
      {(alerts.error || error) && (
        <p role="alert" className="error">
          {alerts.error ? `Alerts could not be loaded: ${alerts.error}` : `The alert was not updated: ${error}`}
        </p>
      )}
      {alerts.data && shown.length === 0 && (
        <p className="empty">
          {view === "open" ? "No open alerts. New documents are checked as they arrive." : `No ${view} alerts.`}
        </p>
      )}
      <ul className="alert-list">
        {shown.map((alert) => (
          <li key={alert.id} className={`alert severity-${alert.severity}`}>
            <span className="severity">{alert.severity}</span>
            <div className="alert-body">
              <p className="alert-message">{alert.message}</p>
              <p className="meta">
                {origin(alert)}, {when(alert.created_at)}.
                {alert.run_id && (
                  <>
                    {" "}
                    <Link to={`/${pack.name}/agent/${alert.run_id}`}>Open the run</Link>
                  </>
                )}
              </p>
            </div>
            {canOperate && (
              <div className="alert-actions">
                {alert.status === "open" && (
                  <button type="button" className="secondary" onClick={() => void move(alert, "acknowledged")}>
                    Acknowledge
                  </button>
                )}
                {alert.status !== "resolved" && (
                  <button type="button" className="secondary" onClick={() => void move(alert, "resolved")}>
                    Resolve
                  </button>
                )}
                {alert.status === "resolved" && (
                  <button type="button" className="secondary" onClick={() => void move(alert, "open")}>
                    Reopen
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function origin(alert: Alert): string {
  if (alert.source === "rule") return `Rule ${alert.rule_id}`;
  if (alert.source === "agent") return "Raised by the agent after approval";
  return "Added manually";
}
