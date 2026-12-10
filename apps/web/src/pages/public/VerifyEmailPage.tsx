import React from "react";
import { Link } from "react-router-dom";
import { IconMail, IconMailCheck } from "@tabler/icons-react";
import { confirmEmailVerification, resendEmailVerification, takeVerificationTokenFromLocation } from "../../api/emailVerification.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError, isApiError } from "../../lib/http.ts";

const Shell: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="page page-center">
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

/** Asks for a new link. The answer is the same whether or not the address has an account that needs one. */
const ResendForm: React.FC = () => {
  const [email, setEmail] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [answer, setAnswer] = React.useState<string | null>(null);

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setAnswer(await resendEmailVerification(email));
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  if (answer) return <Alert tone="info" live="polite" title="Check your inbox">{answer}</Alert>;
  return (
    <form onSubmit={onSubmit} noValidate aria-label="Ask for a new confirmation link">
      <TextField label="E-mail address" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      {error && <Alert tone="danger" live="assertive" title="Request not sent" className="mb-3">{error}</Alert>}
      <Button type="submit" block variant="secondary" loading={busy} disabled={!email.includes("@")} icon={<IconMail aria-hidden="true" />}>Send a new link</Button>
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
  if (!token || linkInvalid) {
    return (
      <Shell title="Confirm your e-mail address">
        <Alert tone="warning" live="polite" title={linkInvalid ? "This link no longer works" : "This link is incomplete"} className="mb-3">
          {linkInvalid
            ? "It was already used, has expired, or a newer link replaced it. If you already confirmed, just sign in. Otherwise ask for a new link."
            : "Open the link from the e-mail again, or ask for a new one."}
        </Alert>
        <ResendForm />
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
