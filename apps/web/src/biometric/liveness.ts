/**
 * WP-33 on-device liveness prototype: a randomised challenge-response check over face landmarks.
 *
 * Pure logic, no camera and no model, so every rule is unit tested. It is NOT certified presentation attack
 * detection (ISO/IEC 30107-3) and is never used to sign anyone in: a replayed video of the right person doing
 * the right moves, a 3-D mask or an injected virtual camera can defeat it. Its only job here is to show the
 * on-device pipeline and how it fails closed.
 */

export type Challenge = "BLINK" | "TURN_LEFT" | "TURN_RIGHT";
export type FailReason =
  | "NO_FACE"
  | "MULTIPLE_FACES"
  | "FACE_TOO_SMALL"
  | "CHALLENGE_TIMEOUT"
  | "WRONG_MOVEMENT"
  | "STREAM_STALLED";

/** One analysed frame. Nothing here is an image or a template: only counts and a few derived numbers. */
export interface FrameSignal {
  /** Milliseconds, monotonic (performance.now()). */
  t: number;
  faces: number;
  /** 0..1 blink scores for each eye (MediaPipe blendshapes eyeBlinkLeft/eyeBlinkRight). */
  blinkLeft: number;
  blinkRight: number;
  /** -1..1, negative when the head turns toward the left edge of the (mirrored) preview. */
  yaw: number;
  /** Face bounding box area as a fraction of the frame. */
  faceArea: number;
}

export interface LivenessOptions {
  stepTimeoutMs: number;
  maxFrameGapMs: number;
  graceMs: number;
  minFaceArea: number;
  turnThreshold: number;
  centreThreshold: number;
  blinkClosed: number;
  blinkOpen: number;
}

export const DEFAULT_OPTIONS: LivenessOptions = {
  stepTimeoutMs: 7000,
  maxFrameGapMs: 1500,
  graceMs: 1500,
  minFaceArea: 0.03,
  turnThreshold: 0.35,
  centreThreshold: 0.15,
  blinkClosed: 0.55,
  blinkOpen: 0.3,
};

export type LivenessState =
  | { status: "RUNNING"; step: number; challenge: Challenge; total: number }
  | { status: "PASSED"; total: number }
  | { status: "FAILED"; reason: FailReason; step: number; total: number };

export const INSTRUCTIONS: Record<Challenge, string> = {
  BLINK: "Blink once, slowly.",
  TURN_LEFT: "Turn your head toward the left edge of the screen, then back.",
  TURN_RIGHT: "Turn your head toward the right edge of the screen, then back.",
};

/** Two different challenges in a random order, so a recording of one fixed sequence fails most of the time. */
export function pickChallenges(random: () => number = secureRandom): Challenge[] {
  const pool: Challenge[] = ["BLINK", "TURN_LEFT", "TURN_RIGHT"];
  for (let i = pool.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]];
  }
  return pool.slice(0, 2);
}

function secureRandom(): number {
  const buffer = new Uint32Array(1);
  crypto.getRandomValues(buffer);
  return buffer[0] / 2 ** 32;
}

/** Converts raw landmark x-coordinates (camera image, not mirrored) into the preview's yaw. */
export function yawFromLandmarks(noseX: number, leftEdgeX: number, rightEdgeX: number): number {
  const width = rightEdgeX - leftEdgeX;
  if (!Number.isFinite(width) || Math.abs(width) < 1e-6) return 0;
  const raw = ((noseX - leftEdgeX) / width - 0.5) * 2;
  return Math.max(-1, Math.min(1, -raw));
}

export class LivenessSession {
  private readonly options: LivenessOptions;
  private step = 0;
  private stepStarted: number | null = null;
  private lastFrame: number | null = null;
  private problemSince: number | null = null;
  private problem: FailReason | null = null;
  private phase = 0;
  private state: LivenessState;
  readonly challenges: Challenge[];

  constructor(challenges: Challenge[], options: Partial<LivenessOptions> = {}) {
    if (challenges.length === 0) throw new Error("A liveness session needs at least one challenge.");
    this.challenges = challenges;
    this.options = { ...DEFAULT_OPTIONS, ...options };
    this.state = { status: "RUNNING", step: 0, challenge: challenges[0], total: challenges.length };
  }

  current(): LivenessState {
    return this.state;
  }

  /** Called when no new camera frame arrived: a frozen stream or a stalled step fails, nothing else changes. */
  tick(t: number): LivenessState {
    if (this.state.status !== "RUNNING") return this.state;
    if (this.lastFrame !== null && t - this.lastFrame > this.options.maxFrameGapMs) return this.fail("STREAM_STALLED");
    if (this.stepStarted !== null && t - this.stepStarted > this.options.stepTimeoutMs) return this.fail("CHALLENGE_TIMEOUT");
    return this.state;
  }

  /** The stream ended or the camera was taken away. */
  streamLost(): LivenessState {
    return this.fail("STREAM_STALLED");
  }

  push(frame: FrameSignal): LivenessState {
    if (this.state.status !== "RUNNING") return this.state;
    const o = this.options;
    if (this.lastFrame !== null && frame.t - this.lastFrame > o.maxFrameGapMs) return this.fail("STREAM_STALLED");
    this.lastFrame = frame.t;
    this.stepStarted ??= frame.t;

    if (frame.faces > 1) return this.fail("MULTIPLE_FACES");
    const problem: FailReason | null = frame.faces === 0 ? "NO_FACE" : frame.faceArea < o.minFaceArea ? "FACE_TOO_SMALL" : null;
    if (problem) {
      if (this.problem !== problem) {
        this.problem = problem;
        this.problemSince = frame.t;
      }
      if (frame.t - (this.problemSince ?? frame.t) >= o.graceMs) return this.fail(problem);
      return this.timeout(frame);
    }
    this.problem = null;
    this.problemSince = null;

    const challenge = this.challenges[this.step];
    if (this.advance(challenge, frame)) {
      this.step += 1;
      this.phase = 0;
      this.stepStarted = frame.t;
      if (this.step >= this.challenges.length) {
        this.state = { status: "PASSED", total: this.challenges.length };
        return this.state;
      }
      this.state = { status: "RUNNING", step: this.step, challenge: this.challenges[this.step], total: this.challenges.length };
      return this.state;
    }
    if (this.state.status !== "RUNNING") return this.state;
    return this.timeout(frame);
  }

  private advance(challenge: Challenge, frame: FrameSignal): boolean {
    const o = this.options;
    if (challenge === "BLINK") {
      const closed = frame.blinkLeft >= o.blinkClosed && frame.blinkRight >= o.blinkClosed;
      const open = frame.blinkLeft <= o.blinkOpen && frame.blinkRight <= o.blinkOpen;
      // open -> closed -> open: a photo never closes its eyes; a held-closed face never reopens.
      if (this.phase === 0 && open) this.phase = 1;
      else if (this.phase === 1 && closed) this.phase = 2;
      else if (this.phase === 2 && open) return true;
      return false;
    }
    const wanted = challenge === "TURN_LEFT" ? -1 : 1;
    const centred = Math.abs(frame.yaw) <= o.centreThreshold;
    if (frame.yaw * -wanted >= o.turnThreshold) {
      this.fail("WRONG_MOVEMENT");
      return false;
    }
    // centre -> turned -> centre
    if (this.phase === 0 && centred) this.phase = 1;
    else if (this.phase === 1 && frame.yaw * wanted >= o.turnThreshold) this.phase = 2;
    else if (this.phase === 2 && centred) return true;
    return false;
  }

  private timeout(frame: FrameSignal): LivenessState {
    if (this.stepStarted !== null && frame.t - this.stepStarted > this.options.stepTimeoutMs) return this.fail("CHALLENGE_TIMEOUT");
    return this.state;
  }

  private fail(reason: FailReason): LivenessState {
    if (this.state.status === "RUNNING") {
      this.state = { status: "FAILED", reason, step: this.step, total: this.challenges.length };
    }
    return this.state;
  }
}

/** Client-side attempt limit: three failures, then a one-minute pause. It only slows a person down. */
export class AttemptGate {
  private failures: number[] = [];
  private readonly limit: number;
  private readonly windowMs: number;

  constructor(limit = 3, windowMs = 60_000) {
    this.limit = limit;
    this.windowMs = windowMs;
  }

  canStart(now: number): boolean {
    this.failures = this.failures.filter((t) => now - t < this.windowMs);
    return this.failures.length < this.limit;
  }

  recordFailure(now: number): void {
    this.failures.push(now);
  }

  waitMs(now: number): number {
    if (this.canStart(now)) return 0;
    return this.windowMs - (now - this.failures[0]);
  }
}
