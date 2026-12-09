import React from "react";
import type { Pose } from "../../api/biometric.ts";
import {
  CAMERA_TEXT, JPEG_QUALITIES, MAX_FRAME_BYTES, STEP_SECONDS, STEP_TEXT,
  assessLight, cameraProblem, frameSize, toBase64, type CameraProblem, type Light,
} from "../../biometric/faceCheck.ts";
import { Alert } from "../ui/Alert.tsx";
import { Button } from "../ui/Button.tsx";

type Phase =
  | { kind: "starting" }
  | { kind: "camera-error"; problem: CameraProblem }
  | { kind: "ready" }
  | { kind: "capturing"; step: number; secondsLeft: number }
  | { kind: "captured" };

const LIGHT_TEXT: Record<Exclude<Light, "OK">, string> = {
  TOO_DARK: "It is too dark. Face a window or turn on a light.",
  TOO_BRIGHT: "It is too bright. Move away from the light source.",
};

async function encode(video: HTMLVideoElement, canvas: HTMLCanvasElement): Promise<string> {
  const { width, height } = frameSize(video.videoWidth, video.videoHeight);
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("This browser cannot read camera pictures.");
  context.drawImage(video, 0, 0, width, height); // not mirrored: the server reads the real image
  for (const quality of JPEG_QUALITIES) {
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
    if (!blob) throw new Error("This browser could not encode the camera picture.");
    if (blob.size <= MAX_FRAME_BYTES) return toBase64(new Uint8Array(await blob.arrayBuffer()));
  }
  throw new Error("The camera picture is too detailed to send. Move to a plainer background and try again.");
}

const wait = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

/**
 * Camera capture for the face check. Shows a mirrored preview with an oval, checks the light, then takes one
 * picture per server-chosen movement. It never judges the face: the frames go to the server, which decides.
 */
export const FaceCapture: React.FC<{
  steps: readonly Pose[];
  onCaptured: (frames: string[]) => void;
  onCancel: () => void;
}> = ({ steps, onCaptured, onCancel }) => {
  const videoRef = React.useRef<HTMLVideoElement>(null);
  const canvasRef = React.useRef<HTMLCanvasElement>(null);
  const streamRef = React.useRef<MediaStream | null>(null);
  const cancelledRef = React.useRef(false);
  const [phase, setPhase] = React.useState<Phase>({ kind: "starting" });
  const [light, setLight] = React.useState<Light>("OK");
  const [captureError, setCaptureError] = React.useState<string | null>(null);
  const [attempt, setAttempt] = React.useState(0);

  const stop = React.useCallback(() => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }, []);

  React.useEffect(() => {
    cancelledRef.current = false;
    let active = true;
    setPhase({ kind: "starting" });
    const secure = typeof window !== "undefined" && window.isSecureContext;
    const media = typeof navigator !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia);
    if (!secure || !media) {
      setPhase({ kind: "camera-error", problem: cameraProblem(null, secure, media) });
      return undefined;
    }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } }, audio: false })
      .then(async (stream) => {
        if (!active) { stream.getTracks().forEach((track) => track.stop()); return; }
        streamRef.current = stream;
        stream.getVideoTracks()[0]?.addEventListener("ended", () => {
          if (active) setPhase({ kind: "camera-error", problem: "CAMERA_FAILED" });
        });
        const video = videoRef.current;
        if (!video) return;
        video.srcObject = stream;
        await video.play();
        if (active) setPhase({ kind: "ready" });
      })
      .catch((error: unknown) => { if (active) setPhase({ kind: "camera-error", problem: cameraProblem(error) }); });
    return () => { active = false; cancelledRef.current = true; stop(); };
  }, [attempt, stop]);

  // Light hint while waiting to start.
  React.useEffect(() => {
    if (phase.kind !== "ready") return undefined;
    const probe = document.createElement("canvas");
    probe.width = 160;
    probe.height = 120;
    const context = probe.getContext("2d", { willReadFrequently: true });
    const timer = window.setInterval(() => {
      const video = videoRef.current;
      if (!context || !video || video.readyState < 2) return;
      context.drawImage(video, 0, 0, 160, 120);
      setLight(assessLight(context.getImageData(0, 0, 160, 120).data, 160, 120));
    }, 500);
    return () => window.clearInterval(timer);
  }, [phase.kind]);

  const capture = async () => {
    const video = videoRef.current, canvas = canvasRef.current;
    if (!video || !canvas) return;
    setCaptureError(null);
    const frames: string[] = [];
    try {
      for (let step = 0; step < steps.length; step += 1) {
        for (let left = STEP_SECONDS; left > 0; left -= 1) {
          if (cancelledRef.current) return;
          setPhase({ kind: "capturing", step, secondsLeft: left });
          await wait(1000);
        }
        if (cancelledRef.current || !streamRef.current) return;
        frames.push(await encode(video, canvas));
      }
    } catch (error) {
      setCaptureError(error instanceof Error ? error.message : "The camera picture could not be taken.");
      setPhase({ kind: "ready" });
      return;
    }
    setPhase({ kind: "captured" });
    stop();
    onCaptured(frames);
  };

  const cancel = () => { cancelledRef.current = true; stop(); onCancel(); };
  const current = phase.kind === "capturing" ? STEP_TEXT[steps[phase.step]] : null;

  return (
    <div className="face-capture">
      {phase.kind === "camera-error" ? (
        <Alert tone="danger" live="assertive" title="Camera not available">
          <p className="mb-2">{CAMERA_TEXT[phase.problem]}</p>
          <div className="btn-list">
            {phase.problem !== "INSECURE_CONTEXT" && phase.problem !== "UNSUPPORTED" && (
              <Button size="sm" variant="secondary" onClick={() => setAttempt((n) => n + 1)}>Try again</Button>
            )}
            <Button size="sm" variant="ghost" onClick={cancel}>Continue without the face check</Button>
          </div>
        </Alert>
      ) : (
        <>
          <div className="face-capture__stage">
            <video ref={videoRef} className="face-capture__video" muted playsInline aria-label="Camera preview (mirrored)" />
            <div className="face-capture__oval" aria-hidden="true" />
            {phase.kind === "starting" && <div className="face-capture__overlay">Starting the camera…</div>}
          </div>
          <canvas ref={canvasRef} hidden />
          <div className="face-capture__status" role="status" aria-live="polite">
            {current && phase.kind === "capturing" ? (
              <>
                <div className="fw-bold">Step {phase.step + 1} of {steps.length}: {current.title}</div>
                <div className="text-secondary">{current.hint} Picture in {phase.secondsLeft}…</div>
              </>
            ) : phase.kind === "ready" ? (
              light === "OK"
                ? <div>You will be asked for {steps.length} short movements. Each picture is taken after {STEP_SECONDS} seconds.</div>
                : <div className="text-warning fw-bold">{LIGHT_TEXT[light]}</div>
            ) : phase.kind === "captured" ? <div>Pictures taken. Checking…</div> : null}
          </div>
          {captureError && <Alert tone="danger" live="assertive" title="Pictures not taken" className="mt-2">{captureError}</Alert>}
          <div className="btn-list mt-3">
            <Button onClick={capture} disabled={phase.kind !== "ready" || light !== "OK"}>Start</Button>
            <Button variant="secondary" onClick={cancel}>Cancel</Button>
          </div>
        </>
      )}
    </div>
  );
};
