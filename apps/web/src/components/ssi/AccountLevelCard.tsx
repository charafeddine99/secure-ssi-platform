import React from "react";
import { fetchAccountLevel, type AccountLevel } from "../../api/accountLevel.ts";
import { Card } from "../ui/Card.tsx";
import { Badge } from "../ui/StatusBadge.tsx";

const EMAIL: Record<AccountLevel["emailStatus"], string> = {
  CONFIRMED: "Confirmed (mailbox control only, not an identity check)",
  PENDING: "Waiting for the code from the e-mail",
  NO_EVIDENCE: "No confirmation on record",
};

const Row: React.FC<{ done: boolean; children: React.ReactNode }> = ({ done, children }) => (
  <li className="list-group-item d-flex justify-content-between align-items-center">
    <span>{children}</span>
    <Badge tone={done ? "success" : "neutral"}>{done ? "Yes" : "No"}</Badge>
  </li>
);

/** What protects this account now, and what the next level needs. */
export const AccountLevelCard: React.FC = () => {
  const [level, setLevel] = React.useState<AccountLevel | null>(null);

  React.useEffect(() => {
    let active = true;
    fetchAccountLevel().then((value) => { if (active) setLevel(value); }).catch(() => undefined);
    return () => { active = false; };
  }, []);

  if (!level) return null;
  return (
    <Card title={`Account level ${level.level}: ${level.label}`} subtitle={level.note}>
      <ul className="list-group list-group-flush mb-2" aria-label="What protects this account">
        <li className="list-group-item d-flex justify-content-between align-items-center">
          <span>E-mail address</span>
          <span className="text-secondary small">{EMAIL[level.emailStatus]}</span>
        </li>
        <Row done={level.passkey}>Passkey (recommended, resists phishing)</Row>
        <Row done={level.authenticatorApp}>Authenticator app (alternative)</Row>
        <Row done={level.identityChecked}>Identity checked against an official source (not available yet)</Row>
      </ul>
    </Card>
  );
};
