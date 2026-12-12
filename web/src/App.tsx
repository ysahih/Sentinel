import { NavLink, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";

import { api, type PackSummary } from "./api";
import { useLoad } from "./hooks";
import { AgentPage } from "./pages/Agent";
import { AlertsPage } from "./pages/Alerts";
import { AskPage } from "./pages/Ask";
import { DocumentsPage } from "./pages/Documents";

export function App() {
  const packs = useLoad(api.packs, []);
  if (packs.error) {
    return (
      <main className="boot">
        <p role="alert">Sentinel's API is not reachable: {packs.error}</p>
      </main>
    );
  }
  if (!packs.data) return <main className="boot" aria-busy="true" />;
  const first = packs.data[0];
  return (
    <Routes>
      <Route
        path="/"
        element={first ? <Navigate to={`/${first.name}/ask`} replace /> : <NoPacks />}
      />
      <Route path="/:pack/*" element={<Shell packs={packs.data} />} />
    </Routes>
  );
}

function NoPacks() {
  return (
    <main className="boot">
      <p>No packs are installed. Add one under <code>packs/</code> and restart the API.</p>
    </main>
  );
}

const SECTIONS = [
  { path: "ask", label: "Ask" },
  { path: "documents", label: "Documents" },
  { path: "agent", label: "Agent" },
  { path: "alerts", label: "Alerts" },
];

function Shell({ packs }: { packs: PackSummary[] }) {
  const { pack: packName = "" } = useParams();
  const navigate = useNavigate();
  const pack = packs.find((p) => p.name === packName);
  if (!pack) return <Navigate to="/" replace />;

  return (
    <div className="shell">
      <header className="masthead">
        <a className="wordmark" href="/ui/">
          Sentinel
        </a>
        <label className="pack-picker">
          <span>Pack</span>
          <select
            value={pack.name}
            onChange={(event) => navigate(`/${event.target.value}/ask`)}
            aria-label="Pack"
          >
            {packs.map((p) => (
              <option key={p.name} value={p.name}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        <nav aria-label="Sections">
          {SECTIONS.map((s) => (
            <NavLink key={s.path} to={`/${pack.name}/${s.path}`}>
              {s.label}
            </NavLink>
          ))}
        </nav>
      </header>
      <main className="page">
        <Routes>
          <Route path="ask" element={<AskPage pack={pack} />} />
          <Route path="documents" element={<DocumentsPage pack={pack} />} />
          <Route path="agent" element={<AgentPage pack={pack} />} />
          <Route path="agent/:runId" element={<AgentPage pack={pack} />} />
          <Route path="alerts" element={<AlertsPage pack={pack} />} />
          <Route path="*" element={<Navigate to="ask" replace />} />
        </Routes>
      </main>
    </div>
  );
}
