/**
 * Face check for guardian recovery (biometric-service, through the gateway).
 *
 * The server is the only judge: it detects the face, checks the movement challenge and compares the face
 * with the enrolled template. The browser only captures frames. Nothing here reports success unless the
 * server answered with it.
 */
import { apiRequest, assertShape, isApiError } from "../lib/http.ts";
import { stepUpHeaders } from "./stepUp.ts";

const BASE = "/api/v1/biometric";

/** Step-up action the server spends before enrolling a face. */
export const BIOMETRIC_ENROLL_ACTION = "biometric.enroll";

export type Pose = "CENTRE" | "TURN_LEFT" | "TURN_RIGHT" | "LOOK_UP" | "LOOK_DOWN";
export const POSES: readonly Pose[] = ["CENTRE", "TURN_LEFT", "TURN_RIGHT", "LOOK_UP", "LOOK_DOWN"];

export type FaceOutcome = "ENROLLED" | "MATCH" | "NO_MATCH" | "LIVENESS_FAILED";

export interface BiometricStatus {
  enrolled: boolean;
  enrolledAt: string | null;
  consentVersion: string | null;
  currentConsentVersion: string;
  modelId: string;
}

/** Why the face check is not offered; the rest of recovery works without it. */
export type Availability =
  | { available: true; status: BiometricStatus }
  | { available: false; reason: "NOT_OFFERED" | "DISABLED" | "MODELS_UNAVAILABLE" | "STORE_UNAVAILABLE" | "UNREACHABLE"; message: string };

export interface Consent {
  version: string;
  sha256: string;
  text: { tr: string; en: string } | Record<string, string>;
}

export interface Challenge {
  challengeId: string;
  steps: Pose[];
  expiresAt: string;
  purpose: "ENROLL" | "RECOVERY";
}

export interface FaceResult {
  outcome: FaceOutcome;
  failure: string | null;
  step: number | null;
  ticket: string | null;
}

const UNAVAILABLE_TEXT: Record<Exclude<Availability, { available: true }>["reason"], string> = {
  NOT_OFFERED: "This server does not offer the face check. Your guardians and authenticator still work.",
  DISABLED: "The face check is switched off on this server. Your guardians and authenticator still work.",
  MODELS_UNAVAILABLE: "The face check is temporarily unavailable: its face models failed their integrity check on the server.",
  STORE_UNAVAILABLE: "The face check is temporarily unavailable. Try again later.",
  UNREACHABLE: "The face check service could not be reached. Check your connection and try again.",
};

export function availabilityFromError(error: unknown): Availability | null {
  if (!isApiError(error)) return null;
  const reason = error.code === "BIOMETRIC_UNAVAILABLE" ? "NOT_OFFERED"
    : error.code === "BIOMETRIC_DISABLED" ? "DISABLED"
    : error.code === "MODEL_INTEGRITY_FAILED" ? "MODELS_UNAVAILABLE"
    : error.code === "STORE_UNAVAILABLE" ? "STORE_UNAVAILABLE"
    : error.kind === "network" || error.kind === "timeout" ? "UNREACHABLE"
    : null;
  return reason ? { available: false, reason, message: UNAVAILABLE_TEXT[reason] } : null;
}

function asStatus(body: unknown): BiometricStatus {
  const raw = (body ?? {}) as Record<string, unknown>;
  assertShape(typeof raw.enrolled === "boolean" && typeof raw.currentConsentVersion === "string", "face check status");
  return {
    enrolled: raw.enrolled as boolean,
    enrolledAt: typeof raw.enrolledAt === "string" ? raw.enrolledAt : null,
    consentVersion: typeof raw.consentVersion === "string" ? raw.consentVersion : null,
    currentConsentVersion: raw.currentConsentVersion as string,
    modelId: typeof raw.modelId === "string" ? raw.modelId : "",
  };
}

/** Never throws for "not offered here": the caller shows the reason and keeps the other factors. */
export async function fetchAvailability(): Promise<Availability> {
  try {
    return { available: true, status: asStatus(await apiRequest(`${BASE}/status`)) };
  } catch (error) {
    const known = availabilityFromError(error);
    if (known) return known;
    throw error;
  }
}

export async function fetchConsent(): Promise<Consent> {
  const body = await apiRequest<Consent>(`${BASE}/consent`);
  assertShape(body && typeof body.version === "string" && /^[0-9a-f]{64}$/.test(String(body.sha256)) && body.text, "consent text");
  return body;
}

export function asChallenge(body: unknown): Challenge {
  const raw = (body ?? {}) as Record<string, unknown>;
  assertShape(
    typeof raw.challengeId === "string" && Array.isArray(raw.steps) && raw.steps.length >= 2 && raw.steps.length <= 4
      && raw.steps.every((step) => (POSES as readonly unknown[]).includes(step)) && raw.steps[0] === "CENTRE",
    "face check challenge",
  );
  return {
    challengeId: raw.challengeId as string,
    steps: raw.steps as Pose[],
    expiresAt: String(raw.expiresAt ?? ""),
    purpose: raw.purpose === "RECOVERY" ? "RECOVERY" : "ENROLL",
  };
}

export async function createChallenge(purpose: "ENROLL" | "RECOVERY", recoveryRequestId?: string): Promise<Challenge> {
  return asChallenge(await apiRequest(`${BASE}/challenges`, {
    method: "POST",
    body: recoveryRequestId ? { purpose, recoveryRequestId } : { purpose },
  }));
}

export function asResult(body: unknown, expected: FaceOutcome): FaceResult {
  const raw = (body ?? {}) as Record<string, unknown>;
  const outcomes: FaceOutcome[] = ["ENROLLED", "MATCH", "NO_MATCH", "LIVENESS_FAILED"];
  assertShape(typeof raw.outcome === "string" && (outcomes as string[]).includes(raw.outcome), "face check result");
  const outcome = raw.outcome as FaceOutcome;
  const ticket = typeof raw.ticket === "string" ? raw.ticket : null;
  // A success without its proof is not a success.
  if (outcome === "MATCH") assertShape(ticket !== null && ticket.length >= 32, "face check ticket");
  if (outcome !== expected && outcome !== "NO_MATCH" && outcome !== "LIVENESS_FAILED") assertShape(false, "face check result");
  return {
    outcome,
    failure: typeof raw.failure === "string" ? raw.failure : null,
    step: typeof raw.step === "number" ? raw.step : null,
    ticket: outcome === "MATCH" ? ticket : null,
  };
}

const CAPTURE_TIMEOUT_MS = 45_000; // four frames through the models on a small server

export async function enrollFace(challengeId: string, frames: string[], consent: Consent, stepUpToken: string | null): Promise<FaceResult> {
  return asResult(await apiRequest(`${BASE}/enrollment`, {
    method: "POST",
    headers: stepUpHeaders(stepUpToken),
    timeoutMs: CAPTURE_TIMEOUT_MS,
    body: { challengeId, frames, consentVersion: consent.version, consentSha256: consent.sha256 },
  }), "ENROLLED");
}

export async function verifyFace(challengeId: string, frames: string[]): Promise<FaceResult> {
  return asResult(await apiRequest(`${BASE}/verifications`, {
    method: "POST",
    timeoutMs: CAPTURE_TIMEOUT_MS,
    body: { challengeId, frames },
  }), "MATCH");
}

export async function withdrawFace(): Promise<void> {
  await apiRequest<unknown>(`${BASE}/enrollment`, { method: "DELETE" });
}
