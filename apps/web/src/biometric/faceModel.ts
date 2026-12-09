import { FaceLandmarker, type FaceLandmarkerResult } from "@mediapipe/tasks-vision";
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_internal.wasm?url";
import modelAssetPath from "../../biometric-prototype/models/face_landmarker.task?url";
import { yawFromLandmarks, type FrameSignal } from "./liveness.ts";

/** Everything is served from this origin: no frame, model call or telemetry goes to a third party. */
export const MODEL_INFO = {
  library: "@mediapipe/tasks-vision 1.3.0 (Apache-2.0)",
  model: "MediaPipe Face Landmarker (Face Mesh V2), float16 v1",
  sha256: "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
};

// Landmark indices of the Face Mesh topology: nose tip and the two face-edge points at cheek height.
const NOSE_TIP = 1;
const LEFT_EDGE = 234;
const RIGHT_EDGE = 454;

export async function loadFaceModel(): Promise<FaceLandmarker> {
  return FaceLandmarker.createFromOptions({ wasmLoaderPath, wasmBinaryPath }, {
    baseOptions: { modelAssetPath, delegate: "CPU" },
    runningMode: "VIDEO",
    numFaces: 2, // two, so a second face in view is noticed and refused
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: false,
  });
}

function score(result: FaceLandmarkerResult, name: string): number {
  const categories = result.faceBlendshapes?.[0]?.categories ?? [];
  return categories.find((c) => c.categoryName === name)?.score ?? 0;
}

/** Reduces one model result to the few numbers the liveness check needs; landmarks are dropped right here. */
export function toSignal(result: FaceLandmarkerResult, t: number): FrameSignal {
  const faces = result.faceLandmarks?.length ?? 0;
  const points = result.faceLandmarks?.[0];
  if (!points || points.length <= RIGHT_EDGE) return { t, faces, blinkLeft: 0, blinkRight: 0, yaw: 0, faceArea: 0 };
  let minX = 1, maxX = 0, minY = 1, maxY = 0;
  for (const p of points) {
    minX = Math.min(minX, p.x); maxX = Math.max(maxX, p.x);
    minY = Math.min(minY, p.y); maxY = Math.max(maxY, p.y);
  }
  return {
    t,
    faces,
    blinkLeft: score(result, "eyeBlinkLeft"),
    blinkRight: score(result, "eyeBlinkRight"),
    yaw: yawFromLandmarks(points[NOSE_TIP].x, points[LEFT_EDGE].x, points[RIGHT_EDGE].x),
    faceArea: Math.max(0, maxX - minX) * Math.max(0, maxY - minY),
  };
}
