export type DocumentType = { name: string; description: string };

export type PackSummary = {
  name: string;
  title: string;
  version: string;
  description: string;
  languages: string[];
  document_types: DocumentType[];
  filters: string[];
  tools: string[];
};

export type Citation = {
  source_id: string;
  document_id: string;
  document_title: string;
  source_name: string;
  page: number | null;
  page_end: number | null;
  section_path: string[];
  quote: string;
};

export type SourceInfo = {
  source_id: string;
  document_id: string;
  document_title: string;
  source_name: string;
  document_type: string;
  page: number | null;
  section_path: string[];
  text: string;
  score: number;
};

export type GroundedAnswer = {
  answer: string;
  found: boolean;
  grounded: boolean;
  confidence: "high" | "medium" | "low";
  language: string;
  citations: Citation[];
  dropped_citations: { source_id: string; quote: string; reason: string }[];
  sources: SourceInfo[];
  usage: { model: string; input_tokens: number; output_tokens: number; latency_ms: number };
};

export type DocumentOut = {
  id: string;
  source_name: string;
  title: string | null;
  document_type: string;
  format: string;
  language: string;
  page_count: number | null;
  chunk_count: number;
  extraction_status: string;
  extraction_error: string | null;
  extracted: Record<string, unknown> | null;
  created_at: string;
};

export type UploadResult = {
  outcome: "created" | "updated" | "unchanged";
  document: DocumentOut;
  alert_ids: string[];
};

export type Step = {
  index: number;
  kind: string;
  name: string | null;
  input: unknown;
  output: unknown;
  error: string | null;
  latency_ms: number;
};

export type PendingAction = { tool: string; arguments: Record<string, unknown>; reason?: string };

export type RunSummary = {
  id: string;
  pack: string;
  task: string;
  status: string;
  model: string;
  created_at: string;
};

export type Change = {
  step: number;
  tool: string;
  arguments: Record<string, unknown>;
  outcome: "applied" | "rejected" | "failed";
};

export type Run = RunSummary & {
  final: {
    answer?: string;
    grounded?: boolean;
    stop_reason?: string | null;
    changes?: Change[];
  } | null;
  pending_action: PendingAction | null;
  error: string | null;
  usage: { steps: number; tool_calls: number; duration_ms: number; cost_usd: number };
  steps: Step[];
};

export type Alert = {
  id: string;
  pack: string;
  severity: string;
  message: string;
  source: string;
  rule_id: string | null;
  document_id: string | null;
  run_id: string | null;
  status: "open" | "acknowledged" | "resolved";
  created_at: string;
};

export type Insights = {
  days: number;
  agent: {
    runs: number;
    completed: number;
    failed: number;
    awaiting_approval: number;
    grounded: number;
    median_model_ms: number | null;
    tokens: number;
  };
  reviews: { approved: number; rejected: number };
  alerts: { raised: number; resolved: number; open_by_severity: Record<string, number> };
  documents: { total: number; added: number; extraction_failed: number };
  daily: { day: string; completed: number; failed: number; unfinished: number }[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export type Me = { name: string; role: "viewer" | "operator" | "approver"; authenticated: boolean };

const TOKEN_KEY = "sentinel.token";
export const UNAUTHORIZED_EVENT = "sentinel:unauthorized";

/** The access token lives in session storage: it is gone when the tab closes. */
export const token = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (value: string) => sessionStorage.setItem(TOKEN_KEY, value),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const current = token.get();
  if (current) headers.set("authorization", `Bearer ${current}`);
  const response = await fetch(path, { ...init, headers });
  if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { error?: { message?: string }; detail?: unknown };
      if (body.error?.message) message = body.error.message;
      else if (body.detail) message = JSON.stringify(body.detail);
    } catch {
      // the body was not JSON; keep the status line
    }
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  me: () => request<Me>("/auth/me"),
  packs: () => request<PackSummary[]>("/packs"),
  ask: (pack: string, question: string) =>
    request<GroundedAnswer>(`/packs/${pack}/chat`, json({ question })),
  documents: (pack: string) => request<DocumentOut[]>(`/packs/${pack}/documents`),
  upload: (pack: string, file: File, documentType: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("document_type", documentType);
    return request<UploadResult>(`/packs/${pack}/documents`, { method: "POST", body: form });
  },
  runs: (pack: string) => request<RunSummary[]>(`/packs/${pack}/agent/runs`),
  run: (id: string) => request<Run>(`/agent/runs/${id}`),
  startRun: (pack: string, task: string) => request<Run>(`/packs/${pack}/agent/runs`, json({ task })),
  decide: (id: string, approved: boolean, comment?: string) =>
    request<Run>(`/agent/runs/${id}/approval`, json({ approved, comment })),
  alerts: (pack: string) => request<Alert[]>(`/packs/${pack}/alerts`),
  insights: (pack: string, days: number) =>
    request<Insights>(`/packs/${pack}/insights?days=${days}`),
  setAlertStatus: (id: string, status: Alert["status"]) =>
    request<Alert>(`/alerts/${id}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ status }),
    }),
};
