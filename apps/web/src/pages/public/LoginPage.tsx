import React from "react";
import { Link, Navigate, useLocation } from "react-router-dom";
import { IconCircleCheck, IconLogin2, IconMail, IconPalette, IconShieldCheck } from "@tabler/icons-react";
import { resendEmailVerification } from "../../api/emailVerification.ts";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError } from "../../lib/http.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { useAuth } from "../../context/AuthContext.ts";
import { roleHomePath } from "../../routes/navigation.ts";
import { useAppearance, useArtArea } from "../../theme/appearance.ts";
import { ModeToggle } from "../../theme/ModeToggle.tsx";

const POINTS = ["W3C Verifiable Credentials 2.0", "OpenID4VCI and OpenID4VP", "Passkeys and step-up"];
const CHECKS = ["Signature valid", "Issuer in the trust registry", "Not revoked", "Within validity period", "Holder consented"];

/** Tabler sign-in-cover layout: form column + brand artwork column. */
export const LoginPage: React.FC = () => {
  const { user, login, sessionExpired, status } = useAuth();
  const { setPanelOpen } = useAppearance();
  useArtArea("public");
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from;
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [errors, setErrors] = React.useState<{ username?: string; password?: string }>({});
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  // Set only after the password was accepted for an account whose address is not confirmed yet.
  const [unverified, setUnverified] = React.useState<string | null>(null);
  const [resend, setResend] = React.useState<{ busy: boolean; answer: string | null; error: string | null }>({ busy: false, answer: null, error: null });

  React.useEffect(() => { document.title = "Sign in · Secure SSI Platform"; }, []);

  if (user) return <Navigate to={from && from !== "/login" ? from : roleHomePath(user.role, user.permissions)} replace />;

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const next: typeof errors = {};
    if (!username.trim()) next.username = "Enter your username.";
    if (!password) next.password = "Enter your password.";
    setErrors(next);
    setFailure(null);
    setUnverified(null);
    setResend({ busy: false, answer: null, error: null });
    if (next.username || next.password) {
      document.getElementById(next.username ? "login-username" : "login-password")?.focus();
      return;
    }
    setBusy(true);
    const result = await login(username, password);
    setBusy(false);
    if (!result.ok) {
      setFailure(result.message);
      if (result.reason === "email_not_verified") setUnverified(username.trim());
      setPassword("");
    }
  };

  const onResend = async () => {
    if (!unverified) return;
    setResend({ busy: true, answer: null, error: null });
    try {
      setResend({ busy: false, answer: await resendEmailVerification(unverified), error: null });
    } catch (cause) {
      setResend({ busy: false, answer: null, error: describeError(cause) });
    }
  };

  return (
    <div className="page">
      <div className="row g-0 flex-fill">
        <main id="main" tabIndex={-1} className="col-12 col-lg-6 col-xl-5 d-flex flex-column justify-content-center bg-body ssi-auth-panel">
          <div className="container ssi-auth-form my-5 px-4">
            <div className="mb-5 d-flex align-items-center justify-content-between">
              <BrandMark />
              <div className="d-flex gap-1">
                <ModeToggle className="btn-ghost-secondary" />
                <button type="button" className="btn btn-ghost-secondary btn-icon" aria-label="Appearance" onClick={() => setPanelOpen(true)}>
                  <IconPalette size={20} aria-hidden="true" />
                </button>
              </div>
            </div>
            <h1 className="h1 mb-1">Sign in</h1>
            <p className="text-secondary mb-4">Access your Secure SSI workspace.</p>
            <form onSubmit={onSubmit} noValidate aria-describedby={failure ? "login-failure" : undefined}>
              {(sessionExpired && !failure) || status === "unavailable" || failure ? (
                <div className="vstack gap-3 mb-3">
                  {sessionExpired && !failure && <Alert tone="warning" live="polite" title="Your session ended">Sign in again to continue.</Alert>}
                  {status === "unavailable" && <Alert tone="danger" live="polite" title="Identity Service unreachable">Try signing in again.</Alert>}
                  {failure && unverified && (
                    <div id="login-failure">
                      <Alert tone="warning" live="assertive" title="E-mail address not confirmed">
                        {failure}
                        <div className="mt-2">
                          {resend.answer ? (
                            <span role="status">{resend.answer}</span>
                          ) : (
                            <Button type="button" variant="secondary" size="sm" loading={resend.busy} onClick={onResend} icon={<IconMail aria-hidden="true" />}>Send a new link</Button>
                          )}
                          {resend.error && <div className="text-danger mt-1" role="alert">{resend.error}</div>}
                        </div>
                      </Alert>
                    </div>
                  )}
                  {failure && !unverified && <div id="login-failure"><Alert tone="danger" live="assertive" title="Sign-in failed">{failure}</Alert></div>}
                </div>
              ) : null}
              <TextField
                label="Username"
                name="username"
                autoComplete="username"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                error={errors.username}
                required
                id="login-username"
              />
              <TextField
                label="Password"
                name="password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                error={errors.password}
                required
                id="login-password"
              />
              <div className="form-footer">
                <Button type="submit" loading={busy} block icon={<IconLogin2 aria-hidden="true" />}>Sign in</Button>
              </div>
            </form>
            <div className="text-secondary mt-3"><Link className="text-decoration-underline" to="/forgot-password">Forgot your password?</Link></div>
            <div className="text-secondary mt-2">New here? <Link className="text-decoration-underline" to="/register">Create an account</Link></div>
            <div className="text-secondary mt-2 small"><Link to="/">Back to overview</Link></div>
          </div>
        </main>
        <div className="col-12 col-lg-6 col-xl-7 d-none d-lg-block">
          <div className="ssi-auth-cover pm-auth-cover h-100 min-vh-100 d-flex flex-column justify-content-center p-5">
            <div className="pm-auth-showcase">
              <h2 className="pm-auth-title">Every check, shown on its own.</h2>
              <p className="pm-auth-lead">A verifier sees exactly why a credential passed — or why it did not.</p>
              <div className="pm-verify-card" aria-hidden="true">
                <div className="pm-verify-head">
                  <span className="pm-verify-badge"><IconShieldCheck size={18} /></span>
                  <div>
                    <div className="pm-verify-name">University Degree</div>
                    <div className="pm-verify-sub">Presented just now · OpenID4VP</div>
                  </div>
                  <span className="pm-verify-status">Verified</span>
                </div>
                <ul className="pm-verify-checks">
                  {CHECKS.map((check, index) => (
                    <li key={check} className="pm-verify-check" data-step={index}>
                      <IconCircleCheck size={16} />{check}
                    </li>
                  ))}
                </ul>
              </div>
              <ul className="pm-auth-points list-unstyled mb-0">
                {POINTS.map((point) => <li key={point}>{point}</li>)}
              </ul>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
