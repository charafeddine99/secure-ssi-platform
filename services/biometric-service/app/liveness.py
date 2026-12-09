"""Server-side active liveness: a single-use challenge of head poses in random order, checked on captured frames.

Pure logic over per-frame observations, so every rule is unit tested without a camera or a model. This is an active
challenge-response check, not an ISO/IEC 30107-3 evaluated PAD: it stops printed photos and static screens, not a
replayed video that follows the prompts, a 3-D mask or an injected camera feed.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from enum import StrEnum


class Pose(StrEnum):
    CENTRE = "CENTRE"
    TURN_LEFT = "TURN_LEFT"  # toward the user's own left, i.e. the left edge of a mirrored preview
    TURN_RIGHT = "TURN_RIGHT"
    LOOK_UP = "LOOK_UP"
    LOOK_DOWN = "LOOK_DOWN"


TURNS = (Pose.TURN_LEFT, Pose.TURN_RIGHT, Pose.LOOK_UP, Pose.LOOK_DOWN)
STEPS = 4  # CENTRE, then three different movements: 24 possible orders


class Failure(StrEnum):
    WRONG_FRAME_COUNT = "WRONG_FRAME_COUNT"
    UNREADABLE_IMAGE = "UNREADABLE_IMAGE"
    NO_FACE = "NO_FACE"
    MULTIPLE_FACES = "MULTIPLE_FACES"
    FACE_TOO_SMALL = "FACE_TOO_SMALL"
    TOO_DARK = "TOO_DARK"
    TOO_BRIGHT = "TOO_BRIGHT"
    TOO_BLURRY = "TOO_BLURRY"
    POSE_MISMATCH = "POSE_MISMATCH"
    REPEATED_FRAME = "REPEATED_FRAME"
    FACE_CHANGED = "FACE_CHANGED"


@dataclass(frozen=True)
class Observation:
    """What the server measured on one frame. No pixels, no landmarks."""

    faces: int
    face_width_ratio: float = 0.0
    brightness: float = 0.0  # mean luminance of the face box, 0..255
    sharpness: float = 0.0  # variance of the Laplacian inside the face box
    yaw: float = 0.0  # >0: head turned toward the user's own left
    pitch: float = 0.0  # >0: looking down
    digest: str = ""


@dataclass(frozen=True)
class Thresholds:
    turn: float = 0.22
    centre: float = 0.12
    pitch: float = 0.12
    min_face_width_ratio: float = 0.18
    min_brightness: float = 50.0
    max_brightness: float = 215.0
    min_sharpness: float = 25.0


@dataclass(frozen=True)
class Verdict:
    passed: bool
    failure: Failure | None = None
    step: int | None = None

    @classmethod
    def ok(cls) -> Verdict:
        return cls(True)

    @classmethod
    def fail(cls, failure: Failure, step: int | None = None) -> Verdict:
        return cls(False, failure, step)


def new_steps(choice=secrets.choice) -> tuple[Pose, ...]:
    """CENTRE first (the reference frame), then three different movements in a random order."""
    remaining = list(TURNS)
    steps = [Pose.CENTRE]
    while len(steps) < STEPS:
        pick = choice(remaining)
        remaining.remove(pick)
        steps.append(pick)
    return tuple(steps)


def pose_matches(pose: Pose, yaw: float, pitch: float, t: Thresholds) -> bool:
    """CENTRE is judged on its own; movements on the change from the CENTRE frame (yaw, pitch are deltas then)."""
    if pose is Pose.CENTRE:
        return abs(yaw) <= t.centre
    if pose is Pose.TURN_LEFT:
        return yaw >= t.turn
    if pose is Pose.TURN_RIGHT:
        return yaw <= -t.turn
    if pose is Pose.LOOK_UP:
        return pitch <= -t.pitch and abs(yaw) < t.turn
    return pitch >= t.pitch and abs(yaw) < t.turn


def check_frame(observation: Observation, t: Thresholds) -> Failure | None:
    """Quality rules that apply to every frame, in the order the user can fix them."""
    if observation.faces == 0:
        return Failure.NO_FACE
    if observation.faces > 1:
        return Failure.MULTIPLE_FACES
    if observation.face_width_ratio < t.min_face_width_ratio:
        return Failure.FACE_TOO_SMALL
    if observation.brightness < t.min_brightness:
        return Failure.TOO_DARK
    if observation.brightness > t.max_brightness:
        return Failure.TOO_BRIGHT
    if observation.sharpness < t.min_sharpness:
        return Failure.TOO_BLURRY
    return None


def verify_sequence(steps: tuple[Pose, ...], observations: list[Observation], t: Thresholds) -> Verdict:
    if len(observations) != len(steps) or not steps or steps[0] is not Pose.CENTRE:
        return Verdict.fail(Failure.WRONG_FRAME_COUNT)
    seen: set[str] = set()
    for index, (pose, observation) in enumerate(zip(steps, observations, strict=True)):
        problem = check_frame(observation, t)
        if problem is not None:
            return Verdict.fail(problem, index)
        if observation.digest in seen:
            return Verdict.fail(Failure.REPEATED_FRAME, index)
        seen.add(observation.digest)
        reference = observations[0]
        yaw, pitch = (
            (observation.yaw, observation.pitch)
            if pose is Pose.CENTRE
            else (observation.yaw - reference.yaw, observation.pitch - reference.pitch)
        )
        if not pose_matches(pose, yaw, pitch, t):
            return Verdict.fail(Failure.POSE_MISMATCH, index)
    return Verdict.ok()


def same_person(similarities_to_reference: list[float], threshold: float) -> bool:
    """Every movement frame must show the same person as the CENTRE frame."""
    return all(value >= threshold for value in similarities_to_reference)
