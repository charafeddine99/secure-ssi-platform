import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { askAssistant, clearConversation, fetchConversation } from "../src/api/securityAssistant.ts";

// WP-33 Security Assistant contract (fraud-service /intel/assistant).
const originalFetch = globalThis.fetch;
const originalLocalStorage = globalThis.localStorage;
globalThis.localStorage = {
  getItem: () => "1", setItem: () => undefined, removeItem: () => undefined, clear: () => undefined,
  key: () => null, length: 0,
} as Storage;
let checks = 0;
const check = (condition: boolean, message: string): void => {
  assert.equal(condition, true, message);
  checks += 1;
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

try {
  const backend = readFileSync(new URL("../../../services/fraud-service/app/api/routes/assistant.py", import.meta.url), "utf8");
  for (const route of ['@router.post("/ask")', '@router.get("/status")', '@router.get("/conversation")', '@router.delete("/conversation")']) {
    check(backend.includes(route), `backend has ${route}`);
  }

  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return json({ message_id: "m1", answer: "One case.", citations: [], advisory: true, grounding: "UNCITED" });
  }) as typeof fetch;
  await askAssistant("What happened?", "SYNTHETIC_TEST", 720);
  const sent = JSON.parse(String(calls[0].init?.body));
  check(calls[0].url.endsWith("/api/v1/fraud/intel/assistant/ask") && calls[0].init?.method === "POST", "ask posts to the assistant");
  check(sent.hours === 168 && sent.origin === "SYNTHETIC_TEST" && sent.question === "What happened?", "the window is capped at 7 days");
  check(Object.keys(sent).sort().join() === "hours,origin,question", "only the question, window and data set are sent");

  globalThis.fetch = (async () => json({ answer: "x", citations: [], advisory: false })) as typeof fetch;
  await assert.rejects(askAssistant("What happened?", null, 24), "an answer not marked advisory is refused");
  checks += 1;

  globalThis.fetch = (async () => json({ detail: "The Security Assistant cannot answer now.", code: "PROVIDER_TIMEOUT" }, 503)) as typeof fetch;
  try {
    await askAssistant("What happened?", null, 24);
    check(false, "a 503 must not resolve");
  } catch (error) {
    check((error as { code?: string }).code === "PROVIDER_TIMEOUT", "the reason code reaches the panel");
  }

  globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return json(init?.method === "DELETE" ? { deleted: 2 } : { items: [] });
  }) as typeof fetch;
  check((await fetchConversation()).length === 0, "the conversation parses");
  check((await clearConversation()).deleted === 2 && calls.at(-1)?.init?.method === "DELETE", "the conversation can be cleared");

  const panel = readFileSync(new URL("../src/components/ssi/SecurityAssistantPanel.tsx", import.meta.url), "utf8");
  check(!panel.includes("dangerouslySetInnerHTML"), "model text is never injected as HTML");
  check(panel.includes("AI-generated summary") && panel.includes("Advisory only"), "answers are labelled as advisory AI output");
  check(panel.includes("NOT_CONFIGURED") && panel.includes("no answers are shown"), "without a model the panel shows no answers");
  const page = readFileSync(new URL("../src/pages/admin/SecurityIntelligencePage.tsx", import.meta.url), "utf8");
  check(page.includes('["assistant", "Assistant"]') && page.includes("<SecurityAssistantPanel"), "the admin page has the Assistant tab");
  console.log(`security assistant contract: ${checks} checks passed`);
} finally {
  globalThis.fetch = originalFetch;
  globalThis.localStorage = originalLocalStorage;
}
