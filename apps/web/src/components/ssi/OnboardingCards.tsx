import React from "react";
import { approveInvitation, inviteAdministrator, listInvitations, type PlatformRole } from "../../api/registration.ts";
import { useAsync } from "../../lib/useAsync.ts";
import { useAuth } from "../../context/AuthContext.ts";
import { Card } from "../ui/Card.tsx";
import { Alert } from "../ui/Alert.tsx";
import { Button } from "../ui/Button.tsx";
import { SelectField, TextField } from "../ui/Field.tsx";
import { useStepUp } from "./stepUpContext.ts";
import { describeError } from "../../lib/http.ts";

const ROLE_HINTS: Record<PlatformRole, string> = {
  admin: "Runs the platform: users, backups, keys, trust registry, reviews and audit.",
  trust_reviewer: "Reviews organization applications and capabilities only. Cannot review an organization they belong to.",
  platform_auditor: "Reads the audit log and the trust registry. Changes nothing.",
};

export const InviteAdministratorCard: React.FC = () => {
  const withStepUp = useStepUp();
  const { user } = useAuth();
  const pending = useAsync(() => listInvitations(), []);
  const [approving, setApproving] = React.useState<string | null>(null);
  const approve = async (invitationId: string) => {
    setApproving(invitationId);
    setError(null);
    try {
      await withStepUp("admin.invite.approve", invitationId, (token) => approveInvitation(invitationId, token));
      pending.reload();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setApproving(null);
    }
  };
  const [email, setEmail] = React.useState("");
  const [role, setRole] = React.useState<PlatformRole>("admin");
  const [link, setLink] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const invite = async () => {
    const address = email.trim().toLowerCase();
    setBusy(true);
    setError(null);
    setLink(null);
    try {
      const code = await withStepUp("admin.invite", address, (token) => inviteAdministrator(address, token, role));
      setLink(`${window.location.origin}/register?invite=${encodeURIComponent(code)}`);
      setEmail("");
      pending.reload();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card title="Invite platform staff" subtitle="Platform staff cannot sign up themselves. The link works once, for this address, for 24 hours, and only after a second administrator approved it.">
      {error && <Alert tone="danger" live="assertive" title="Not done" className="mb-3">{error}</Alert>}
      {link && <Alert tone="success" live="polite" title="Send this link privately" className="mb-3"><span className="text-break">{link}</span><br />It starts working once another administrator approves the invitation below.</Alert>}
      {pending.status === "success" && pending.data.length > 0 && (
        <ul className="list-group list-group-flush mb-3" aria-label="Open invitations">
          {pending.data.map((row) => (
            <li key={row.invitationId} className="list-group-item px-0 d-flex flex-wrap gap-2 align-items-center">
              <span className="me-auto">{row.email} · {row.role.replace("_", " ")} · {row.approvedBy ? "approved" : "waiting for a second administrator"}</span>
              {!row.approvedBy && row.invitedBy !== user?.id && (
                <Button size="sm" variant="secondary" loading={approving === row.invitationId} onClick={() => approve(row.invitationId)}>Approve</Button>
              )}
            </li>
          ))}
        </ul>
      )}
      <TextField label="E-mail address" type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} />
      <SelectField label="Platform role" value={role} onChange={(e) => setRole(e.target.value as PlatformRole)} hint={ROLE_HINTS[role]}>
        <option value="admin">Administrator</option>
        <option value="trust_reviewer">Trust reviewer</option>
        <option value="platform_auditor">Platform auditor</option>
      </SelectField>
      <Button variant="secondary" loading={busy} disabled={!email.includes("@")} onClick={invite}>Create invitation</Button>
    </Card>
  );
};
