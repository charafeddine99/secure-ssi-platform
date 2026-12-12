import React from "react";
import { Link } from "react-router-dom";
import { Alert } from "../../components/ui/Alert.tsx";
import { ThemeCorner } from "../../theme/ThemeCorner.tsx";

export type LegalDocumentKind = "privacy-notice" | "terms-of-use";

// Placeholder outlines only. They are not legal texts and must be replaced after legal review; the server
// marks both documents PLACEHOLDER until then.
const DOCUMENTS: Record<LegalDocumentKind, { title: string; sections: Array<[string, string]> }> = {
  "privacy-notice": {
    title: "Privacy notice (KVKK aydınlatma metni) — draft",
    sections: [
      ["Data controller", "To be completed: the legal entity responsible for this platform and how to contact it."],
      ["Data processed at sign-up", "Your name as you typed it, your e-mail address, a hash of your password, the time of sign-up and security records such as sign-in events."],
      ["Purposes and legal grounds", "To be completed after legal review: running your account and wallet, keeping it secure, and meeting legal obligations."],
      ["Recipients and transfers", "To be completed after legal review."],
      ["Retention", "To be completed after legal review. Accounts that never confirm their e-mail address are deleted after 7 days."],
      ["Your rights", "To be completed after legal review: the rights under Article 11 of KVKK and how to use them."],
    ],
  },
  "terms-of-use": {
    title: "Terms of use — draft",
    sections: [
      ["The service", "To be completed: what the platform offers holders and what it does not."],
      ["Your account", "To be completed: keeping your password and passkeys safe and telling us about misuse."],
      ["Credentials", "To be completed: credentials are issued and vouched for by the organizations that issue them, not by the platform."],
      ["Changes and termination", "To be completed after legal review."],
    ],
  },
};

export const LegalDocumentPage: React.FC<{ kind: LegalDocumentKind }> = ({ kind }) => {
  const document_ = DOCUMENTS[kind];
  React.useEffect(() => { document.title = `${document_.title} · Secure SSI Platform`; }, [document_.title]);
  return (
    <div className="page page-center">
      <ThemeCorner />
      <main id="main" tabIndex={-1} className="container container-tight py-4">
        <div className="card card-md">
          <div className="card-body">
            <h1 className="h2 mb-3">{document_.title}</h1>
            <Alert tone="warning" title="Draft, not a legal document" className="mb-3">
              This text is a placeholder until it has been reviewed and approved by legal counsel. It does not yet
              state the platform's obligations or your rights in full.
            </Alert>
            {document_.sections.map(([heading, text]) => (
              <section key={heading} className="mb-3">
                <h2 className="h4">{heading}</h2>
                <p className="text-secondary mb-0">{text}</p>
              </section>
            ))}
            <Link className="btn btn-outline-secondary w-100" to="/register">Back to sign-up</Link>
          </div>
        </div>
      </main>
    </div>
  );
};
