import React from "react";
import { IconArrowRight, IconBuildingBank, IconCheck, IconKey, IconQrcode, IconShieldCheck, IconUserCheck, IconUserSearch } from "@tabler/icons-react";
import { ButtonLink } from "../../components/ui/Button.tsx";
import { Grid } from "../../components/ui/PageHeader.tsx";
import { useAuth } from "../../context/AuthContext.ts";
import { roleHomePath } from "../../routes/navigation.ts";
import { TrustTriangle } from "../../components/ssi/TrustTriangle.tsx";

const ROLES = [
  { icon: <IconUserCheck size={22} aria-hidden="true" />, tone: "bg-primary-lt", title: "Holder", text: "Store credentials and decide what to share." },
  { icon: <IconBuildingBank size={22} aria-hidden="true" />, tone: "bg-indigo-lt", title: "Issuer", text: "Issue credentials and manage revocation." },
  { icon: <IconUserSearch size={22} aria-hidden="true" />, tone: "bg-teal-lt", title: "Verifier", text: "Request presentations and check each result." },
  { icon: <IconKey size={22} aria-hidden="true" />, tone: "bg-orange-lt", title: "Guardian", text: "Approve wallet recovery for people you trust." },
];

const LIFECYCLE = [
  { title: "Issue", protocol: "OpenID4VCI 1.0", detail: "The issuer signs a W3C VC 2.0 credential with eddsa-jcs-2022 and creates a short-lived pre-authorized offer." },
  { title: "Store", protocol: "Holder Wallet", detail: "The holder claims the offer with a wallet-bound holder proof and stores the signed credential in their wallet." },
  { title: "Request", protocol: "OpenID4VP · DCQL", detail: "The verifier creates a nonce-bound presentation request naming the credential type and fields it needs." },
  { title: "Consent", protocol: "Holder Control", detail: "The holder reviews who is asking, the stated purpose and every disclosed attribute before approving or declining." },
  { title: "Verify", protocol: "Direct Post", detail: "The wallet posts a signed presentation; the verifier checks the signature, issuer trust, revocation status and policy." },
] as const;

const PREVIEW_CHECKS = [
  { label: "Signature", value: "eddsa-jcs-2022" },
  { label: "Trust Registry", value: "Issuer active" },
  { label: "Status List", value: "Not revoked" },
] as const;

/** Sample credential with the checks a verifier runs. Illustrative only: no real data. */
const HeroPreview: React.FC = () => (
  <div className="ssi-hero-stage" role="img" aria-label="Illustrative sample: a University Affiliation credential and the checks a verifier runs">
    <div className="ssi-hero-pass" aria-hidden="true">
      <div className="d-flex align-items-start justify-content-between gap-3">
        <div className="min-w-0">
          <div className="ssi-hero-pass-kicker">Verifiable credential · sample</div>
          <div className="ssi-hero-pass-title">University Affiliation</div>
        </div>
        <span className="ssi-hero-pass-chip"><IconShieldCheck size={20} /></span>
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
        <span className="ssi-hero-qr"><IconQrcode size={30} stroke={1.6} /></span>
      </div>
    </div>
    <div className="ssi-hero-checks" aria-hidden="true">
      <div className="ssi-hero-checks-head"><span className="ssi-hero-checks-dot" /><span>Verification policy preview</span></div>
      <ul className="ssi-hero-checks-list">
        {PREVIEW_CHECKS.map((item) => (
          <li key={item.label} className="ssi-hero-check-row">
            <span className="ssi-hero-check-name"><span className="ssi-hero-check-icon"><IconCheck size={12} stroke={2.8} /></span>{item.label}</span>
            <span className="ssi-hero-check-val">{item.value}</span>
          </li>
        ))}
      </ul>
    </div>
  </div>
);

/** Five lifecycle stages; hovering, clicking or arrow keys show each stage's protocol and what happens. */
const LifecycleExplorer: React.FC = () => {
  const [active, setActive] = React.useState(0);
  const refs = React.useRef<Array<HTMLButtonElement | null>>([]);
  const current = LIFECYCLE[active];
  const move = (index: number) => {
    const next = (index + LIFECYCLE.length) % LIFECYCLE.length;
    setActive(next);
    refs.current[next]?.focus();
  };
  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "ArrowRight" || event.key === "ArrowDown") { event.preventDefault(); move(active + 1); }
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") { event.preventDefault(); move(active - 1); }
    else if (event.key === "Home") { event.preventDefault(); move(0); }
    else if (event.key === "End") { event.preventDefault(); move(LIFECYCLE.length - 1); }
  };
  return (
    <section className="card ssi-lifecycle-card" aria-labelledby="lifecycle-title">
      <div className="card-body p-4">
        <div className="d-flex flex-wrap align-items-center justify-content-between gap-2 mb-3">
          <h2 id="lifecycle-title" className="subheader mb-0">Credential lifecycle</h2>
          <span className="ssi-lifecycle-hint">Select a stage to inspect the flow</span>
        </div>
        <div className="ssi-lifecycle-track" role="tablist" aria-label="Credential lifecycle stages" onKeyDown={onKeyDown}>
          <div className="ssi-lifecycle-rail" aria-hidden="true">
            <div className="ssi-lifecycle-progress" style={{ width: `${(active / (LIFECYCLE.length - 1)) * 100}%` }} />
          </div>
          {LIFECYCLE.map((step, index) => (
            <button
              key={step.title}
              ref={(element) => { refs.current[index] = element; }}
              type="button"
              role="tab"
              id={`lifecycle-tab-${index}`}
              aria-selected={index === active}
              aria-controls="lifecycle-panel"
              tabIndex={index === active ? 0 : -1}
              className={["ssi-lifecycle-step", index === active ? "is-active" : "", index < active ? "is-complete" : ""].filter(Boolean).join(" ")}
              onClick={() => setActive(index)}
              onMouseEnter={() => setActive(index)}
            >
              <span className="ssi-lifecycle-num" aria-hidden="true">{index + 1}</span>
              <span className="ssi-lifecycle-label">{step.title}</span>
            </button>
          ))}
        </div>
        <div id="lifecycle-panel" className="ssi-lifecycle-detail mt-3" role="tabpanel" aria-labelledby={`lifecycle-tab-${active}`} aria-live="polite">
          <span className="ssi-lifecycle-badge">{current.protocol}</span>
          <p className="mb-0">{current.detail}</p>
        </div>
      </div>
    </section>
  );
};

export const LandingPage: React.FC = () => {
  const { user } = useAuth();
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
                  ? <ButtonLink to={roleHomePath(user.role, user.permissions)} icon={<IconArrowRight aria-hidden="true" />}>Open workspace</ButtonLink>
                  : <><ButtonLink to="/register" icon={<IconArrowRight aria-hidden="true" />}>Create account</ButtonLink><ButtonLink to="/login" variant="secondary">Sign in</ButtonLink></>}
                <ButtonLink to="/docs" variant="secondary">How it works</ButtonLink>
              </div>
            </div>
            <div className="col-lg-5"><HeroPreview /></div>
          </div>
        </div>
      </section>

      <div className="page-body ssi-band-body">
        <div className="container-xl">
          <div className="vstack gap-4">
            <Grid cols={4}>
              {ROLES.map((role) => (
                <article key={role.title} className="card">
                  <div className="card-body">
                    <span className={`avatar avatar-md ${role.tone} mb-3`} aria-hidden="true">{role.icon}</span>
                    <h2 className="card-title mb-1">{role.title}</h2>
                    <p className="text-secondary mb-0">{role.text}</p>
                  </div>
                </article>
              ))}
            </Grid>

            <section className="card ssi-triangle-card" aria-labelledby="triangle-heading">
              <div className="card-body p-4 p-lg-5">
                <div className="row g-4 align-items-center">
                  <div className="col-lg-5">
                    <div className="page-pretitle mb-2">How trust works</div>
                    <h2 id="triangle-heading" className="h1 mb-3">Three roles, one verifiable chain.</h2>
                    <ul className="list-unstyled vstack gap-3 mb-0">
                      <li className="d-flex gap-3"><span className="ssi-dot" />The issuer signs a credential with its key.</li>
                      <li className="d-flex gap-3"><span className="ssi-dot" />The holder keeps it and decides when to share.</li>
                      <li className="d-flex gap-3"><span className="ssi-dot" />The verifier checks the signature and the issuer in the Trust Registry.</li>
                    </ul>
                  </div>
                  <div className="col-lg-7"><TrustTriangle /></div>
                </div>
              </div>
            </section>

            <LifecycleExplorer />
          </div>
        </div>
      </div>
    </>
  );
};
