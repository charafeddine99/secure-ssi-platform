import React from "react";
import {
  AUTHORIZATION_BASES,
  LEGAL_BASES,
  requestCapability,
  type AuthorizationBasis,
  type CapabilityRequest,
  type LegalBasis,
} from "../../api/organizations.ts";
import { Button } from "../ui/Button.tsx";
import { SelectField, TextAreaField, TextField } from "../ui/Field.tsx";

const list = (text: string, split: RegExp = /,/) => text.split(split).map((s) => s.trim()).filter(Boolean);

/**
 * Asks trust review for an issuer or verifier capability (STEP 4). An issuer names, per credential type, why
 * it may issue it and where that can be checked; a verifier gives its data protection statement. The server
 * checks every field again and refuses a request without them.
 */
export const CapabilityRequestForm: React.FC<{ orgId: string; run: (operation: () => Promise<unknown>, after?: () => void) => Promise<void>; onRequested: () => void }> = ({ orgId, run, onRequested }) => {
  const [type, setType] = React.useState<"ISSUER" | "VERIFIER">("ISSUER");
  const [types, setTypes] = React.useState("");
  const [purpose, setPurpose] = React.useState("");
  const [issuerDid, setIssuerDid] = React.useState("");
  const [auth, setAuth] = React.useState<Record<string, { basis: AuthorizationBasis; reference: string }>>({});
  const [clientId, setClientId] = React.useState("");
  const [claims, setClaims] = React.useState("");
  const [redirects, setRedirects] = React.useState("");
  const [dp, setDp] = React.useState({ legalBasis: "CONSENT" as LegalBasis, retentionDays: "30", privacyPolicyUrl: "", controllerContact: "", scope: "" });

  const credentialTypes = Array.from(new Set(list(types)));
  const authFor = (kind: string) => auth[kind] ?? { basis: "ACCREDITATION" as AuthorizationBasis, reference: "" };
  const retention = Number(dp.retentionDays);
  const issuerReady = /^did:web:\S+$/.test(issuerDid.trim()) && credentialTypes.every((kind) => authFor(kind).reference.trim().length >= 3);
  const verifierReady = Boolean(clientId.trim() && list(claims).length && list(redirects, /\s+/).length) && Number.isInteger(retention) && retention >= 0 && retention <= 3650
    && /^https:\/\/\S+$/.test(dp.privacyPolicyUrl.trim()) && dp.controllerContact.trim().length >= 3 && dp.scope.trim().length >= 10;
  const ready = credentialTypes.length > 0 && purpose.trim().length >= 2 && (type === "ISSUER" ? issuerReady : verifierReady);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const request: CapabilityRequest = type === "ISSUER"
      ? { type, credentialTypes, purpose, issuerDid: issuerDid.trim(), authorizations: credentialTypes.map((kind) => ({ credentialType: kind, basis: authFor(kind).basis, reference: authFor(kind).reference.trim() })) }
      : { type, credentialTypes, purpose, clientId: clientId.trim(), redirectUris: list(redirects, /\s+/), requestedClaims: list(claims),
          dataProtection: { legalBasis: dp.legalBasis, retentionDays: retention, privacyPolicyUrl: dp.privacyPolicyUrl.trim(), controllerContact: dp.controllerContact.trim(), scope: dp.scope.trim() } };
    void run(() => requestCapability(orgId, request), onRequested);
  };

  return (
    <form onSubmit={submit} noValidate aria-label="Request a capability">
      <SelectField label="Capability" value={type} onChange={(e) => setType(e.target.value as "ISSUER" | "VERIFIER")}>
        <option value="ISSUER">Issuer</option>
        <option value="VERIFIER">Verifier</option>
      </SelectField>
      <TextField label="Credential types (comma separated)" value={types} onChange={(e) => setTypes(e.target.value)} required />
      <TextAreaField label="Purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} maxLength={500} required />
      {type === "ISSUER" && (
        <>
          <TextField label="Issuer identifier (did:web)" hint="The organization's own did:web, for example did:web:university.example. The legal approval and the signing key are checked separately." value={issuerDid} onChange={(e) => setIssuerDid(e.target.value)} required />
          {credentialTypes.length > 0 && (
            <fieldset className="mb-3">
              <legend className="form-label">Why you may issue each type</legend>
              <p className="form-hint mt-0">Existing as an organization is not enough. Name the accreditation, legal mandate, licence or own records behind each type, with a reference a reviewer can check.</p>
              {credentialTypes.map((kind) => (
                <div key={kind} className="row g-2">
                  <div className="col-md-4">
                    <SelectField label={`${kind}: basis`} value={authFor(kind).basis} onChange={(e) => setAuth({ ...auth, [kind]: { ...authFor(kind), basis: e.target.value as AuthorizationBasis } })}>
                      {AUTHORIZATION_BASES.map((basis) => <option key={basis.value} value={basis.value}>{basis.label}</option>)}
                    </SelectField>
                  </div>
                  <div className="col-md-8">
                    <TextField label={`${kind}: reference`} hint="For example an accreditation number, a law article or a register entry." value={authFor(kind).reference} onChange={(e) => setAuth({ ...auth, [kind]: { ...authFor(kind), reference: e.target.value } })} maxLength={300} required />
                  </div>
                </div>
              ))}
            </fieldset>
          )}
        </>
      )}
      {type === "VERIFIER" && (
        <>
          <TextField label="Client identifier" value={clientId} onChange={(e) => setClientId(e.target.value)} required />
          <TextField label="Claims you will ask for (comma separated)" hint="Only these credential fields can be requested from holders. Ask for as few as the purpose needs." value={claims} onChange={(e) => setClaims(e.target.value)} required />
          <TextAreaField label="Exact redirect URIs (one per line)" hint="Exact HTTPS URIs; no wildcards or fragments." value={redirects} onChange={(e) => setRedirects(e.target.value)} required />
          <fieldset className="mb-3">
            <legend className="form-label">Data protection</legend>
            <SelectField label="Legal basis for asking holders for data" value={dp.legalBasis} onChange={(e) => setDp({ ...dp, legalBasis: e.target.value as LegalBasis })}>
              {LEGAL_BASES.map((basis) => <option key={basis.value} value={basis.value}>{basis.label}</option>)}
            </SelectField>
            <TextField label="Days you keep what you receive" type="number" min={0} max={3650} value={dp.retentionDays} onChange={(e) => setDp({ ...dp, retentionDays: e.target.value })} required />
            <TextField label="Privacy policy (HTTPS address)" value={dp.privacyPolicyUrl} onChange={(e) => setDp({ ...dp, privacyPolicyUrl: e.target.value })} maxLength={500} required />
            <TextField label="Contact for data protection questions" value={dp.controllerContact} onChange={(e) => setDp({ ...dp, controllerContact: e.target.value })} maxLength={300} required />
            <TextAreaField label="Scope you act in" hint="Which processes, sites or services these checks are used for." value={dp.scope} onChange={(e) => setDp({ ...dp, scope: e.target.value })} maxLength={1000} required />
          </fieldset>
        </>
      )}
      <Button type="submit" size="sm" variant="secondary" disabled={!ready}>Request capability</Button>
    </form>
  );
};
