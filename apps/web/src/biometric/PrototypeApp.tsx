import React from "react";
import type { FaceLandmarker } from "@mediapipe/tasks-vision";
import { AttemptGate, INSTRUCTIONS, LivenessSession, pickChallenges, type FailReason, type LivenessState } from "./liveness.ts";
import { MODEL_INFO, loadFaceModel, toSignal } from "./faceModel.ts";

const FAIL_TEXT: Record<FailReason, string> = {
  NO_FACE: "No face was found. Face the camera in good light.",
  MULTIPLE_FACES: "More than one face is in view. Only one person may take the check.",
  FACE_TOO_SMALL: "Your face is too far away. Move closer to the camera.",
  CHALLENGE_TIMEOUT: "The movement was not seen in time. A photo or a still image ends here.",
  WRONG_MOVEMENT: "The head turned the other way. The order is random on every attempt.",
  STREAM_STALLED: "The camera stopped sending frames.",
};

type Phase = "intro" | "loading" | "running" | "done" | "denied" | "error";
const gate = new AttemptGate();

/**
 * WP-33 prototype, off unless built with VITE_FACE_PROTOTYPE_ENABLED=true. Frames stay in this browser tab: they are
 * read from the camera, given to the on-device model and dropped. Nothing is stored, uploaded or used to sign in.
 */
export const PrototypeApp: React.FC = () => {
  const video = React.useRef<HTMLVideoElement>(null);
  const model = React.useRef<FaceLandmarker | null>(null);
  const stream = React.useRef<MediaStream | null>(null);
  const frame = React.useRef<number | null>(null);
  const [consent, setConsent] = React.useState(false);
  const [phase, setPhase] = React.useState<Phase>("intro");
  const [state, setState] = React.useState<LivenessState | null>(null);
  const [message, setMessage] = React.useState("");

  const stop = React.useCallback(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
  }, []);

  React.useEffect(() => () => {
    stop();
    model.current?.close();
    model.current = null;
  }, [stop]);

  const finish = (result: LivenessState) => {
    stop();
    if (result.status === "FAILED") gate.recordFailure(performance.now());
    setState(result);
    setPhase("done");
  };

  const start = async () => {
    const wait = gate.waitMs(performance.now());
    if (wait > 0) {
      setMessage(`Too many failed attempts. Try again in ${Math.ceil(wait / 1000)} seconds.`);
      return;
    }
    setMessage("");
    setState(null);
    setPhase("loading");
    try {
      model.current ??= await loadFaceModel();
    } catch {
      setPhase("error");
      setMessage("The on-device model could not load. Nothing was checked.");
      return;
    }
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 640 } }, audio: false });
    } catch {
      setPhase("denied");
      return;
    }
    const element = video.current!;
    element.srcObject = stream.current;
    await element.play();
    const session = new LivenessSession(pickChallenges());
    setState(session.current());
    setPhase("running");
    stream.current.getVideoTracks()[0]?.addEventListener("ended", () => finish(session.streamLost()));
    let lastTime = -1;
    const loop = () => {
      const now = performance.now();
      if (element.readyState >= 2 && element.currentTime !== lastTime) {
        lastTime = element.currentTime;
        const result = session.push(toSignal(model.current!.detectForVideo(element, now), now));
        setState(result);
        if (result.status !== "RUNNING") return finish(result);
      } else {
        const result = session.tick(now);
        if (result.status !== "RUNNING") return finish(result);
      }
      frame.current = requestAnimationFrame(loop);
    };
    frame.current = requestAnimationFrame(loop);
  };

  return (
    <main className="container-tight py-4" style={{ maxWidth: 640 }}>
      <h1 className="h2">On-device face and liveness check (prototype)</h1>
      <div className="alert alert-warning" role="note">
        <h2 className="h4 alert-title">Prototype only. Not used to sign in.</h2>
        Real use needs a KVKK legal basis, a DPO review and independent PAD testing, which are not in place. The result is shown
        here and then forgotten. Your passkey or authenticator app stays the way to sign in and to confirm actions.
      </div>
      <p>
        The camera picture stays in this browser tab. An on-device model finds one face and follows a blink and two head turns
        in a random order. No picture, face measurement or template is stored or sent anywhere.
      </p>
      {phase === "intro" && (
        <>
          <div className="form-check mb-3">
            <input className="form-check-input" type="checkbox" id="consent" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <label className="form-check-label" htmlFor="consent">I want to try the check and allow this page to use the camera until it ends.</label>
          </div>
          <button type="button" className="btn btn-primary" disabled={!consent} onClick={() => void start()}>Start the check</button>
        </>
      )}
      {phase === "loading" && <p role="status">Loading the on-device model…</p>}
      <video ref={video} playsInline muted aria-label="Camera preview, mirrored" className="w-100 rounded mb-3"
        style={{ transform: "scaleX(-1)", display: phase === "running" ? "block" : "none", maxHeight: 360, objectFit: "cover" }} />
      {phase === "running" && state?.status === "RUNNING" && (
        <p className="h3" role="status" aria-live="assertive">Step {state.step + 1} of {state.total}: {INSTRUCTIONS[state.challenge]}</p>
      )}
      {phase === "running" && <button type="button" className="btn" onClick={() => { stop(); setPhase("intro"); }}>Cancel and turn the camera off</button>}
      {phase === "denied" && (
        <div className="alert alert-info" role="alert">Camera access was refused, so nothing was checked. Nothing else changes: keep using your passkey or authenticator app.</div>
      )}
      {phase === "done" && state && (
        <div className={`alert ${state.status === "PASSED" ? "alert-success" : "alert-danger"}`} role="alert">
          {state.status === "PASSED"
            ? "The movements were seen. This shows the prototype works; it is not proof of identity and was not saved."
            : `Check not passed: ${FAIL_TEXT[(state as { reason: FailReason }).reason]}`}
        </div>
      )}
      {(phase === "done" || phase === "denied" || phase === "error") && (
        <button type="button" className="btn btn-primary" onClick={() => void start()}>Try again</button>
      )}
      {message && <p className="text-danger mt-2" role="alert">{message}</p>}
      <details className="mt-4 small text-secondary">
        <summary>Model and data handling</summary>
        <ul>
          <li>Library: {MODEL_INFO.library}</li>
          <li>Model: {MODEL_INFO.model}, SHA-256 {MODEL_INFO.sha256}</li>
          <li>Runs on this device (WebAssembly, CPU). Served from this site; no third-party request.</li>
          <li>Each frame becomes a face count, two blink scores, a head-turn value and a face size; then it is dropped.</li>
          <li>Three failures start a one-minute pause. One-to-one face matching is not part of this prototype.</li>
        </ul>
      </details>
    </main>
  );
};
