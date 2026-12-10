import React from "react";
import type { IssuerReadiness } from "../../api/organizations.ts";
import { Badge } from "../ui/StatusBadge.tsx";

const LABEL: Record<string, string> = {
  LEGAL_APPROVAL: "Legal approval (trust review)",
  DID_WEB_IDENTIFIER: "did:web identifier",
  SIGNING_KEY: "Signing key in platform key management",
  CREDENTIAL_PROFILES: "Published credential profiles",
  STATUS_LIST: "Revocation status list",
};

/**
 * Issuer readiness (TASK 17): the legal approval and the technical set-up are listed apart. The server decides
 * every item; the signing-key line only says whether key management serves a key, never anything about the key.
 */
export const IssuerReadinessList: React.FC<{ readiness: IssuerReadiness }> = ({ readiness }) => (
  <div className="small mt-1">
    <div className="mb-1">
      <Badge tone={readiness.ready ? "success" : "warning"}>{readiness.ready ? "Ready to issue" : "Not ready to issue"}</Badge>
    </div>
    <ul className="list-unstyled mb-0" aria-label="Issuer readiness checks">
      {readiness.checks.map((item) => (
        <li key={item.check}>
          <span aria-hidden="true">{item.passed ? "✓" : "✗"}</span>{" "}
          <span className="visually-hidden">{item.passed ? "Passed:" : "Not passed:"}</span>
          {LABEL[item.check] ?? item.check}
          <span className="text-secondary"> ({item.kind === "LEGAL" ? "legal" : "technical"}) · {item.detail}</span>
        </li>
      ))}
    </ul>
  </div>
);
