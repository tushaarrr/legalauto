import type { ApproveResponse, ChatTurn, CRMRecord, ProcessResponse, Stats } from "./types";

// The FastAPI backend. Override via NEXT_PUBLIC_API_BASE_URL in .env.local if you
// run uvicorn on a non-default port (e.g. http://localhost:8010).
export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

// ponytail: a dev token baked in at build time (mint: python -m app.auth approver).
// Fine for a local demo; a real deployment gets it from a login / identity provider.
const AUTH: Record<string, string> = process.env.NEXT_PUBLIC_API_TOKEN
  ? { Authorization: `Bearer ${process.env.NEXT_PUBLIC_API_TOKEN}` }
  : {};

async function postJSON<T>(path: string, payload: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...AUTH },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    // FastAPI returns { detail: string } on HTTPException.
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      /* non-JSON error body; keep the generic message */
    }
    throw new Error(detail);
  }

  return res.json();
}

export function processIntake(text: string): Promise<ProcessResponse> {
  return postJSON<ProcessResponse>("/process", { text });
}

// The approval gate: sends the (edited) record to the backend, which flips
// status to "approved" and writes it to the CRM. Nothing is persisted until this
// is called.
export function approveIntake(record: CRMRecord): Promise<ApproveResponse> {
  return postJSON<ApproveResponse>("/approve", record);
}

// Follow-up question about the matter. The earlier turns are sent back each time;
// the server keeps no conversation state.
export function askQuestion(
  record: CRMRecord,
  history: ChatTurn[],
  question: string,
): Promise<{ answer: string }> {
  return postJSON("/ask", { record, history, question });
}

// Dashboard aggregates, computed from approved records only.
export async function fetchStats(): Promise<Stats> {
  const res = await fetch(`${API_BASE}/stats`, { cache: "no-store", headers: AUTH });
  if (!res.ok) throw new Error(`Could not load stats (${res.status})`);
  return res.json();
}
