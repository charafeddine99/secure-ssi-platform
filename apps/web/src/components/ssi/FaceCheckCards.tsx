import React from "react";
import { IconFaceId } from "@tabler/icons-react";
import {
  BIOMETRIC_ENROLL_ACTION, createChallenge, enrollFace, fetchConsent, verifyFace, withdrawFace,
  type Availability, type Challenge, type Consent,
} from "../../api/biometric.ts";
import { submitFaceCheckTicket, type RecoveryRequest } from "../../api/recovery.ts";
import { ERROR_CODE_TEXT, consentMatches, failureText } from "../../biometric/faceCheck.ts";
import { useAuth } from "../../context/AuthContext.ts";
import { describeError, isApiError } from "../../lib/http.ts";
import { formatDateTime, formatDuration } from "../../lib/format.ts";
import { Alert } from "../ui/Alert.tsx";
import { Button } from "../ui/Button.tsx";
import { Card } from "../ui/Card.tsx";
import { ConfirmDialog, Dialog } from "../ui/Dialog.tsx";
import { Checkbox } from "../ui/Field.tsx";
import { Badge } from "../ui/StatusBadge.tsx";
import { useToast } from "../ui/toastContext.ts";
import { FaceCapture } from "./FaceCapture.tsx";
import { StepUpCancelledError, useStepUp } from "./stepUpContext.ts";

/** Server error → sentence. Network loss says that nothing was saved. */
function faceErrorText(error: unknown): string {
  if (isApiError(error)) {
    if (error.code && ERROR_CODE_TEXT[error.code]) return ERROR_CODE_TEXT[error.code];
    if (error.kind === "network" || error.kind === "timeout") {
      return "The connection was lost before the server answered. Nothing was saved; try again.";
    }
  }
  return describeError(error);
}

type Flow =
  | { kind: "idle" }
  | { kind: "consent"; consent: Consent; accepted: boolean }
  | { kind: "capture"; challenge: Challenge; consent: Consent | null }
  | { kind: "checking" };

/** Security settings: consent, enrollment (with a fresh second factor) and withdrawal of the face template. */
export const FaceEnrollmentCard: React.FC<{ availability: Availability; onChanged: () => void }> = ({ availability, onChanged }) => {
  const toast = useToast();
  const withStepUp = useStepUp();
  const { user } = useAuth();
  const [flow, setFlow] = React.useState<Flow>({ kind: "idle" });
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [confirmWithdraw, setConfirmWithdraw] = React.useState(false);

  if (!availability.available) {
    return (
      <Card title="Face check for recovery" subtitle="Optional. Shortens the wait after your guardians approve a recovery.">
        <Alert tone="info" title="Not available">{availability.message}</Alert>
      </Card>
    );
  }
  const { status } = availability;
  const outdatedConsent = status.enrolled && status.consentVersion !== status.currentConsentVersion;

  const openConsent = async () => {
    setError(null);
    setBusy(true);
    try {
      const consent = await fetchConsent();
      if (!(await consentMatches(consent))) {
        setError("The consent text could not be verified. Nothing was saved; reload the page and try again.");
        return;
      }
      setFlow({ kind: "consent", consent, accepted: false });
    } catch (cause) {
      setError(faceErrorText(cause));
    } finally {
      setBusy(false);
    }
  };

  const startCapture = async (consent: Consent) => {
    setError(null);
    setBusy(true);
    try {
      setFlow({ kind: "capture", challenge: await createChallenge("ENROLL"), consent });
    } catch (cause) {
      setError(faceErrorText(cause));
      setFlow({ kind: "idle" });
    } finally {
      setBusy(false);
    }
  };

  const submit = async (challenge: Challenge, consent: Consent, frames: string[]) => {
    setFlow({ kind: "checking" });
    try {
      const result = await withStepUp(BIOMETRIC_ENROLL_ACTION, user?.id ?? "",
        (token) => enrollFace(challenge.challengeId, frames, consent, token), { force: true });
      if (result.outcome === "ENROLLED") {
        toast("success", "Face check is set up.");
        setFlow({ kind: "idle" });
        onChanged();
        return;
      }
      setError(failureText(result.failure, result.step, challenge.steps));
    } catch (cause) {
      setError(cause instanceof StepUpCancelledError ? cause.message : faceErrorText(cause));
    }
    setFlow({ kind: "idle" });
  };

  const withdraw = async () => {
    setBusy(true);
    try {
      await withdrawFace();
      toast("success", "Your face template was deleted.");
      setConfirmWithdraw(false);
      onChanged();
    } catch (cause) {
      setError(faceErrorText(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="Face check for recovery"
      subtitle="Optional. Shortens the wait after your guardians approve a recovery. It never approves anything by itself."
      actions={status.enrolled ? <Badge tone="success">Set up</Badge> : <Badge tone="neutral">Off</Badge>}
    >
      {status.enrolled ? (
        <p>Enrolled {status.enrolledAt ? formatDateTime(status.enrolledAt) : ""}. Your face template is stored encrypted; the pictures were not kept.</p>
      ) : (
        <p>When on, a recovery request can confirm it is you with a short camera check. Without it, recovery still works through your guardians, with a longer wait.</p>
      )}
      {outdatedConsent && (
        <Alert tone="warning" title="The consent text changed" className="mb-3">
          Your face check stays off for recovery until you delete it and set it up again with the current text.
        </Alert>
      )}
      {error && <Alert tone="danger" live="assertive" title="Face check not set up" className="mb-3">{error}</Alert>}
      {flow.kind === "checking" && <Alert tone="info" live="polite" className="mb-3">Checking the pictures on the server…</Alert>}
      <div className="btn-list">
        {!status.enrolled && (
          <Button icon={<IconFaceId size={18} aria-hidden="true" />} loading={busy} onClick={openConsent}>Set up face check</Button>
        )}
        {status.enrolled && <Button variant="danger" onClick={() => setConfirmWithdraw(true)}>Delete and withdraw consent</Button>}
      </div>

      <Dialog
        open={flow.kind === "consent"}
        title="Explicit consent for the face check"
        onClose={() => setFlow({ kind: "idle" })}
        closeOnBackdrop={false}
        actions={flow.kind === "consent" ? (
          <>
            <Button variant="secondary" onClick={() => setFlow({ kind: "idle" })}>Not now</Button>
            <Button disabled={!flow.accepted} loading={busy} onClick={() => startCapture(flow.consent)}>I consent, continue</Button>
          </>
        ) : null}
      >
        {flow.kind === "consent" && (
          <>
            <p lang="tr">{(flow.consent.text as Record<string, string>).tr}</p>
            <p lang="en" className="text-secondary">{(flow.consent.text as Record<string, string>).en}</p>
            <p className="small text-secondary">Version {flow.consent.version}. You will confirm with your authenticator or passkey before anything is stored.</p>
            <Checkbox
              checked={flow.accepted}
              onChange={(event) => setFlow({ ...flow, accepted: event.target.checked })}
              label="I have read this and give my explicit consent."
            />
          </>
        )}
      </Dialog>

      <Dialog open={flow.kind === "capture"} title="Set up face check" onClose={() => setFlow({ kind: "idle" })} closeOnBackdrop={false}>
        {flow.kind === "capture" && flow.consent && (
          <FaceCapture
            steps={flow.challenge.steps}
            onCaptured={(frames) => submit(flow.challenge, flow.consent as Consent, frames)}
            onCancel={() => setFlow({ kind: "idle" })}
          />
        )}
      </Dialog>

      <ConfirmDialog
        open={confirmWithdraw}
        title="Delete your face template?"
        confirmLabel="Delete"
        confirmVariant="danger"
        busy={busy}
        onConfirm={withdraw}
        onCancel={() => setConfirmWithdraw(false)}
      >
        <p>The template is deleted at once. If your recovery policy requires a face check, future recoveries take the longer wait. You can set it up again later.</p>
      </ConfirmDialog>
    </Card>
  );
};

/**
 * Recovery in progress: a face check removes the extra wait. Failing or skipping it never blocks the recovery;
 * the guardians' approvals still complete it after the longer wait.
 */
export const RecoveryFaceStep: React.FC<{ request: RecoveryRequest; availability: Availability; onPassed: () => void }> = ({ request, availability, onPassed }) => {
  const toast = useToast();
  const [challenge, setChallenge] = React.useState<Challenge | null>(null);
  const [checking, setChecking] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  if (request.faceCheckStatus === "NOT_REQUIRED") return null;
  if (request.faceCheckStatus === "PASSED") {
    return <Alert tone="success" title="Face check passed" className="mb-3">The extra wait was removed. Your guardians' approvals are still required.</Alert>;
  }
  const extra = formatDuration(request.faceCheckExtraWaitSeconds);
  if (!availability.available || !availability.status.enrolled) {
    return (
      <Alert tone="info" title="Face check not possible" className="mb-3">
        {availability.available ? "No face is enrolled for your account." : availability.message} Recovery continues with your guardians; it waits {extra} longer after they approve.
      </Alert>
    );
  }

  const start = async () => {
    setError(null);
    setBusy(true);
    try {
      setChallenge(await createChallenge("RECOVERY", request.requestId));
    } catch (cause) {
      setError(faceErrorText(cause));
    } finally {
      setBusy(false);
    }
  };

  const submit = async (current: Challenge, frames: string[]) => {
    setChallenge(null);
    setChecking(true);
    try {
      const result = await verifyFace(current.challengeId, frames);
      if (result.outcome === "MATCH" && result.ticket) {
        const updated = await submitFaceCheckTicket(request.requestId, result.ticket);
        if (updated.faceCheckStatus !== "PASSED") throw new Error("Recovery did not accept the face check. Nothing changed; try again.");
        toast("success", "Face check passed. The extra wait was removed.");
        onPassed();
        return;
      }
      setError(result.outcome === "NO_MATCH"
        ? "The face did not match the enrolled face. You can try again, or let the recovery continue with the longer wait."
        : failureText(result.failure, result.step, current.steps));
    } catch (cause) {
      setError(faceErrorText(cause));
    } finally {
      setChecking(false);
    }
  };

  return (
    <div className="mb-3">
      <Alert tone="warning" title="Confirm it is you to shorten the wait">
        Your recovery policy asks for a face check. Without it, the key changes {extra} later than it otherwise would.
        Nothing else depends on it: your guardians still decide.
      </Alert>
      {error && <Alert tone="danger" live="assertive" title="Face check did not pass" className="mt-2">{error}</Alert>}
      {checking && <Alert tone="info" live="polite" className="mt-2">Checking the pictures on the server…</Alert>}
      <Button className="mt-2" icon={<IconFaceId size={18} aria-hidden="true" />} loading={busy || checking} onClick={start}>Confirm with my face</Button>
      <Dialog open={challenge !== null} title="Confirm with your face" onClose={() => setChallenge(null)} closeOnBackdrop={false}>
        {challenge && <FaceCapture steps={challenge.steps} onCaptured={(frames) => submit(challenge, frames)} onCancel={() => setChallenge(null)} />}
      </Dialog>
    </div>
  );
};
