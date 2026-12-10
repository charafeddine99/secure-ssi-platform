import React from "react";
import { IconChevronLeft, IconChevronRight } from "@tabler/icons-react";
import {
  listOrganizationAudit,
  ORGANIZATION_AUDIT_EVENT_TYPES,
  type OrganizationAuditActor,
  type OrganizationAuditFilter,
} from "../../api/organizations.ts";
import { Button } from "../ui/Button.tsx";
import { SelectField, TextField } from "../ui/Field.tsx";
import { ErrorState, LoadingState } from "../ui/States.tsx";
import { useAsync } from "../../lib/useAsync.ts";

const EVENT_LABEL: Record<string, string> = {
  ORGANIZATION_APPLIED: "Application submitted",
  ORGANIZATION_DECIDED: "Application reviewed",
  MEMBERSHIP_INVITED: "Member invited",
  MEMBERSHIP_JOINED: "Member joined",
  MEMBERSHIP_CHANGED: "Membership changed",
  CAPABILITY_REQUESTED: "Capability requested",
  CAPABILITY_DECIDED: "Capability reviewed",
  VC_SIGNED: "Credential issued",
  VC_VERIFIED: "Presentation accepted",
  PRESENTATION_REJECTED: "Presentation rejected",
};

function actorText(actor: OrganizationAuditActor): string {
  switch (actor.kind) {
    case "PLATFORM": return "Platform trust review";
    case "ORGANIZATION": return "This organization (issuer or verifier service)";
    case "UNKNOWN": return "Outside this organization";
    case "FORMER_MEMBER": return `Former member ${actor.reference ?? ""} (${actor.roles.join(", ")})`;
    default: return `Member ${actor.reference ?? ""} (${actor.roles.join(", ")})`;
  }
}

/**
 * Read-only audit trail of one organization (P-03). Shown to organization admins and auditors; hiding it from
 * others is only convenience: the server checks the membership's audit:read on every request.
 */
export const OrganizationAuditPanel: React.FC<{ organizationId: string }> = ({ organizationId }) => {
  const [draft, setDraft] = React.useState<OrganizationAuditFilter>({ eventType: "", fromDay: "", toDay: "" });
  const [filter, setFilter] = React.useState<OrganizationAuditFilter>({ page: 1, pageSize: 20 });
  const page = useAsync(() => listOrganizationAudit(organizationId, filter), [organizationId, JSON.stringify(filter)]);
  const current = filter.page ?? 1;
  const rangeBad = Boolean(draft.fromDay && draft.toDay && draft.toDay < draft.fromDay);

  return (
    <section aria-labelledby={`audit-${organizationId}`} className="mt-3">
      <h3 className="h4" id={`audit-${organizationId}`}>Audit trail</h3>
      <p className="text-secondary small">Read-only. People appear by organization role and a short reference, not by account or address.</p>
      <form
        className="row g-2 align-items-end mb-2"
        aria-label="Filter the audit trail"
        onSubmit={(e) => { e.preventDefault(); if (!rangeBad) setFilter({ ...draft, page: 1, pageSize: 20 }); }}
        noValidate
      >
        <div className="col-12 col-md-4">
          <SelectField label="Event" value={draft.eventType ?? ""} onChange={(e) => setDraft({ ...draft, eventType: e.target.value as OrganizationAuditFilter["eventType"] })} groupClassName="mb-0">
            <option value="">All events</option>
            {ORGANIZATION_AUDIT_EVENT_TYPES.map((type) => <option key={type} value={type}>{EVENT_LABEL[type]}</option>)}
          </SelectField>
        </div>
        <div className="col-6 col-md-3">
          <TextField label="From" type="date" value={draft.fromDay ?? ""} onChange={(e) => setDraft({ ...draft, fromDay: e.target.value })} groupClassName="mb-0" />
        </div>
        <div className="col-6 col-md-3">
          <TextField label="To" type="date" value={draft.toDay ?? ""} onChange={(e) => setDraft({ ...draft, toDay: e.target.value })} error={rangeBad ? "Must be on or after From." : undefined} groupClassName="mb-0" />
        </div>
        <div className="col-12 col-md-2">
          <Button type="submit" size="sm" variant="secondary" block disabled={rangeBad}>Apply</Button>
        </div>
      </form>
      {page.status === "loading" && <LoadingState label="Loading the audit trail" />}
      {page.status === "error" && <ErrorState title="Audit trail not available" error={page.error} onRetry={page.reload} />}
      {page.status === "success" && (
        <>
          {page.data.items.length === 0 ? <p className="text-secondary">No events match.</p> : (
            <div className="table-responsive">
              <table className="table table-sm table-vcenter" aria-label="Audit events">
                <thead><tr><th scope="col">When (UTC)</th><th scope="col">Event</th><th scope="col">By</th><th scope="col">About</th><th scope="col">Details</th></tr></thead>
                <tbody>
                  {page.data.items.map((item) => (
                    <tr key={item.eventId}>
                      <td className="text-nowrap">{item.createdAt.replace("T", " ").slice(0, 19)}</td>
                      <td>{EVENT_LABEL[item.eventType] ?? item.eventType}</td>
                      <td>{actorText(item.actor)}</td>
                      <td>{item.subject ? actorText(item.subject) : "This organization"}</td>
                      <td>{Object.entries(item.details).map(([key, value]) => `${key}: ${value}`).join(", ") || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="d-flex gap-2 align-items-center">
            <Button size="sm" variant="ghost" disabled={current <= 1} onClick={() => setFilter({ ...filter, page: current - 1 })} icon={<IconChevronLeft aria-hidden="true" />}>Newer</Button>
            <span className="small text-secondary" aria-live="polite">Page {current}</span>
            <Button size="sm" variant="ghost" disabled={!page.data.hasMore} onClick={() => setFilter({ ...filter, page: current + 1 })} icon={<IconChevronRight aria-hidden="true" />}>Older</Button>
          </div>
        </>
      )}
    </section>
  );
};
