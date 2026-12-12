import React from "react";
import { IconKey, IconLock, IconPencil, IconTrash } from "@tabler/icons-react";
import {
  changePassword,
  FACTOR_BINDING_ACTION,
  FACTOR_REMOVAL_ACTION,
  fetchMfaStatus,
  listSecurityKeys,
  registerSecurityKey,
  removeSecurityKey,
  renameSecurityKey,
  type SecurityKeySummary,
} from "../../api/stepUp.ts";
import { Card } from "../ui/Card.tsx";
import { Button } from "../ui/Button.tsx";
import { TextField } from "../ui/Field.tsx";
import { Alert } from "../ui/Alert.tsx";
import { Badge } from "../ui/StatusBadge.tsx";
import { ConfirmDialog } from "../ui/Dialog.tsx";
import { ErrorState, LoadingState } from "../ui/States.tsx";
import { StepUpCancelledError, useStepUp } from "./stepUpContext.ts";
import { useAsync } from "../../lib/useAsync.ts";
import { describeError } from "../../lib/http.ts";
import { formatDate } from "../../lib/format.ts";
import { webAuthnAvailable } from "../../lib/webauthnClient.ts";
import { isLastFactor, KEY_KIND_LABEL } from "../../lib/securityKeys.ts";
import { useAuth } from "../../context/AuthContext.ts";

/**
 * The user's passkeys and security keys: phishing resistant, unlike authenticator codes.
 * These are sign-in keys only. The wallet's SSI signing keys are separate and nothing here touches them.
 */
export const SecurityKeyCard: React.FC = () => {
  const keys = useAsync(() => listSecurityKeys(), []);
  const mfa = useAsync(() => fetchMfaStatus(), []);
  const withStepUp = useStepUp();
  const { user } = useAuth();
  const [password, setPassword] = React.useState("");
  const [label, setLabel] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [renaming, setRenaming] = React.useState<{ id: string; name: string } | null>(null);
  const [removing, setRemoving] = React.useState<SecurityKeySummary | null>(null);

  if (keys.status === "loading") return <div className="card"><LoadingState label="Checking security keys" rows={2} /></div>;
  if (keys.status === "error") return <div className="card"><ErrorState error={keys.error} title="Security keys are unavailable" onRetry={keys.reload} /></div>;
  const { configured, items } = keys.data;
  const totpEnrolled = mfa.status === "success" && mfa.data.enrolled;
  const lastFactor = isLastFactor(items.length, totpEnrolled);

  const onRegister = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      // Once the account has a factor, the server may ask for it before another one is added.
      const status = await fetchMfaStatus();
      if (status.factorBindingStepUpRequired && (status.enrolled || items.length > 0)) {
        await withStepUp(FACTOR_BINDING_ACTION, user?.id ?? "", (token) => registerSecurityKey(password, token, label), { force: true });
      } else {
        await registerSecurityKey(password, null, label);
      }
      setLabel("");
      setNotice("Key added.");
      keys.reload();
    } catch (cause) {
      setError(cause instanceof StepUpCancelledError ? cause.message : describeError(cause));
    } finally {
      setPassword("");
      setBusy(false);
    }
  };

  const onRename = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!renaming) return;
    setBusy(true);
    setError(null);
    try {
      await renameSecurityKey(renaming.id, renaming.name);
      setRenaming(null);
      keys.reload();
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  const onRemove = async () => {
    if (!removing) return;
    const target = removing;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      // Always confirmed with a factor the account still has, for this one key only.
      await withStepUp(FACTOR_REMOVAL_ACTION, target.id, (token) => removeSecurityKey(target.id, token), { force: true });
      setNotice(`"${target.name}" was removed.`);
      keys.reload();
    } catch (cause) {
      setError(cause instanceof StepUpCancelledError ? cause.message : describeError(cause));
    } finally {
      setRemoving(null);
      setBusy(false);
    }
  };

  return (
    <Card
      title="Passkeys and security keys (recommended)"
      subtitle="A passkey only works on this site, so a fake page cannot reuse it. Prefer it over authenticator codes."
      actions={items.length > 0 ? <Badge tone="success">{items.length} registered</Badge> : <Badge tone="neutral">None registered</Badge>}
    >
      {!configured && <p>This deployment has no WebAuthn address configured, so new keys cannot be added.</p>}
      {items.length > 0 && (
        <ul className="list-group list-group-flush mb-3" aria-label="Your passkeys and security keys">
          {items.map((key) => (
            <li key={key.id} className="list-group-item px-0">
              {renaming?.id === key.id ? (
                <form onSubmit={onRename} noValidate aria-label={`Rename ${key.name}`} className="d-flex flex-wrap gap-2 align-items-end">
                  <TextField label="Key name" value={renaming.name} maxLength={64} onChange={(e) => setRenaming({ id: key.id, name: e.target.value })} required />
                  <div className="btn-list mb-3">
                    <Button type="submit" size="sm" loading={busy} disabled={!renaming.name.trim()}>Save</Button>
                    <Button type="button" size="sm" variant="ghost" onClick={() => setRenaming(null)}>Cancel</Button>
                  </div>
                </form>
              ) : (
                <div className="d-flex flex-wrap align-items-center gap-2">
                  <div className="me-auto">
                    <div className="fw-bold">{key.name}</div>
                    <div className="text-secondary small">
                      {KEY_KIND_LABEL[key.kind] ?? "Authenticator"} · added {formatDate(key.createdAt)} · {key.lastUsedAt ? `last used ${formatDate(key.lastUsedAt)}` : "not used yet"}
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" icon={<IconPencil aria-hidden="true" />} onClick={() => setRenaming({ id: key.id, name: key.name })} aria-label={`Rename ${key.name}`}>Rename</Button>
                  <Button
                    size="sm"
                    variant="danger"
                    icon={<IconTrash aria-hidden="true" />}
                    onClick={() => setRemoving(key)}
                    disabled={lastFactor || busy}
                    title={lastFactor ? "Add another key or an authenticator app first." : undefined}
                    aria-label={`Remove ${key.name}`}
                  >
                    Remove
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {items.length > 0 && (
        <p className="mb-2">{items.length === 1 ? "You can confirm sensitive actions with this key." : "You can confirm sensitive actions with any of these keys."}</p>
      )}
      {items.length > 0 && lastFactor && (
        <p className="text-secondary small">This is your only second factor. Add another key or an authenticator app before you remove it.</p>
      )}
      <p className="text-secondary small">These are sign-in keys. Your wallet&apos;s signing keys, backups and credentials are separate and are not changed here.</p>
      {notice && <Alert tone="success" live="polite" title="Done" className="mb-3">{notice}</Alert>}
      {error && <Alert tone="danger" live="assertive" title="Not changed" className="mb-3">{error}</Alert>}
      {configured && (
        <form onSubmit={onRegister} noValidate aria-label="Add a passkey or security key">
          <TextField label="Name for the new key (optional)" value={label} maxLength={64} onChange={(e) => setLabel(e.target.value)} hint="For example: Work laptop, Blue key." />
          <TextField label="Password to add a key" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          <Button type="submit" variant="secondary" loading={busy} disabled={!password || !webAuthnAvailable()} icon={<IconKey aria-hidden="true" />}>
            {items.length > 0 ? "Add another key" : "Register a key"}
          </Button>
        </form>
      )}
      <ConfirmDialog
        open={removing !== null}
        title="Remove this key?"
        confirmLabel="Remove key"
        confirmVariant="danger"
        busy={busy}
        onConfirm={onRemove}
        onCancel={() => setRemoving(null)}
      >
        <p>
          You will not be able to confirm sensitive actions with <strong>{removing?.name}</strong> any more.
          First you confirm the removal with this key or another authenticator you still have.
        </p>
        <p className="mb-0">Your wallet keys and credentials are not affected.</p>
      </ConfirmDialog>
    </Card>
  );
};

export const PasswordCard: React.FC = () => {
  const { user } = useAuth();
  const withStepUp = useStepUp();
  const [current, setCurrent] = React.useState("");
  const [next, setNext] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const onSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await withStepUp("account.password.change", user?.id ?? "", (token) => changePassword(current, next, token));
      window.location.assign("/login");
    } catch (cause) {
      setError(describeError(cause));
      setBusy(false);
    } finally {
      setCurrent("");
      setNext("");
    }
  };

  return (
    <Card title="Password" subtitle="Changing it signs out every session, including this one.">
      <form onSubmit={onSubmit} noValidate aria-label="Change password">
        <TextField label="Current password" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
        <TextField label="New password" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} hint="At least 15 characters." required />
        {error && <Alert tone="danger" live="assertive" title="Password not changed" className="mb-3">{error}</Alert>}
        <Button type="submit" variant="secondary" loading={busy} disabled={!current || next.length < 15} icon={<IconLock aria-hidden="true" />}>Change password</Button>
      </form>
    </Card>
  );
};
