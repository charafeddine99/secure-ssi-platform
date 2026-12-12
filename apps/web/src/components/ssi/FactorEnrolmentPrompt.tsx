import React from "react";
import { IconKey } from "@tabler/icons-react";
import { fetchMfaStatus, fetchSecurityKeyStatus } from "../../api/stepUp.ts";
import { Alert } from "../ui/Alert.tsx";
import { ButtonLink } from "../ui/Button.tsx";

/**
 * Shown on the wallet until the account has a second factor. A passkey is recommended: it resists phishing.
 * An authenticator app is the alternative. Sensitive wallet actions ask for one of them each time.
 */
export const FactorEnrolmentPrompt: React.FC = () => {
  const [missing, setMissing] = React.useState(false);

  React.useEffect(() => {
    let active = true;
    Promise.all([fetchMfaStatus(), fetchSecurityKeyStatus()])
      .then(([totp, keys]) => { if (active) setMissing(!totp.enrolled && !keys.enrolled); })
      .catch(() => { if (active) setMissing(false); });
    return () => { active = false; };
  }, []);

  if (!missing) return null;
  return (
    <Alert tone="warning" live="polite" title="Protect your wallet with a passkey" className="mb-3">
      <p className="mb-2">
        Key changes and wallet backups ask for a fresh check each time. Add a passkey (recommended: it resists
        phishing) or, as an alternative, an authenticator app.
      </p>
      <ButtonLink to="/account/security" icon={<IconKey aria-hidden="true" />}>Add a passkey</ButtonLink>
    </Alert>
  );
};
