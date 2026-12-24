import { useEffect, useState, type FormEvent } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate, useParams } from "react-router-dom";

import { ApiError, UNAUTHORIZED_EVENT, api, token, type Me, type PackSummary } from "./api";
import { useLoad } from "./hooks";
import { AgentPage } from "./pages/Agent";
import { AlertsPage } from "./pages/Alerts";
import { AskPage } from "./pages/Ask";
import { DocumentsPage } from "./pages/Documents";
import { InsightsPage } from "./pages/Insights";
import { SessionContext, useMe } from "./session";

export function App() {
  const [session, setSession] = useState(0);
  const me = useLoad(api.me, [session]);
  const [signedOut, setSignedOut] = useState(false);

  useEffect(() => {
    const onUnauthorized = () => setSignedOut(true);
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const restart = () => {
    setSignedOut(false);
    setSession((n) => n + 1);
  };

  if (signedOut) return <SignIn rejected={token.get() !== null} onSignedIn={restart} />;
  if (me.error) return <Unreachable error={me.error} />;
  if (!me.data) return <main className="boot" aria-busy="true" />;
  return (
    <SessionContext.Provider value={me.data}>
      <Packs
        key={session}
        onSignOut={() => {
          token.clear();
          restart();
        }}
      />
    </SessionContext.Provider>
  );
}

function SignIn({ rejected, onSignedIn }: { rejected: boolean; onSignedIn: () => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    token.set(value.trim());
    try {
      await api.me();
      onSignedIn();
    } catch (exc) {
      token.clear();
      setError(exc instanceof ApiError && exc.status === 401 ? "This token is not valid." : String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="boot sign-in">
      <h1 className="wordmark">Sentinel</h1>
      <form onSubmit={(event) => void submit(event)}>
        <label>
          <span>Access token</span>
          <input
            type="password"
            autoComplete="current-password"
            value={value}
            onChange={(event) => setValue(event.target.value)}
            required
          />
        </label>
        <button type="submit" disabled={busy || !value.trim()}>
          Sign in
        </button>
      </form>
      <p className="quiet">
        {rejected
          ? "Your session ended or the token was revoked. Sign in again."
          : "This Sentinel instance requires an access token. Ask its administrator for one."}{" "}
        The token is kept only until this tab is closed.
      </p>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </main>
  );
}

function Packs({ onSignOut }: { onSignOut: () => void }) {
  const packs = useLoad(api.packs, []);
  if (packs.error) return <Unreachable error={packs.error} />;
  if (!packs.data) return <main className="boot" aria-busy="true" />;
  const first = packs.data[0];
  return (
    <Routes>
      <Route
        path="/"
        element={first ? <Navigate to={`/${first.name}/ask`} replace /> : <NoPacks />}
      />
      <Route path="/:pack/*" element={<Shell packs={packs.data} onSignOut={onSignOut} />} />
    </Routes>
  );
}

function Unreachable({ error }: { error: string }) {
  return (
    <main className="boot">
      <p role="alert">Sentinel's API is not reachable: {error}</p>
    </main>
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
  { path: "insights", label: "Insights" },
];

function Shell({ packs, onSignOut }: { packs: PackSummary[]; onSignOut: () => void }) {
  const me = useMe();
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
        {me?.authenticated && <Identity me={me} onSignOut={onSignOut} />}
      </header>
      <main className="page">
        <Routes>
          <Route path="ask" element={<AskPage pack={pack} />} />
          <Route path="documents" element={<DocumentsPage pack={pack} />} />
          <Route path="agent" element={<AgentPage pack={pack} />} />
          <Route path="agent/:runId" element={<AgentPage pack={pack} />} />
          <Route path="alerts" element={<AlertsPage pack={pack} />} />
          <Route path="insights" element={<InsightsPage pack={pack} />} />
          <Route path="*" element={<Navigate to="ask" replace />} />
        </Routes>
      </main>
    </div>
  );
}

function Identity({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  return (
    <p className="identity">
      {me.name}, {me.role}{" "}
      <button type="button" className="link" onClick={onSignOut}>
        Sign out
      </button>
    </p>
  );
}
