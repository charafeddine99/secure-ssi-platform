import React from "react";
import type { Origin } from "../../api/intelligence.ts";
import {
  askAssistant,
  clearConversation,
  fetchAssistantStatus,
  fetchConversation,
  type AssistantAnswer,
} from "../../api/securityAssistant.ts";
import { Card } from "../ui/Card.tsx";
import { Alert } from "../ui/Alert.tsx";
import { Button } from "../ui/Button.tsx";
import { TextAreaField } from "../ui/Field.tsx";
import { AsyncView } from "../ui/AsyncView.tsx";
import { EmptyState } from "../ui/States.tsx";
import { Badge } from "../ui/StatusBadge.tsx";
import { useAsync } from "../../lib/useAsync.ts";
import { describeError, isApiError } from "../../lib/http.ts";
import { formatDateTime, humanize } from "../../lib/format.ts";

const SUGGESTIONS = [
  "Which security events were most frequent in this period?",
  "Which incidents are open and why were they raised?",
  "Are any anomalies flagged, or is the baseline still too short?",
  "Which security controls are not yet verified?",
];

/** One answer. The model's text is shown as plain text (React escapes it); it never becomes HTML or a link. */
const AnswerCard: React.FC<{ item: AssistantAnswer }> = ({ item }) => (
  <Card as="article" headingLevel={3} title={item.question} subtitle={`${formatDateTime(item.created_at)} · ${item.model} · data as of ${formatDateTime(item.data_as_of)} · last ${item.window_hours} h · ${humanize(item.origin)}`}>
    <div className="btn-list mb-2">
      <Badge tone="info">AI-generated summary</Badge>
      <Badge tone={item.grounding === "CITED" ? "success" : "warning"}>{item.grounding === "CITED" ? "Cites its sources" : "No verified source cited"}</Badge>
      {item.origin === "SYNTHETIC_TEST" && <Badge tone="warning">Synthetic test data</Badge>}
    </div>
    <p className="mb-2" style={{ whiteSpace: "pre-wrap" }}>{item.answer}</p>
    {item.limitations && <p className="small text-secondary mb-2">Limitations: {item.limitations}</p>}
    {item.unknown_citations_removed > 0 && (
      <p className="small text-warning mb-2">{item.unknown_citations_removed} citation(s) the model invented were removed. Treat the answer with extra care.</p>
    )}
    {item.citations.length > 0 && (
      <>
        <h4 className="h5 mt-2">Sources</h4>
        <ul className="small mb-0">
          {item.citations.map((c) => <li key={c.id}><code className="text-break">{c.id}</code> {humanize(c.kind)}: {c.label} <span className="text-secondary">({c.api})</span></li>)}
        </ul>
      </>
    )}
  </Card>
);

export const SecurityAssistantPanel: React.FC<{ origin: Origin | null; hours: number }> = ({ origin, hours }) => {
  const status = useAsync(fetchAssistantStatus, []);
  const history = useAsync(fetchConversation, []);
  const [question, setQuestion] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [latest, setLatest] = React.useState<AssistantAnswer[]>([]);

  const ask = async (text: string) => {
    setBusy(true);
    setError(null);
    try {
      const answer = await askAssistant(text.trim(), origin, hours);
      setLatest((items) => [...items, answer]);
      setQuestion("");
    } catch (cause) {
      const code = isApiError(cause) && cause.code ? ` (${cause.code})` : "";
      setError(`${describeError(cause)}${code}`);
    } finally {
      setBusy(false);
    }
  };
  const clear = async () => {
    setError(null);
    try {
      await clearConversation();
      setLatest([]);
      history.reload();
    } catch (cause) {
      setError(describeError(cause));
    }
  };

  return (
    <>
      <Alert tone="info" title="Advisory only" className="mb-3">
        The assistant summarises Security Intelligence data with a language model running on the platform. It can be wrong. It cannot act:
        keys, credentials, accounts, trust, recovery and policy change only through the platform's own reviewed actions. Check the cited sources before deciding anything.
      </Alert>
      <AsyncView state={status} onRetry={status.reload} loadingLabel="Checking the assistant" errorTitle="Assistant status is unavailable">
        {(s) => s.state !== "READY" ? (
          <Alert tone="warning" title={s.state === "NOT_CONFIGURED" ? "Assistant not configured" : "Assistant unavailable"} className="mb-3">
            {s.state === "NOT_CONFIGURED"
              ? "No language model is configured for this platform, so no answers are shown."
              : `The configured model (${s.model ?? "unknown"}) is not reachable or not installed. No answers are shown until it is.`}
          </Alert>
        ) : (
          <p className="small text-secondary">Model {s.model} via {s.provider}. Your questions and answers are kept {s.retention_days} days, visible only to you.</p>
        )}
      </AsyncView>
      <Card title="Ask about security events" headingLevel={2}>
        <form onSubmit={(e) => { e.preventDefault(); if (question.trim().length >= 3) void ask(question); }}>
          <TextAreaField label="Question" value={question} maxLength={1000} rows={3} onChange={(e) => setQuestion(e.target.value)}
            hint={`Answers use the selected data set and the last ${Math.min(hours, 168)} hours (at most 7 days).`} />
          <div className="btn-list mb-2">
            {SUGGESTIONS.map((s) => <Button key={s} variant="ghost" size="sm" disabled={busy} onClick={() => void ask(s)}>{s}</Button>)}
          </div>
          <div className="btn-list">
            <Button type="submit" loading={busy} disabled={question.trim().length < 3}>Ask</Button>
            <Button variant="secondary" disabled={busy} onClick={() => void clear()}>Clear conversation</Button>
          </div>
        </form>
        {busy && <p className="small text-secondary mt-2" role="status">The model is reading the data. This can take up to 30 seconds.</p>}
        {error && <Alert tone="danger" live="assertive" title="No answer" className="mt-3">{error}</Alert>}
      </Card>
      <div className="mt-3">
        <AsyncView state={history} onRetry={history.reload} loadingLabel="Loading conversation" errorTitle="Conversation is unavailable">
          {(items) => {
            const seen = new Set(items.map((i) => i.message_id));
            const all = [...items, ...latest.filter((i) => !seen.has(i.message_id))];
            return all.length === 0
              ? <EmptyState title="No questions yet" description="Ask about events, incidents, anomalies or control coverage." />
              : <div aria-live="polite">{all.map((item) => <AnswerCard key={item.message_id} item={item} />)}</div>;
          }}
        </AsyncView>
      </div>
    </>
  );
};
