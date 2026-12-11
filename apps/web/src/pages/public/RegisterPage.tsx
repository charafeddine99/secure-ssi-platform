import React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { registerAccount, type RegistrationRole } from "../../api/registration.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError } from "../../lib/http.ts";

const ROLE_NOTES: Record<RegistrationRole, string> = {
  holder: "For people who keep credentials in a wallet. You can sign in straight away.",
  admin: "Administrator accounts need an invitation from another administrator.",
};

export const RegisterPage: React.FC = () => {
  const [params] = useSearchParams();
  const invitationCode = params.get("invite") ?? "";
  // Public sign-up is personal only; issuer and verifier access comes from an approved organization.
  const role: RegistrationRole = invitationCode ? "admin" : "holder";
  const [email, setEmail] = React.useState("");
  const [displayName, setDisplayName] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [done, setDone] = React.useState<string | null>(null);
  // Problems are shown after the first submit attempt, so the button always answers instead of staying grey.
  const [tried, setTried] = React.useState(false);
  const problems = {
    displayName: displayName.trim().length < 2 ? "Enter your full name (at least 2 characters)." : null,
    email: /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim()) ? null : "Enter a valid e-mail address.",
    password: password.length < 15 ? `Use at least 15 characters (${password.length}/15 so far).` : null,
  };
  const invalid = Boolean(problems.displayName || problems.email || problems.password);

  React.useEffect(() => { document.title = "Create account · Secure SSI Platform"; }, []);

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setTried(true);
    setError(null);
    if (invalid) return;
    setBusy(true);
    try {
      setDone(await registerAccount({
        email: email.trim(),
        displayName: displayName.trim(),
        password,
        role,
        ...(role === "admin" ? { invitationCode } : {}),
      }));
      setPassword("");
    } catch (cause) {
      // Keep what was typed, so a refused password can be changed instead of typed again from scratch.
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page page-center">
      <main id="main" tabIndex={-1} className="container container-tight py-4">
        <div className="mb-4 d-flex justify-content-center"><BrandMark /></div>
        <div className="card card-md">
          <div className="card-body">
            <h1 className="h2 text-center mb-4">Create your account</h1>
            {done ? (
              <>
                <Alert tone="success" live="polite" title="Request received" className="mb-3">
                  {done} If you already had an account with this address, use your existing password or reset it from the sign-in page.
                </Alert>
                <Link className="btn btn-primary w-100" to="/login">Go to sign in</Link>
              </>
            ) : (
              <form onSubmit={onSubmit} noValidate>
                {error && <Alert tone="danger" live="assertive" title="Account not created" className="mb-3">{error}</Alert>}
                {invitationCode ? (
                  <p className="text-secondary">{ROLE_NOTES.admin}</p>
                ) : (
                  <p className="text-secondary">
                    This creates your personal account and wallet. To act for a university, company or other institution,
                    sign in afterwards and apply for it, or accept its invitation, on the Organizations page.
                  </p>
                )}
                <TextField label="Full name" autoComplete="name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={200} required error={tried ? problems.displayName : null} />
                <TextField label="E-mail address" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} required error={tried ? problems.email : null} />
                <TextField label="Password" type="password" autoComplete="new-password" hint={`At least 15 characters, without your e-mail name or words like "password". A long phrase works well. ${password.length}/15`} value={password} onChange={(e) => setPassword(e.target.value)} required error={tried ? problems.password : null} />
                <div className="form-footer">
                  <Button type="submit" block loading={busy}>
                    Create account
                  </Button>
                </div>
              </form>
            )}
          </div>
        </div>
        <div className="text-center text-secondary mt-3">Already have an account? <Link className="text-decoration-underline" to="/login">Sign in</Link></div>
      </main>
    </div>
  );
};
