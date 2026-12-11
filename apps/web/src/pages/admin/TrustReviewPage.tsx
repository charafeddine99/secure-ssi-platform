import React from "react";
import { capabilityQueue, decideCapability, decideOrganization, MINIMUM_EVIDENCE_LENGTH, reviewQueue, TRUST_REVIEW_ACTION, type Capability, type IssuerReadiness, type ReviewItem } from "../../api/organizations.ts";
import { IssuerReadinessList } from "../../components/ssi/IssuerReadinessList.tsx";
import { Page } from "../../components/ui/PageHeader.tsx";
import { Card } from "../../components/ui/Card.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { Checkbox, TextAreaField } from "../../components/ui/Field.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { ErrorState, LoadingState } from "../../components/ui/States.tsx";
import { useStepUp } from "../../components/ssi/stepUpContext.ts";
import { useAsync } from "../../lib/useAsync.ts";
import { describeError } from "../../lib/http.ts";

/**
 * Platform trust review. Two separate checks before approval: the organization exists (official registry
 * or founding law), and the applicant may act for it. The server refuses reviewers who belong to or
 * applied for the organization, so nobody approves their own organization or capability.
 */
export const TrustReviewPage: React.FC = () => {
  const organizations = useAsync(() => reviewQueue("PENDING_MANUAL_REVIEW"), []);
  const capabilities = useAsync(() => capabilityQueue("PENDING"), []);
  React.useEffect(() => { document.title = "Trust review · Secure SSI Platform"; }, []);
  return (
    <Page eyebrow="Platform" title="Trust review" description="Organization applications and issuer/verifier capability requests. Each decision is audited.">
      <Card title="Organization applications">
        {organizations.status === "loading" && <LoadingState label="Loading applications" rows={2} />}
        {organizations.status === "error" && <ErrorState error={organizations.error} title="Applications are unavailable" onRetry={organizations.reload} />}
        {organizations.status === "success" && (organizations.data.length === 0 ? <p className="mb-0">No applications are waiting.</p> : (
          organizations.data.map((item) => <OrganizationDecision key={item.organization.organizationId} item={item} onDone={organizations.reload} />)
        ))}
      </Card>
      <Card title="Capability requests">
        {capabilities.status === "success" && (capabilities.data.length === 0 ? <p className="mb-0">No capability requests are waiting.</p> : (
          capabilities.data.map((cap) => <CapabilityDecision key={cap.capabilityId} id={cap.capabilityId} capability={cap} summary={`${cap.type} for ${cap.organizationId}: ${cap.credentialTypes.join(", ")}${cap.issuerDid ? ` · ${cap.issuerDid}` : ""}${cap.requestedClaims?.length ? ` · claims ${cap.requestedClaims.join(", ")}` : ""}${cap.redirectUris ? ` · redirect ${cap.redirectUris.join(" ")}` : ""} · ${cap.purpose}`} readiness={cap.readiness} onDone={capabilities.reload} />)
        ))}
        {capabilities.status === "error" && <ErrorState error={capabilities.error} title="Capability requests are unavailable" onRetry={capabilities.reload} />}
      </Card>
    </Page>
  );
};

/** Manual checks only: these registries are not queried by the platform. */
const SourceList: React.FC<{ title: string; sources?: string[] }> = ({ title, sources }) =>
  sources && sources.length > 0 ? (
    <div className="small mb-1">
      <span className="text-secondary">{title} (checked by you, not queried automatically):</span>
      <ul className="mb-1">{sources.map((source) => <li key={source}>{source}</li>)}</ul>
    </div>
  ) : null;

const OrganizationDecision: React.FC<{ item: ReviewItem; onDone: () => void }> = ({ item, onDone }) => {
  const withStepUp = useStepUp();
  const org = item.organization;
  const [entity, setEntity] = React.useState(false);
  const [entityEvidence, setEntityEvidence] = React.useState("");
  const [representative, setRepresentative] = React.useState(false);
  const [representativeEvidence, setRepresentativeEvidence] = React.useState("");
  const [note, setNote] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const decide = async (decision: "APPROVE" | "REJECT") => {
    setError(null);
    try {
      await withStepUp(TRUST_REVIEW_ACTION, org.organizationId, (token) => decideOrganization(org.organizationId, { decision, entityVerified: entity, entityEvidence, representativeVerified: representative, representativeEvidence, note }, token));
      onDone();
    } catch (cause) {
      setError(describeError(cause));
    }
  };
  return (
    <section className="border rounded p-3 mb-3" aria-label={`Application from ${org.legalName}`}>
      <h3 className="h4 mb-1">{org.legalName}</h3>
      <p className="text-secondary small mb-2">{org.organizationType} · {org.jurisdiction} · registry: {org.registrationReference ?? "not given"} · domain: {org.officialDomain ?? "not given"} · capabilities asked: {org.requestedCapabilities.join(", ") || "none"}</p>
      <p className="small mb-1"><strong>Applicant</strong> {item.applicantTitle} (<code>{item.applicantUserId}</code>) · evidence: {item.authorityEvidence}</p>
      <p className="small mb-2"><strong>Official contact</strong> {item.officialContact} · <strong>Use</strong> {item.intendedUse}</p>
      {item.organization.awaitingSecondApproval && <Alert tone="info" title="One approval recorded" className="mb-2">A second, different reviewer must approve before the organization is verified{item.firstApprovalBy ? ` (first approval by ${item.firstApprovalBy})` : ""}.</Alert>}
      <SourceList title="Where to check that it exists" sources={item.entityEvidenceSources} />
      <Checkbox label="The organization exists (checked in an official registry or founding law)" checked={entity} onChange={() => setEntity(!entity)} />
      <TextAreaField label="How the organization was verified" value={entityEvidence} onChange={(e) => setEntityEvidence(e.target.value)} maxLength={1000} />
      <SourceList title="Where to check the applicant's authority" sources={item.representativeEvidenceSources} />
      <Checkbox label="The applicant may act for it (confirmed through the organization's own channel)" checked={representative} onChange={() => setRepresentative(!representative)} />
      <TextAreaField label="How the applicant's authority was verified" value={representativeEvidence} onChange={(e) => setRepresentativeEvidence(e.target.value)} maxLength={1000} />
      <TextAreaField label="Decision note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} required />
      {error && <Alert tone="danger" live="assertive" title="Not decided" className="mb-3">{error}</Alert>}
      <div className="btn-list">
        <Button onClick={() => decide("APPROVE")} disabled={!entity || !representative || note.trim().length < 2 || entityEvidence.trim().length < MINIMUM_EVIDENCE_LENGTH || representativeEvidence.trim().length < MINIMUM_EVIDENCE_LENGTH}>Approve</Button>
        <Button variant="danger" onClick={() => decide("REJECT")} disabled={note.trim().length < 2}>Reject</Button>
      </div>
    </section>
  );
};

const CapabilityDecision: React.FC<{ id: string; capability: Capability; summary: string; readiness?: IssuerReadiness | null; onDone: () => void }> = ({ id, capability, summary, readiness, onDone }) => {
  const withStepUp = useStepUp();
  const [note, setNote] = React.useState("");
  const [checked, setChecked] = React.useState(false);
  const [evidence, setEvidence] = React.useState("");
  const [approvedTypes, setApprovedTypes] = React.useState<string[]>(capability.credentialTypes);
  const [error, setError] = React.useState<string | null>(null);
  const issuer = capability.type === "ISSUER";
  const decide = async (decision: "APPROVE" | "REJECT") => {
    setError(null);
    const body = decision === "APPROVE"
      ? { decision, note, authorityVerified: checked, authorityEvidence: evidence, approvedCredentialTypes: approvedTypes }
      : { decision, note };
    try {
      await withStepUp(TRUST_REVIEW_ACTION, id, (token) => decideCapability(id, body, token));
      onDone();
    } catch (cause) {
      setError(describeError(cause));
    }
  };
  return (
    <section className="border rounded p-3 mb-3" aria-label={`Capability request ${id}`}>
      <p className="small mb-2">{summary}</p>
      {readiness && <IssuerReadinessList readiness={readiness} />}
      {issuer && (capability.authorizations?.length ? (
        <fieldset className="mb-2">
          <legend className="form-label">Authorization per credential type: approve only what you checked</legend>
          {capability.authorizations.map((a) => (
            <Checkbox key={a.credentialType} label={`${a.credentialType}: ${a.basis.toLowerCase().replace(/_/g, " ")}, ${a.reference}`} checked={approvedTypes.includes(a.credentialType)} onChange={() => setApprovedTypes(approvedTypes.includes(a.credentialType) ? approvedTypes.filter((t) => t !== a.credentialType) : [...approvedTypes, a.credentialType])} />
          ))}
        </fieldset>
      ) : <Alert tone="warning" title="No authorization given" className="mb-2">This request names no authorization per credential type and cannot be approved; it must be requested again.</Alert>)}
      {!issuer && (capability.dataProtection ? (
        <p className="small mb-2">Data protection: {capability.dataProtection.legalBasis.toLowerCase().replace(/_/g, " ")} · kept {capability.dataProtection.retentionDays} days · {capability.dataProtection.privacyPolicyUrl} · {capability.dataProtection.controllerContact} · scope: {capability.dataProtection.scope}</p>
      ) : <Alert tone="warning" title="No data protection statement" className="mb-2">This request cannot be approved; it must be requested again.</Alert>)}
      <Checkbox label={issuer ? "I checked the authorization behind every type I approve" : "I checked the purpose, the data protection statement and that the claims fit the purpose"} checked={checked} onChange={() => setChecked(!checked)} />
      <TextAreaField label="What you checked" value={evidence} onChange={(e) => setEvidence(e.target.value)} maxLength={1000} />
      <TextAreaField label="Decision note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} required />
      {error && <Alert tone="danger" live="assertive" title="Not decided" className="mb-3">{error}</Alert>}
      <div className="btn-list">
        <Button onClick={() => decide("APPROVE")} disabled={note.trim().length < 2 || !checked || evidence.trim().length < MINIMUM_EVIDENCE_LENGTH || approvedTypes.length === 0}>Approve</Button>
        <Button variant="danger" onClick={() => decide("REJECT")} disabled={note.trim().length < 2}>Reject</Button>
      </div>
    </section>
  );
};
