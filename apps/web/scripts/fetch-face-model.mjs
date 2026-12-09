// WP-33: fetch the MediaPipe Face Landmarker model for the on-device prototype and check its SHA-256.
// Source: Google MediaPipe model storage (model card: MediaPipe Face Mesh V2, Apache-2.0). Never committed.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";
export const MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff";
const target = join(dirname(fileURLToPath(import.meta.url)), "..", "biometric-prototype", "models", "face_landmarker.task");

const digest = (bytes) => createHash("sha256").update(bytes).digest("hex");

if (existsSync(target) && digest(readFileSync(target)) === MODEL_SHA256) {
  console.log("face model present, SHA-256 verified");
} else {
  const response = await fetch(MODEL_URL);
  if (!response.ok) throw new Error(`model download failed: HTTP ${response.status}`);
  const bytes = Buffer.from(await response.arrayBuffer());
  const actual = digest(bytes);
  if (actual !== MODEL_SHA256) throw new Error(`model SHA-256 mismatch: ${actual}`);
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, bytes);
  console.log(`face model fetched (${bytes.length} bytes), SHA-256 verified`);
}
