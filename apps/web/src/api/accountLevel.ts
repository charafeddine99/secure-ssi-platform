import { apiRequest, assertShape } from "../lib/http.ts";

/**
 * The platform's internal account level (identity-service app/domain/account_levels.py). These are working
 * labels of this platform, not NIST IAL/AAL or eIDAS levels; the server says so in `note`.
 */
export interface AccountLevel {
  level: 0 | 1 | 2 | 3;
  label: string;
  emailStatus: "CONFIRMED" | "PENDING" | "NO_EVIDENCE";
  passkey: boolean;
  authenticatorApp: boolean;
  identityChecked: boolean;
  note: string;
}

export async function fetchAccountLevel(): Promise<AccountLevel> {
  const body = await apiRequest<AccountLevel>("/api/v1/identity/auth/account-level");
  assertShape(body && typeof body.level === "number" && typeof body.label === "string" && typeof body.note === "string", "account level");
  return body;
}
