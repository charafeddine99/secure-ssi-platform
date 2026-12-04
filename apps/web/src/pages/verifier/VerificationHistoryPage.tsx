import React from "react";
import { IconChevronLeft, IconChevronRight, IconEye, IconPlus, IconRefresh } from "@tabler/icons-react";
import { listOid4vpSessions, type Oid4vpSession } from "../../api/presentation.ts";
import { Page } from "../../components/ui/PageHeader.tsx";
import { Card, DataGrid, Table } from "../../components/ui/Card.tsx";
import { Button, ButtonLink } from "../../components/ui/Button.tsx";
import { AsyncView } from "../../components/ui/AsyncView.tsx";
import { EmptyState } from "../../components/ui/States.tsx";
import { Badge, type BadgeTone } from "../../components/ui/StatusBadge.tsx";
import { IdentifierText } from "../../components/ui/IdentifierText.tsx";
import { PolicyBanner, VerificationMatrix } from "../../components/ssi/VerificationMatrix.tsx";
import { useAsync } from "../../lib/useAsync.ts";
import { formatDateTime, humanize, renderClaimValue } from "../../lib/format.ts";

const PAGE_SIZE = 20;

function statusTone(status: string): BadgeTone {
  switch (status.toUpperCase()) {
    case "VERIFIED": return "success";
    case "REJECTED": return "danger";
    case "PENDING": return "info";
    default: return "neutral";
  }
}

export const VerificationHistoryPage: React.FC = () => {
  const [offset, setOffset] = React.useState(0);
  const [selected, setSelected] = React.useState<Oid4vpSession | null>(null);
  const history = useAsync((signal) => listOid4vpSessions({ limit: PAGE_SIZE, offset, signal }), [offset]);

  return (
    <Page
      eyebrow="Verifier workspace"
      title="Verification history"
      description="Owner-scoped history of presentation requests created by this verifier account."
      breadcrumbs={[{ label: "Verifier", to: "/verifier" }, { label: "History" }]}
      actions={(
        <div className="btn-list">
          <Button variant="secondary" onClick={history.reload} icon={<IconRefresh aria-hidden="true" />}>Refresh</Button>
          <ButtonLink to="/verifier/request" icon={<IconPlus aria-hidden="true" />}>New request</ButtonLink>
        </div>
      )}
    >
      <Card
        title="Presentation requests"
        flush
        footer={history.status === "success" && (offset > 0 || history.data.hasMore) ? (
          <div className="d-flex align-items-center justify-content-between gap-2">
            <span className="small text-secondary">
              Showing {offset + 1}–{offset + history.data.items.length}
            </span>
            <div className="btn-list">
              <Button
                variant="secondary"
                size="sm"
                disabled={offset === 0}
                onClick={() => { setSelected(null); setOffset((value) => Math.max(0, value - PAGE_SIZE)); }}
                icon={<IconChevronLeft aria-hidden="true" />}
              >
                Previous
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={!history.data.hasMore}
                onClick={() => { setSelected(null); setOffset((value) => value + PAGE_SIZE); }}
                icon={<IconChevronRight aria-hidden="true" />}
              >
                Next
              </Button>
            </div>
          </div>
        ) : undefined}
      >
        <AsyncView state={history} onRetry={history.reload} loadingLabel="Loading verification history">
          {(data) => data.items.length === 0 ? (
            <EmptyState
              title="No verification requests yet"
              description="Create a presentation request to start verifying holder credentials."
              action={<ButtonLink to="/verifier/request" variant="secondary">New request</ButtonLink>}
            />
          ) : (
            <Table caption="Verification requests created by this verifier">
              <thead>
                <tr>
                  <th scope="col">Purpose</th>
                  <th scope="col">Status</th>
                  <th scope="col">Consent</th>
                  <th scope="col">Policy result</th>
                  <th scope="col">Expires</th>
                  <th scope="col"><span className="visually-hidden">Inspect</span></th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((session) => {
                  const isSelected = selected?.sessionId === session.sessionId;
                  return (
                    <tr key={session.sessionId}>
                      <th scope="row" className="fw-medium">
                        <div>{session.purpose || "No purpose supplied"}</div>
                        <div className="small text-secondary"><IdentifierText value={session.sessionId} label="session ID" copy={false} /></div>
                      </th>
                      <td data-label="Status"><Badge tone={statusTone(session.status)}>{humanize(session.status)}</Badge></td>
                      <td data-label="Consent">{humanize(session.consentStatus || "PENDING")}</td>
                      <td data-label="Policy result">
                        {session.verificationResult ? (
                          <Badge tone={session.verificationResult.finalPolicyResult === "ACCEPTED" ? "success" : "danger"}>
                            {humanize(session.verificationResult.finalPolicyResult)}
                          </Badge>
                        ) : (
                          <span className="text-secondary">—</span>
                        )}
                      </td>
                      <td data-label="Expires">{formatDateTime(session.expiresAt)}</td>
                      <td className="text-end">
                        <Button
                          variant={isSelected ? "primary" : "ghost"}
                          size="sm"
                          onClick={() => setSelected(isSelected ? null : session)}
                          icon={<IconEye aria-hidden="true" />}
                        >
                          {isSelected ? "Hide" : "Inspect"}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}
        </AsyncView>
      </Card>

      {selected && (
        <>
          <Card title="Selected request details">
            <DataGrid items={[
              { label: "Session ID", value: <IdentifierText value={selected.sessionId} label="session ID" /> },
              { label: "Purpose", value: selected.purpose || "No purpose supplied" },
              { label: "Requested fields", value: selected.requestedFields.length ? selected.requestedFields.join(", ") : "None listed" },
              { label: "Status", value: <Badge tone={statusTone(selected.status)}>{humanize(selected.status)}</Badge> },
              { label: "Holder decision", value: humanize(selected.consentStatus || "PENDING") },
              { label: "Expires", value: formatDateTime(selected.expiresAt) },
            ]} />
          </Card>

          <PolicyBanner
            result={selected.verificationResult}
            pendingText={selected.status === "REJECTED" && !selected.verificationResult
              ? `The holder declined${selected.rejectionReason ? `: ${selected.rejectionReason}` : "."}`
              : selected.status === "EXPIRED"
                ? "The request expired before a presentation arrived."
                : undefined}
          />

          {selected.verificationResult && (
            <Card title="Verification checks" flush>
              <VerificationMatrix result={selected.verificationResult} />
            </Card>
          )}

          {selected.disclosedClaims && Object.keys(selected.disclosedClaims).length > 0 && (
            <Card title="Disclosed attributes" flush>
              <Table caption="Disclosed attributes for the selected request">
                <thead><tr><th scope="col">Attribute</th><th scope="col">Value</th></tr></thead>
                <tbody>
                  {Object.entries(selected.disclosedClaims).map(([key, value]) => (
                    <tr key={key}>
                      <th scope="row" className="fw-medium">{humanize(key)}</th>
                      <td data-label="Value">{renderClaimValue(value)}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            </Card>
          )}
        </>
      )}
    </Page>
  );
};
