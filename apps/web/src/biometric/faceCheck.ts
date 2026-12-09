/**
 * Browser side of the face check: camera errors, the instructions for each movement, a light check before
 * capture, frame encoding, and plain-language reasons for every server failure. No face model runs here:
 * the server decides detection, liveness and matching, so the browser can never report a success itself.
 */
import type { Consent, Pose } from "../api/biometric.ts";

export const STEP_TEXT: Record<Pose, { title: string; hint: string }> = {
  CENTRE: { title: "Look straight at the camera", hint: "Keep your whole face inside the oval." },
  TURN_LEFT: { title: "Turn your head to your left", hint: "Turn slowly, keep your eyes open." },
  TURN_RIGHT: { title: "Turn your head to your right", hint: "Turn slowly, keep your eyes open." },
  LOOK_UP: { title: "Tilt your head up", hint: "Lift your chin a little." },
  LOOK_DOWN: { title: "Tilt your head down", hint: "Lower your chin a little." },
};

/** Seconds the user gets to make each movement before its frame is taken. */
export const STEP_SECONDS = 3;

export type CameraProblem = "INSECURE_CONTEXT" | "UNSUPPORTED" | "PERMISSION_DENIED" | "NO_CAMERA" | "CAMERA_BUSY" | "CAMERA_FAILED";

export const CAMERA_TEXT: Record<CameraProblem, string> = {
  INSECURE_CONTEXT: "The camera is only available on a secure (HTTPS) connection. Open the site over HTTPS.",
  UNSUPPORTED: "This browser cannot use a camera. Use a current Chrome, Edge, Firefox or Safari, or continue without the face check.",
  PERMISSION_DENIED: "Camera access was blocked. Allow the camera for this site in your browser's site settings, then try again.",
  NO_CAMERA: "No camera was found. Connect a camera, or continue without the face check.",
  CAMERA_BUSY: "The camera is being used by another app. Close that app, then try again.",
  CAMERA_FAILED: "The camera could not be started. Try again, or continue without the face check.",
};

export function cameraProblem(error: unknown, secure = true, hasMediaDevices = true): CameraProblem {
  if (!secure) return "INSECURE_CONTEXT";
  if (!hasMediaDevices) return "UNSUPPORTED";
  const name = error && typeof error === "object" && "name" in error ? String((error as { name: unknown }).name) : "";
  if (name === "NotAllowedError" || name === "SecurityError" || name === "PermissionDeniedError") return "PERMISSION_DENIED";
  if (name === "NotFoundError" || name === "OverconstrainedError" || name === "DevicesNotFoundError") return "NO_CAMERA";
  if (name === "NotReadableError" || name === "TrackStartError" || name === "AbortError") return "CAMERA_BUSY";
  return "CAMERA_FAILED";
}

/** Server failure codes (biometric-service liveness.Failure) in plain language. */
const FAILURE_TEXT: Record<string, string> = {
  WRONG_FRAME_COUNT: "The capture was incomplete. Start again.",
  UNREADABLE_IMAGE: "A picture could not be read. Start again.",
  NO_FACE: "No face was found. Keep your whole face inside the oval.",
  MULTIPLE_FACES: "More than one face was in the picture. Make sure only you are in view.",
  FACE_TOO_SMALL: "Your face was too far away. Move closer to the camera.",
  TOO_DARK: "The picture was too dark. Face a window or a lamp.",
  TOO_BRIGHT: "The picture was too bright. Move away from direct light behind or in front of you.",
  TOO_BLURRY: "The picture was blurred. Hold still for a moment at each step.",
  POSE_MISMATCH: "A movement was not clear enough. Follow each instruction a little more.",
  REPEATED_FRAME: "The pictures did not change between steps. Follow each movement.",
  FACE_CHANGED: "The face changed during the check. Only the account holder should take part.",
};

export function failureText(failure: string | null, step: number | null, steps: readonly Pose[]): string {
  const base = (failure && FAILURE_TEXT[failure]) || "The face check did not pass. Start again.";
  if (step === null || step < 0 || step >= steps.length) return base;
  return `${base} (step ${step + 1}: ${STEP_TEXT[steps[step]].title.toLowerCase()})`;
}

/** Messages for server error codes on the capture endpoints. */
export const ERROR_CODE_TEXT: Record<string, string> = {
  CHALLENGE_INVALID: "This check took too long and expired. Start again.",
  CONSENT_REQUIRED: "The consent text changed. Read and accept the current text.",
  NOT_ENROLLED: "No face is enrolled for your account. Enroll it in Recovery and security first.",
  RATE_LIMITED: "Too many attempts today. Try again tomorrow, or continue with your guardians.",
  TEMPLATE_UNREADABLE: "Your enrolled face can no longer be read. Delete it and enroll again.",
  RECOVERY_REQUEST_REQUIRED: "Open the recovery request first.",
};

export type Light = "OK" | "TOO_DARK" | "TOO_BRIGHT";

/**
 * Mean luma of the centre of an RGBA frame (where the oval is). Looser than the server's limits on the face
 * crop (50..215) so the hint never blocks a frame the server would accept.
 */
export function assessLight(rgba: Uint8ClampedArray, width: number, height: number): Light {
  const x0 = Math.floor(width * 0.3), x1 = Math.ceil(width * 0.7);
  const y0 = Math.floor(height * 0.2), y1 = Math.ceil(height * 0.8);
  let sum = 0, count = 0;
  for (let y = y0; y < y1; y += 2) {
    for (let x = x0; x < x1; x += 2) {
      const i = (y * width + x) * 4;
      sum += 0.299 * rgba[i] + 0.587 * rgba[i + 1] + 0.114 * rgba[i + 2];
      count += 1;
    }
  }
  const mean = count ? sum / count : 0;
  if (mean < 45) return "TOO_DARK";
  if (mean > 225) return "TOO_BRIGHT";
  return "OK";
}

/** The server accepts 160..1280 px per side and 120 kB per frame; 640 px keeps the face large and the file small. */
export const MAX_FRAME_BYTES = 120_000;
export function frameSize(width: number, height: number, longest = 640): { width: number; height: number } {
  if (width <= 0 || height <= 0) throw new Error("The camera returned an empty picture.");
  const scale = Math.min(1, longest / Math.max(width, height));
  const w = Math.round(width * scale), h = Math.round(height * scale);
  if (Math.min(w, h) < 160) throw new Error("The camera picture is too small. Use a camera with at least 240p.");
  return { width: w, height: h };
}

export const JPEG_QUALITIES = [0.85, 0.75, 0.65, 0.5] as const;

export function toBase64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

/** The digest the server binds consent to: SHA-256(version + tr + en). The shown text must be what is signed. */
export async function consentMatches(consent: Consent): Promise<boolean> {
  const text = consent.text as Record<string, string>;
  if (typeof text.tr !== "string" || typeof text.en !== "string") return false;
  const data = new TextEncoder().encode(consent.version + text.tr + text.en);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  const hex = Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
  return hex === consent.sha256;
}
