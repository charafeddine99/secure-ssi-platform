import React from "react";
import { Link } from "react-router-dom";
import { IconMail, IconLock } from "@tabler/icons-react";
import { confirmPasswordReset, fetchPasswordResetAvailable, requestPasswordReset, takeResetTokenFromLocation } from "../../api/passwordReset.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError, isApiError } from "../../lib/http.ts";
import { ThemeCorner } from "../../theme/ThemeCorner.tsx";

const MINIMUM_PASSWORD = 15;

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

const NOT_AVAILABLE = "Password reset by e-mail is not available on this deployment. If you cannot sign in, ask an administrator, or use Guardian recovery for your wallet.";

/** Asks for a reset link. The answer is the same whether or not the address has an account. */
export const ForgotPasswordPage: React.FC = () => {
  const [email, setEmail] = React.useState("");
  const [available, setAvailable] = React.useState<boolean | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [answer, setAnswer] = React.useState<string | null>(null);

  React.useEffect(() => {
    document.title = "Forgot password · Secure SSI Platform";
    fetchPasswordResetAvailable().then(setAvailable).catch(() => setAvailable(null));
  }, []);

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setAnswer(await requestPasswordReset(email));
    } catch (cause) {
      setError(isApiError(cause) && cause.status === 503 ? NOT_AVAILABLE : describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Shell title="Forgot your password?">
      {available === false ? (
        <Alert tone="info" live="polite" title="Not available here">{NOT_AVAILABLE}</Alert>
      ) : answer ? (
        // Phrased as a promise to try, never as "sent": delivery is not confirmed to the browser.
        <Alert tone="info" live="polite" title="Check your inbox">{answer}</Alert>
      ) : (
        <form onSubmit={onSubmit} noValidate aria-label="Ask for a password reset link">
          <p className="text-secondary">
            Enter the e-mail address you sign in with. If it belongs to an account, a link to choose a new password will be sent to it.
            Your security keys, authenticator app and Guardians stay as they are.
          </p>
          <TextField label="E-mail address" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          {error && <Alert tone="danger" live="assertive" title="Request not sent" className="mb-3">{error}</Alert>}
          <Button type="submit" block loading={busy} disabled={!email.includes("@")} icon={<IconMail aria-hidden="true" />}>Send reset link</Button>
        </form>
      )}
    </Shell>
  );
};

/** Opened from the e-mailed link; the token sits in the URL fragment and is removed from the address bar at once. */
export const ResetPasswordPage: React.FC = () => {
  // Read without side effects (StrictMode runs initializers twice), then strip the fragment in an effect.
  const [token] = React.useState<string | null>(() => takeResetTokenFromLocation(window.location));
  const [password, setPassword] = React.useState("");
  const [repeat, setRepeat] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [done, setDone] = React.useState(false);

  React.useEffect(() => {
    document.title = "Choose a new password · Secure SSI Platform";
    takeResetTokenFromLocation(window.location, window.history);
  }, []);

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await confirmPasswordReset(token, password);
      setDone(true);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setPassword("");
      setRepeat("");
      setBusy(false);
    }
  };

  if (!token) {
    return (
      <Shell title="Choose a new password">
        <Alert tone="warning" live="polite" title="This link is incomplete">
          Open the link from the e-mail again, or <Link to="/forgot-password">ask for a new one</Link>.
        </Alert>
      </Shell>
    );
  }
  if (done) {
    return (
      <Shell title="Password changed">
        <Alert tone="success" live="polite" title="Your new password is set">
          Every session was signed out. Sign in with the new password. Your security keys and authenticator app are unchanged,
          and for a while adding a new one will need one you already have.
        </Alert>
        <Link className="btn btn-primary w-100 mt-3" to="/login">Sign in</Link>
      </Shell>
    );
  }
  return (
    <Shell title="Choose a new password">
      <form onSubmit={onSubmit} noValidate aria-label="Choose a new password">
        <TextField label="New password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} hint={`At least ${MINIMUM_PASSWORD} characters. A long phrase works well.`} required />
        <TextField label="Repeat the new password" type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} error={repeat && repeat !== password ? "The two passwords differ." : undefined} required />
        {error && <Alert tone="danger" live="assertive" title="Password not changed" className="mb-3">{error}</Alert>}
        <Button type="submit" block loading={busy} disabled={password.length < MINIMUM_PASSWORD || password !== repeat} icon={<IconLock aria-hidden="true" />}>Set new password</Button>
      </form>
    </Shell>
  );
};
