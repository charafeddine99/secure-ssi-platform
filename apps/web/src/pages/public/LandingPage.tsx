import React from "react";
import {
  IconArrowRight, IconBuildingBank, IconCertificate, IconFingerprint, IconKey, IconLock,
  IconShieldCheck, IconUserCheck, IconUserSearch,
} from "@tabler/icons-react";
import { ButtonLink } from "../../components/ui/Button.tsx";
import { useAuth } from "../../context/AuthContext.ts";
import { roleHomePath } from "../../routes/navigation.ts";
import { TrustTriangle } from "../../components/ssi/TrustTriangle.tsx";

const STANDARDS = ["W3C Verifiable Credentials 2.0", "OpenID4VCI", "OpenID4VP", "Data Integrity eddsa-jcs-2022", "Bitstring Status List"];

const ROLES = [
  { icon: <IconUserCheck size={20} aria-hidden="true" />, title: "Holder", text: "Keep credentials in a wallet and decide, claim by claim, what each verifier may see." },
  { icon: <IconBuildingBank size={20} aria-hidden="true" />, title: "Issuer", text: "Sign credentials from approved templates and revoke them through a public status list." },
  { icon: <IconUserSearch size={20} aria-hidden="true" />, title: "Verifier", text: "Request a presentation and see every check — signature, issuer, status, expiry — on its own." },
  { icon: <IconKey size={20} aria-hidden="true" />, title: "Guardian", text: "Approve wallet recovery for people you trust, with a waiting period and a full audit trail." },
];

const ASSURANCES = [
  { icon: <IconLock size={20} aria-hidden="true" />, title: "Keys never reach the browser", text: "Signing keys stay server-side or in a KMS; sessions use first-party cookies." },
  { icon: <IconFingerprint size={20} aria-hidden="true" />, title: "Passkeys and step-up", text: "Sensitive actions ask for a fresh passkey or one-time code before they run." },
  { icon: <IconShieldCheck size={20} aria-hidden="true" />, title: "Tamper-evident audit", text: "Every security event is chained and can be anchored, so changes to history show." },
  { icon: <IconCertificate size={20} aria-hidden="true" />, title: "Trust registry", text: "Verifiers accept only issuers the registry lists for that credential type." },
];

const LIFECYCLE = [
  { title: "Issue", text: "Issuer signs" },
  { title: "Store", text: "Holder accepts" },
  { title: "Request", text: "Verifier asks" },
  { title: "Consent", text: "Holder chooses" },
  { title: "Verify", text: "Checks shown" },
];

export const LandingPage: React.FC = () => {
  const { user } = useAuth();
  React.useEffect(() => { document.title = "Secure SSI Platform"; }, []);
  const primary = user
    ? <ButtonLink to={roleHomePath(user.role, user.permissions)} icon={<IconArrowRight aria-hidden="true" />}>Open workspace</ButtonLink>
    : <ButtonLink to="/register" icon={<IconArrowRight aria-hidden="true" />}>Get started</ButtonLink>;

  return (
    <>
      <section className="pm-hero" aria-labelledby="hero-title">
        <div className="container-xl">
          <span className="pm-eyebrow"><span className="pm-eyebrow-tag">New</span>Passkeys, guardian recovery and step-up checks</span>
          <h1 id="hero-title" className="pm-hero-title">Identity people own. <em>Proof anyone can check.</em></h1>
          <p className="pm-hero-lead">Issue, hold and verify W3C credentials over OpenID4VCI and OpenID4VP — with consent on every share and every check made visible.</p>
          <div className="btn-list justify-content-center">
            {primary}
            {!user && <ButtonLink to="/login" variant="secondary">Sign in</ButtonLink>}
            <ButtonLink to="/docs" variant="secondary">How it works</ButtonLink>
          </div>
          <div className="pm-standards" aria-label="Standards">
            {STANDARDS.map((item) => <span key={item}><IconShieldCheck size={15} aria-hidden="true" />{item}</span>)}
          </div>
        </div>
      </section>

      <section className="pm-section" aria-labelledby="roles-title">
        <div className="container-xl">
          <div className="pm-section-head">
            <div className="page-pretitle">One platform, four roles</div>
            <h2 id="roles-title" className="pm-section-title">Every party gets a workspace built for its job.</h2>
          </div>
          <div className="row row-cards">
            {ROLES.map((role) => (
              <div key={role.title} className="col-md-6 col-lg-3">
                <article className="card pm-feature">
                  <span className="pm-feature-icon">{role.icon}</span>
                  <h3>{role.title}</h3>
                  <p>{role.text}</p>
                </article>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="pm-section" aria-labelledby="triangle-heading">
        <div className="container-xl">
          <div className="card ssi-triangle-card">
            <div className="card-body p-4 p-lg-5">
              <div className="row g-5 align-items-center">
                <div className="col-lg-5">
                  <div className="page-pretitle">How trust works</div>
                  <h2 id="triangle-heading" className="pm-section-title">Three roles, one verifiable chain.</h2>
                  <ul className="list-unstyled vstack gap-3 mb-0 text-secondary">
                    <li className="d-flex gap-3"><span className="ssi-dot" />The issuer signs a credential with its key.</li>
                    <li className="d-flex gap-3"><span className="ssi-dot" />The holder keeps it and decides when to share.</li>
                    <li className="d-flex gap-3"><span className="ssi-dot" />The verifier checks the signature and the issuer in the Trust Registry.</li>
                  </ul>
                </div>
                <div className="col-lg-7"><TrustTriangle /></div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="pm-section" aria-labelledby="lifecycle-title">
        <div className="container-xl">
          <div className="pm-section-head">
            <div className="page-pretitle">Credential lifecycle</div>
            <h2 id="lifecycle-title" className="pm-section-title">From signature to verified result.</h2>
          </div>
          <ol className="pm-steps">
            {LIFECYCLE.map((step) => <li key={step.title}>{step.title}<span>{step.text}</span></li>)}
          </ol>
        </div>
      </section>

      <section className="pm-section" aria-labelledby="security-title">
        <div className="container-xl">
          <div className="pm-section-head">
            <div className="page-pretitle">Security by default</div>
            <h2 id="security-title" className="pm-section-title">Built for credentials that matter.</h2>
          </div>
          <div className="row row-cards">
            {ASSURANCES.map((item) => (
              <div key={item.title} className="col-md-6 col-lg-3">
                <article className="card pm-feature">
                  <span className="pm-feature-icon">{item.icon}</span>
                  <h3>{item.title}</h3>
                  <p>{item.text}</p>
                </article>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="pm-section pt-0" aria-labelledby="cta-title">
        <div className="container-xl">
          <div className="pm-cta">
            <h2 id="cta-title" className="pm-section-title">Create your wallet.</h2>
            <p className="text-secondary mb-4">Create an account, add a passkey and receive your first credential.</p>
            <div className="btn-list justify-content-center">
              {primary}
              <ButtonLink to="/ecosystem" variant="secondary">See trusted issuers</ButtonLink>
            </div>
          </div>
        </div>
      </section>
    </>
  );
};
