import React from "react";
import {
  IconArrowRight,
  IconBuildingBank,
  IconCheck,
  IconKey,
  IconQrcode,
  IconShieldCheck,
  IconUserCheck,
  IconUserSearch,
} from "@tabler/icons-react";
import { ButtonLink } from "../../components/ui/Button.tsx";
import { Grid } from "../../components/ui/PageHeader.tsx";
import { useAuth } from "../../context/AuthContext.ts";
import { roleHomePath } from "../../routes/navigation.ts";
import { TrustTriangle } from "../../components/ssi/TrustTriangle.tsx";

const ROLES = [
  {
    icon: <IconUserCheck size={22} aria-hidden="true" />,
    tone: "primary",
    title: "Holder",
    text: "Store credentials and decide what to share.",
    tags: ["Wallet", "Consent"],
  },
  {
    icon: <IconBuildingBank size={22} aria-hidden="true" />,
    tone: "indigo",
    title: "Issuer",
    text: "Issue credentials and manage revocation.",
    tags: ["OID4VCI", "Revocation"],
  },
  {
    icon: <IconUserSearch size={22} aria-hidden="true" />,
    tone: "teal",
    title: "Verifier",
    text: "Request presentations and check each result.",
    tags: ["OID4VP", "DCQL"],
  },
  {
    icon: <IconKey size={22} aria-hidden="true" />,
    tone: "orange",
    title: "Guardian",
    text: "Approve wallet recovery for people you trust.",
    tags: ["Quorum", "Timelock"],
  },
] as const;

const LIFECYCLE = [
  {
    title: "Issue",
    protocol: "OpenID4VCI 1.0",
    detail: "The issuer signs a W3C VC 2.0 credential with eddsa-jcs-2022 and creates a short-lived pre-authorized offer.",
  },
  {
    title: "Store",
    protocol: "Holder Wallet",
    detail: "The holder claims the offer with a wallet-bound holder proof and stores the signed credential in their wallet.",
  },
  {
    title: "Request",
    protocol: "OpenID4VP · DCQL",
    detail: "The verifier creates a nonce-bound presentation request specifying the required credential type and fields.",
  },
  {
    title: "Consent",
    protocol: "Holder Control",
    detail: "The holder reviews who is asking, the stated purpose, and every disclosed attribute before approving or declining.",
  },
  {
    title: "Verify",
    protocol: "Direct Post",
    detail: "The wallet posts a signed presentation; the verifier checks cryptography, issuer trust, revocation status, and policy.",
  },
] as const;

const PREVIEW_CHECKS = [
  { label: "Signature", value: "eddsa-jcs-2022" },
  { label: "Trust Registry", value: "Issuer active" },
  { label: "Status List", value: "Not revoked" },
] as const;

export const LandingPage: React.FC = () => {
  const { user } = useAuth();
  const [activeStep, setActiveStep] = React.useState(0);
  const currentStep = LIFECYCLE[activeStep];

  React.useEffect(() => { document.title = "Secure SSI Platform"; }, []);

  return (
    <>
      <section className="ssi-band ssi-hero" aria-labelledby="hero-title">
        <div className="ssi-band-art" aria-hidden="true" />
        <div className="container-xl">
          <div className="row align-items-center g-4 g-lg-5">
            <div className="col-lg-7">
              <div className="page-pretitle mb-3">Self-sovereign identity</div>
              <h1 id="hero-title" className="display-5 fw-bold mb-3">Verifiable credentials <span className="ssi-gradient-text">you can trust.</span></h1>
              <p className="lead fs-2 mb-4">Issue, hold and verify W3C credentials with OpenID4VCI and OpenID4VP.</p>
              <div className="btn-list">
                {user
                  ? <ButtonLink to={roleHomePath(user.role)} icon={<IconArrowRight aria-hidden="true" />}>Open workspace</ButtonLink>
                  : <ButtonLink to="/login" icon={<IconArrowRight aria-hidden="true" />}>Sign in</ButtonLink>}
                <ButtonLink to="/docs" variant="secondary">How it works</ButtonLink>
              </div>
            </div>

            <div className="col-lg-5">
              <div className="ssi-hero-stage" aria-label="Illustrative credential and verification preview">
                <div className="ssi-hero-pass">
                  <div className="d-flex align-items-start justify-content-between gap-3">
                    <div className="min-w-0">
                      <div className="ssi-hero-pass-kicker">Verifiable credential · sample</div>
                      <div className="ssi-hero-pass-title">University Affiliation</div>
                    </div>
                    <span className="ssi-hero-pass-chip" aria-hidden="true">
                      <IconShieldCheck size={20} />
                    </span>
                  </div>

                  <div className="ssi-hero-pass-issuer">
                    <span className="ssi-hero-pass-label">Issuer</span>
                    <span className="ssi-hero-pass-mono">did:web:issuer.example</span>
                  </div>

                  <div className="d-flex align-items-end justify-content-between gap-3 mt-auto">
                    <div className="d-flex flex-wrap gap-2">
                      <span className="ssi-hero-pill">W3C VC 2.0</span>
                      <span className="ssi-hero-pill">eddsa-jcs-2022</span>
                    </div>
                    <span className="ssi-hero-qr" aria-hidden="true">
                      <IconQrcode size={30} stroke={1.6} />
                    </span>
                  </div>
                </div>

                <div className="ssi-hero-checks">
                  <div className="ssi-hero-checks-head">
                    <span className="ssi-hero-checks-dot" aria-hidden="true" />
                    <span>Verification policy preview</span>
                  </div>
                  <ul className="ssi-hero-checks-list">
                    {PREVIEW_CHECKS.map((item) => (
                      <li key={item.label} className="ssi-hero-check-row">
                        <span className="ssi-hero-check-name">
                          <span className="ssi-hero-check-icon" aria-hidden="true"><IconCheck size={12} stroke={2.8} /></span>
                          {item.label}
                        </span>
                        <span className="ssi-hero-check-val">{item.value}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <div className="page-body ssi-band-body">
        <div className="container-xl">
          <div className="vstack gap-4">
            <Grid cols={4}>
              {ROLES.map((role) => (
                <article key={role.title} className={`card ssi-role-card ssi-role-${role.tone}`}>
                  <div className="card-body d-flex flex-column">
                    <span className="ssi-role-icon mb-3" aria-hidden="true">{role.icon}</span>
                    <h2 className="card-title mb-2">{role.title}</h2>
                    <p className="ssi-role-text mb-3">{role.text}</p>
                    <div className="ssi-role-tags mt-auto">
                      {role.tags.map((tag) => (
                        <span key={tag} className="ssi-role-tag">{tag}</span>
                      ))}
                    </div>
                  </div>
                </article>
              ))}
            </Grid>

            <section className="card ssi-triangle-card" aria-labelledby="triangle-heading">
              <div className="card-body p-4">
                <div className="row g-4 align-items-center">
                  <div className="col-lg-5">
                    <div className="page-pretitle mb-2">How trust works</div>
                    <h2 id="triangle-heading" className="h1 mb-3">Three roles, one verifiable chain.</h2>
                    <ol className="list-unstyled vstack gap-3 mb-0">
                      <li className="d-flex align-items-start gap-3">
                        <span className="ssi-chain-num" aria-hidden="true">1</span>
                        <span>The issuer signs a credential with its key.</span>
                      </li>
                      <li className="d-flex align-items-start gap-3">
                        <span className="ssi-chain-num" aria-hidden="true">2</span>
                        <span>The holder keeps it and decides when to share.</span>
                      </li>
                      <li className="d-flex align-items-start gap-3">
                        <span className="ssi-chain-num" aria-hidden="true">3</span>
                        <span>The verifier checks the signature and the issuer in the Trust Registry.</span>
                      </li>
                    </ol>
                  </div>
                  <div className="col-lg-7"><TrustTriangle /></div>
                </div>
              </div>
            </section>

            <section className="card ssi-lifecycle-card" aria-labelledby="lifecycle-title">
              <div className="card-body p-4">
                <div className="d-flex flex-wrap align-items-center justify-content-between gap-2 mb-3">
                  <h2 id="lifecycle-title" className="subheader mb-0">Credential lifecycle</h2>
                  <span className="ssi-lifecycle-hint">Select a stage to inspect the flow</span>
                </div>

                <div className="ssi-lifecycle-track" role="tablist" aria-label="Credential lifecycle stages">
                  <div className="ssi-lifecycle-rail" aria-hidden="true">
                    <div
                      className="ssi-lifecycle-progress"
                      style={{ width: `${(activeStep / (LIFECYCLE.length - 1)) * 100}%` }}
                    />
                  </div>
                  {LIFECYCLE.map((step, index) => {
                    const isActive = index === activeStep;
                    const isCompleted = index < activeStep;
                    return (
                      <button
                        key={step.title}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        className={[
                          "ssi-lifecycle-step",
                          isActive ? "is-active" : "",
                          isCompleted ? "is-complete" : "",
                        ].filter(Boolean).join(" ")}
                        onClick={() => setActiveStep(index)}
                        onMouseEnter={() => setActiveStep(index)}
                      >
                        <span className="ssi-lifecycle-num" aria-hidden="true">{index + 1}</span>
                        <span className="ssi-lifecycle-label">{step.title}</span>
                      </button>
                    );
                  })}
                </div>

                <div className="ssi-lifecycle-detail mt-3" role="tabpanel" aria-live="polite">
                  <span className="ssi-lifecycle-badge">{currentStep.protocol}</span>
                  <p className="mb-0">{currentStep.detail}</p>
                </div>
              </div>
            </section>
          </div>
        </div>
      </div>
    </>
  );
};
