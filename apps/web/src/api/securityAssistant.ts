import { apiRequest, assertShape } from "../lib/http.ts";
import type { Origin } from "./intelligence.ts";

/** WP-33 Security Assistant: read-only, advisory answers over Security Intelligence, from a local model. */
const BASE = "/api/v1/fraud/intel/assistant";
export const ASK_TIMEOUT_MS = 35_000; // the gateway allows 30 s for the model; a little more for the network

export interface AssistantCitation { id: string; kind: string; label: string; api: string }
export interface AssistantAnswer {
  message_id: string;
  question: string;
  answer: string;
  limitations: string;
  citations: AssistantCitation[];
  unknown_citations_removed: number;
  grounding: "CITED" | "UNCITED";
  redactions: number;
  advisory: true;
  label: string;
  provider: string;
  model: string;
  origin: Origin;
  window_hours: number;
  data_as_of: string;
  latency_ms: number;
  created_at: string;
}
export interface AssistantStatus {
  provider: string;
  model: string | null;
  configured: boolean;
  state: "READY" | "UNAVAILABLE" | "NOT_CONFIGURED";
  actions: string[];
  retention_days: number;
}

export const fetchAssistantStatus = () => apiRequest<AssistantStatus>(`${BASE}/status`);

export async function askAssistant(question: string, origin: Origin | null, hours: number): Promise<AssistantAnswer> {
  const body = await apiRequest<AssistantAnswer>(`${BASE}/ask`, {
    method: "POST",
    body: { question, hours: Math.min(Math.max(hours, 1), 168), ...(origin ? { origin } : {}) },
    timeoutMs: ASK_TIMEOUT_MS,
  });
  assertShape(typeof body?.answer === "string" && Array.isArray(body.citations) && body.advisory === true, "assistant answer");
  return body;
}

export async function fetchConversation(): Promise<AssistantAnswer[]> {
  const body = await apiRequest<{ items: AssistantAnswer[] }>(`${BASE}/conversation`);
  assertShape(Array.isArray(body?.items), "assistant conversation");
  return body.items;
}

export const clearConversation = () => apiRequest<{ deleted: number }>(`${BASE}/conversation`, { method: "DELETE" });
