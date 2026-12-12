import React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getEmailVerificationPolicy } from "../../api/emailVerification.ts";
import { getSignUpChallenge, getSignUpDocuments, registerAccount, type RegistrationRole, type SignUpDocument } from "../../api/registration.ts";
import { BrandMark } from "../../components/ssi/BrandMark.tsx";
import { Alert } from "../../components/ui/Alert.tsx";
import { Button } from "../../components/ui/Button.tsx";
import { TextField } from "../../components/ui/Field.tsx";
import { describeError } from "../../lib/http.ts";
import { solveProofOfWork } from "../../lib/proofOfWork.ts";
import { ThemeCorner } from "../../theme/ThemeCorner.tsx";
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
  // The KVKK notice is read (acknowledged), the terms are accepted: two separate boxes, two separate records.
  const [noticeRead, setNoticeRead] = React.useState(false);
  const [termsAccepted, setTermsAccepted] = React.useState(false);
  const [documents, setDocuments] = React.useState<SignUpDocument[] | null>(null);
  const [documentsError, setDocumentsError] = React.useState<string | null>(null);
  const [mustConfirm, setMustConfirm] = React.useState(false);
  const [registeredEmail, setRegisteredEmail] = React.useState("");
  const [checking, setChecking] = React.useState(false);
  // Honeypot: hidden from people and assistive technology; form-filling scripts tend to fill it in.
  const [website, setWebsite] = React.useState("");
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
    notice: role === "holder" && !noticeRead ? "Confirm that you have read the privacy notice." : null,
    terms: role === "holder" && !termsAccepted ? "Accept the terms of use to create an account." : null,
  };
  const invalid = Object.values(problems).some(Boolean);
  const strength = STRENGTH[passwordStrength(password, email)];

  React.useEffect(() => { document.title = "Create account · Secure SSI Platform"; }, []);
  React.useEffect(() => {
    if (role !== "holder") return;
    getSignUpDocuments().then(setDocuments).catch((cause: unknown) => setDocumentsError(describeError(cause)));
  }, [role]);
  React.useEffect(() => {
    getEmailVerificationPolicy().then((policy) => setMustConfirm(policy.required)).catch(() => setMustConfirm(false));
  }, []);
  const versionOf = (kind: SignUpDocument["kind"]) => documents?.find((item) => item.kind === kind)?.version;
  const drafts = documents?.some((item) => item.status === "PLACEHOLDER") ?? false;

  const onSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setTried(true);
    setError(null);
    if (invalid) return;
    if (role === "holder" && !documents) {
      setError(documentsError ?? "The privacy notice and terms could not be loaded. Reload the page.");
      return;
    }
    setBusy(true);
    try {
      let proofOfWork: string | undefined;
      if (role === "holder") {
        // A fresh challenge each time, solved here: a second or two of work, checked once by the server.
        setChecking(true);
        const challenge = await getSignUpChallenge();
        proofOfWork = challenge.required ? await solveProofOfWork(challenge) : undefined;
        setChecking(false);
      }
      setDone(await registerAccount({
        email: email.trim(),
        displayName: displayName.trim(),
        password,
        role,
        ...(role === "admin" ? { invitationCode } : {}),
        ...(role === "holder" ? {
          privacyNoticeVersion: versionOf("privacy-notice"),
          termsVersion: versionOf("terms-of-use"),
          acceptedTerms: termsAccepted,
          proofOfWork,
          ...(website ? { website } : {}),
        } : {}),
      }));
      setRegisteredEmail(email.trim());
      setPassword("");
      setConfirmation("");
    } catch (cause) {
      // Keep what was typed, so a refused password can be changed instead of typed again from scratch.
      setError(describeError(cause));
    } finally {
      setChecking(false);
      setBusy(false);
    }
  };

  return (
    <div className="page page-center">
      <ThemeCorner />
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
                {mustConfirm ? (
                  <>
                    <Link className="btn btn-primary w-100" to="/verify-email" state={{ email: registeredEmail }}>Enter the code from the e-mail</Link>
                    <Link className="btn btn-link w-100 mt-2" to="/login">Go to sign in</Link>
                  </>
                ) : (
                  <Link className="btn btn-primary w-100" to="/login">Go to sign in</Link>
                )}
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
                {role === "holder" && (
                  <fieldset className="mb-3">
                    <legend className="form-label">Privacy notice and terms</legend>
                    {drafts && <p className="text-warning small mb-2">Both texts are drafts awaiting legal review.</p>}
                    <label className="form-check">
                      <input className={`form-check-input${tried && problems.notice ? " is-invalid" : ""}`} type="checkbox" checked={noticeRead} onChange={(e) => setNoticeRead(e.target.checked)} />
                      <span className="form-check-label">
                        I have read the <Link to="/legal/privacy-notice" target="_blank" rel="noopener">privacy notice (KVKK aydınlatma metni)</Link>.
                      </span>
                      {tried && problems.notice && <div className="invalid-feedback d-block">{problems.notice}</div>}
                    </label>
                    <label className="form-check">
                      <input className={`form-check-input${tried && problems.terms ? " is-invalid" : ""}`} type="checkbox" checked={termsAccepted} onChange={(e) => setTermsAccepted(e.target.checked)} />
                      <span className="form-check-label">
                        I accept the <Link to="/legal/terms-of-use" target="_blank" rel="noopener">terms of use</Link>.
                      </span>
                      {tried && problems.terms && <div className="invalid-feedback d-block">{problems.terms}</div>}
                    </label>
                    <small className="form-hint">Sign-up asks for no consent to marketing or to other uses of your data.</small>
                  </fieldset>
                )}
                <div style={{ position: "absolute", left: "-10000px", width: 1, height: 1, overflow: "hidden" }} aria-hidden="true">
                  <label htmlFor="register-website">Website</label>
                  <input id="register-website" name="website" type="text" tabIndex={-1} autoComplete="off" value={website} onChange={(e) => setWebsite(e.target.value)} />
                </div>
                {checking && <p className="text-secondary small" role="status">Running a short automatic check against automated sign-ups…</p>}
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
