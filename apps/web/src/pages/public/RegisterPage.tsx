import React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { registerAccount, type RegistrationRole } from "../../api/registration.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError } from "../../lib/http.ts";
import {
  NAME_MAX,
  PASSWORD_MAX,
  PASSWORD_MIN,
  characterCount,
  confirmationProblem,
  emailProblem,
  nameProblem,
  passwordProblem,
  passwordStrength,
  type PasswordStrength,
} from "../../lib/signupRules.ts";

const STRENGTH: Record<PasswordStrength, { label: string; tone: string; width: number }> = {
  "too-short": { label: "Too short", tone: "bg-danger", width: 25 },
  refused: { label: "Not accepted", tone: "bg-danger", width: 25 },
  acceptable: { label: "Long enough", tone: "bg-warning", width: 60 },
  strong: { label: "Long", tone: "bg-success", width: 100 },
};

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
  const [confirmation, setConfirmation] = React.useState("");
  const [showPassword, setShowPassword] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [done, setDone] = React.useState<string | null>(null);
  // Problems are shown after the first submit attempt, so the button always answers instead of staying grey.
  const [tried, setTried] = React.useState(false);
  // The same rules as the server (lib/signupRules.ts); the server checks again.
  const problems = {
    displayName: nameProblem(displayName),
    email: emailProblem(email),
    password: passwordProblem(password, email),
    confirmation: confirmationProblem(password, confirmation),
  };
  const invalid = Object.values(problems).some(Boolean);
  const strength = STRENGTH[passwordStrength(password, email)];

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
      setConfirmation("");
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
                <TextField label="Name" autoComplete="name" hint="The name your account shows. It is not checked against any register." value={displayName} onChange={(e) => setDisplayName(e.target.value)} maxLength={NAME_MAX * 2} required error={tried ? problems.displayName : null} />
                <TextField label="E-mail address" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} required error={tried ? problems.email : null} />
                <TextField
                  label="Password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="new-password"
                  hint={`At least ${PASSWORD_MIN} characters. Spaces and any letters are allowed, and no symbols or digits are required: a long phrase works well. Avoid your e-mail name and words like "password". ${characterCount(password)}/${PASSWORD_MIN}`}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  maxLength={PASSWORD_MAX}
                  required
                  error={tried ? problems.password : null}
                />
                {password && (
                  <div className="mb-3" aria-live="polite">
                    <div className="progress progress-sm" role="presentation">
                      <div className={`progress-bar ${strength.tone}`} style={{ width: `${strength.width}%` }} />
                    </div>
                    <small className="text-secondary">Length: {strength.label}</small>
                  </div>
                )}
                <TextField
                  label="Repeat the password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="new-password"
                  value={confirmation}
                  onChange={(e) => setConfirmation(e.target.value)}
                  maxLength={PASSWORD_MAX}
                  required
                  error={tried ? problems.confirmation : null}
                />
                <label className="form-check mb-3">
                  <input className="form-check-input" type="checkbox" checked={showPassword} onChange={(e) => setShowPassword(e.target.checked)} />
                  <span className="form-check-label">Show the password</span>
                </label>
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
