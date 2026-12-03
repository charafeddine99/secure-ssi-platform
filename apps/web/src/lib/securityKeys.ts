import type { SecurityKeySummary } from "../api/stepUp.ts";

export const KEY_KIND_LABEL: Record<SecurityKeySummary["kind"], string> = {
  synced_passkey: "Synced passkey",
  device_passkey: "Device passkey",
  security_key: "Security key",
  authenticator: "Authenticator",
};

/** Whether removing one key would leave the account without a second factor (the server checks this too). */
export function isLastFactor(keyCount: number, totpEnrolled: boolean): boolean {
  return keyCount + (totpEnrolled ? 1 : 0) <= 1;
}
