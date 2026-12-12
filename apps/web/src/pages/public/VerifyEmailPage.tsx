import React from "react";
import { Link, useLocation } from "react-router-dom";
import { IconMail, IconMailCheck } from "@tabler/icons-react";
import {
  RESEND_COOLDOWN_SECONDS,
  confirmEmailCode,
  confirmEmailVerification,
  resendEmailVerification,
  takeVerificationTokenFromLocation,
} from "../../api/emailVerification.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError, isApiError } from "../../lib/http.ts";
import { ThemeCorner } from "../../theme/ThemeCorner.tsx";

const Shell: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="page page-center">
      <ThemeCorner />
    <main id="main" tabIndex={-1} className="container container-tight py-4">
      <div className="mb-4 d-flex justify-content-center"><BrandMark /></div>
      <div className="card card-md">
        <div className="card-body">
          <h1 className="h2 text-center mb-4">{title}</h1>
          {children}
        </div>
      </div>
      <div className="text-center text-secondary mt-3"><Link to="/login">Back to sign in</Link></div>
    </main>
  </div>
);

/**
 * The main way to confirm: the 6-digit code from the e-mail. The address comes from router state when the user
 * arrives from sign-up or sign-in, never from the URL. Asking for a new code waits a minute, as the server does.
 */
const CodeForm: React.FC<{ initialEmail: string; onConfirmed: () => void }> = ({ initialEmail, onConfirmed }) => {
  const [email, setEmail] = React.useState(initialEmail);
  const [code, setCode] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [wait, setWait] = React.useState(initialEmail ? RESEND_COOLDOWN_SECONDS : 0);

  React.useEffect(() => {
    if (wait <= 0) return undefined;
    const timer = window.setTimeout(() => setWait((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [wait]);

  const digits = code.replace(/\s/g, "");
  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!email.includes("@") || !/^[0-9]{6}$/.test(digits)) {
      setError("Enter your e-mail address and the 6-digit code from the e-mail.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await confirmEmailCode(email, digits);
      onConfirmed();
    } catch (cause) {
      setError(isApiError(cause) && cause.code === "EMAIL_VERIFICATION_LINK_INVALID"
        ? "This code is wrong, expired (after 15 minutes), already used, or replaced by a newer e-mail. After 5 wrong tries the code stops working: ask for a new one."
        : describeError(cause));
    } finally {
      setBusy(false);
    }
  };
  const onResend = async () => {
    setError(null);
    try {
      setNotice(await resendEmailVerification(email));
      setCode("");
      setWait(RESEND_COOLDOWN_SECONDS);
    } catch (cause) {
      setError(describeError(cause));
    }
  };

  return (
    <form onSubmit={onSubmit} noValidate aria-label="Confirm with the code from the e-mail">
      <TextField label="E-mail address" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      <TextField label="6-digit code" inputMode="numeric" autoComplete="one-time-code" maxLength={7} value={code} onChange={(e) => setCode(e.target.value)} required hint="The code works once, for 15 minutes. It confirms your mailbox only; you still sign in with your password." />
      {error && <Alert tone="danger" live="assertive" title="Address not confirmed" className="mb-3">{error}</Alert>}
      {notice && <Alert tone="info" live="polite" title="Check your inbox" className="mb-3">{notice}</Alert>}
      <Button type="submit" block loading={busy} icon={<IconMailCheck aria-hidden="true" />}>Confirm my address</Button>
      <Button type="button" block variant="secondary" className="mt-2" disabled={wait > 0 || !email.includes("@")} onClick={onResend} icon={<IconMail aria-hidden="true" />}>
        {wait > 0 ? `Send a new code (in ${wait} s)` : "Send a new code"}
      </Button>
    </form>
  );
};

/**
 * Opened from the e-mailed link. The token sits in the URL fragment and is removed from the address bar at once.
 * Confirming needs a click, so a mail scanner that opens the link cannot use it up.
 */
export const VerifyEmailPage: React.FC = () => {
  // Read without side effects (StrictMode runs initializers twice), then strip the fragment in an effect.
  const [token] = React.useState<string | null>(() => takeVerificationTokenFromLocation(window.location));
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [linkInvalid, setLinkInvalid] = React.useState(false);
  const [done, setDone] = React.useState(false);
  const routed = useLocation().state as { email?: unknown } | null;
  const initialEmail = typeof routed?.email === "string" ? routed.email : "";

  React.useEffect(() => {
    document.title = "Confirm your e-mail address · Secure SSI Platform";
    takeVerificationTokenFromLocation(window.location, window.history);
  }, []);

  const onConfirm = async () => {
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await confirmEmailVerification(token);
      setDone(true);
    } catch (cause) {
      if (isApiError(cause) && cause.code === "EMAIL_VERIFICATION_LINK_INVALID") setLinkInvalid(true);
      else setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <Shell title="Address confirmed">
        <Alert tone="success" live="polite" title="You can sign in now">
          Your e-mail address is confirmed. This shows only that you control the mailbox; it is not an identity check.
        </Alert>
        <Link className="btn btn-primary w-100 mt-3" to="/login">Sign in</Link>
      </Shell>
    );
  }
  if (linkInvalid) {
    return (
      <Shell title="Confirm your e-mail address">
        <Alert tone="warning" live="polite" title="This link no longer works" className="mb-3">
          It was already used, has expired, or a newer e-mail replaced it. If you already confirmed, just sign in.
          Otherwise enter the code from the latest e-mail, or ask for a new one.
        </Alert>
        <CodeForm initialEmail={initialEmail} onConfirmed={() => setDone(true)} />
      </Shell>
    );
  }
  if (!token) {
    return (
      <Shell title="Confirm your e-mail address">
        <p className="text-secondary">We sent a 6-digit code and a link to your address. Enter the code, or open the link.</p>
        <CodeForm initialEmail={initialEmail} onConfirmed={() => setDone(true)} />
      </Shell>
    );
  }
  return (
    <Shell title="Confirm your e-mail address">
      <p className="text-secondary">Confirm that this mailbox belongs to you to finish creating your account. The link works once.</p>
      {error && <Alert tone="danger" live="assertive" title="Address not confirmed" className="mb-3">{error}</Alert>}
      <Button type="button" block loading={busy} onClick={onConfirm} icon={<IconMailCheck aria-hidden="true" />}>Confirm my address</Button>
    </Shell>
  );
};
