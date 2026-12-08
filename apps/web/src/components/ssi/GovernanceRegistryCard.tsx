import React from "react";
import { listGovernanceRegistry } from "../../api/organizations.ts";
import { Card } from "../ui/Card.tsx";
import { Badge, type BadgeTone } from "../ui/StatusBadge.tsx";
import { ErrorState, LoadingState } from "../ui/States.tsx";
import { useAsync } from "../../lib/useAsync.ts";

const TONE: Record<string, BadgeTone> = { ACTIVE: "success", active: "success", SUSPENDED: "warning", suspended: "warning", REVOKED: "danger", revoked: "danger" };
const day = (iso: string | null) => (iso ? iso.slice(0, 10) : "—");

/**
 * Verified organizations from trust review (TASK 20). Read-only: decisions are made on the trust review page and
 * reach the issuer registry above by themselves. Evidence notes stay with trust review; only source kinds show.
 */
export const GovernanceRegistryCard: React.FC = () => {
  const entries = useAsync((signal) => listGovernanceRegistry(signal), []);
  return (
    <Card title="Verified organizations (governance)">
      {entries.status === "loading" && <LoadingState label="Loading verified organizations" rows={2} />}
      {entries.status === "error" && <ErrorState error={entries.error} title="Verified organizations are unavailable" onRetry={entries.reload} />}
      {entries.status === "success" && (entries.data.length === 0 ? <p className="mb-0">No organization has passed trust review yet.</p> : (
        <ul className="list-group list-group-flush" aria-label="Verified organizations">
          {entries.data.map((org) => (
            <li key={org.organizationId} className="list-group-item px-0">
              <div className="d-flex gap-2 align-items-center">
                <strong className="me-auto">{org.legalName}</strong>
                <Badge tone={TONE[org.status] ?? "neutral"}>{org.status}</Badge>
              </div>
              <div className="small text-secondary">
                {org.organizationType} · {org.jurisdiction} · reviewed {day(org.evidence.decidedAt)} · organization {org.evidence.entityVerified ? "verified" : "not verified"}, representative {org.evidence.representativeVerified ? "verified" : "not verified"} · sources: {[...org.evidence.entitySources, ...org.evidence.representativeSources].join("; ")}
              </div>
              <div className="small">History: {org.history.map((h) => `${h.status} ${day(h.at)}`).join(" → ") || "—"}</div>
              {org.issuers.map((issuer) => (
                <div key={issuer.capabilityId} className="small">
                  Issuer {issuer.issuerDid ?? "(no identifier)"} · {issuer.credentialTypes.join(", ")} · capability <Badge tone={TONE[issuer.status] ?? "neutral"}>{issuer.status}</Badge> · registry <Badge tone={TONE[issuer.registryStatus] ?? "neutral"}>{issuer.registryStatus}</Badge>
                </div>
              ))}
              {org.verifiers.map((verifier) => (
                <div key={verifier.capabilityId} className="small">
                  Verifier {verifier.clientId ?? "(no client)"} · {verifier.credentialTypes.join(", ")} · claims {verifier.requestedClaims.join(", ") || "none"} · <Badge tone={TONE[verifier.status] ?? "neutral"}>{verifier.status}</Badge>
                </div>
              ))}
            </li>
          ))}
        </ul>
      ))}
    </Card>
  );
};
