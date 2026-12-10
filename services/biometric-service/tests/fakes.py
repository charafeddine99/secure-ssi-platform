"""A frame is a JPEG magic followed by JSON describing what the fake engine 'sees'."""

from __future__ import annotations

import base64
import json
import os

import numpy as np

from app.config import Settings
from app.liveness import Observation
from app.vision import FrameResult

POSE = {"CENTRE": (0.0, 0.0), "TURN_LEFT": (0.4, 0.0), "TURN_RIGHT": (-0.4, 0.0), "LOOK_UP": (0.0, -0.25), "LOOK_DOWN": (0.0, 0.25)}


def person(seed: int) -> np.ndarray:
    vector = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    return vector / np.linalg.norm(vector)


def frame(pose: str, who: int = 1, **overrides) -> str:
    yaw, pitch = POSE[pose]
    spec = {"faces": 1, "width": 0.35, "brightness": 120.0, "sharpness": 80.0, "yaw": yaw, "pitch": pitch, "who": who, "n": os.urandom(4).hex()}
    spec.update(overrides)
    return base64.b64encode(b"\xff\xd8\xff" + json.dumps(spec).encode()).decode()


def frames_for(steps: list[str], who: int = 1) -> list[str]:
    return [frame(step, who) for step in steps]


class FakeEngine:
    def analyse(self, data: bytes) -> FrameResult:
        if not data.startswith(b"\xff\xd8\xff"):
            raise ValueError("unreadable")
        spec = json.loads(data[3:])
        observation = Observation(
            faces=spec["faces"], face_width_ratio=spec["width"], brightness=spec["brightness"], sharpness=spec["sharpness"],
            yaw=spec["yaw"], pitch=spec["pitch"], digest=spec.get("digest") or spec["n"],
        )
        embedding = person(spec["who"]) if spec["faces"] == 1 else None
        if embedding is not None and spec.get("noise"):
            embedding = embedding + np.random.default_rng(7).normal(scale=spec["noise"], size=128).astype(np.float32)
            embedding = embedding / np.linalg.norm(embedding)
        return FrameResult(observation, embedding)


def settings(**overrides) -> Settings:
    values = dict(
        enabled=True, environment="test", mongo_uri="", template_key=b"k" * 32, ticket_secret="t" * 40,
        identity_url="http://identity.invalid", model_dir="models", match_threshold=0.363, consistency_threshold=0.30,
        turn_threshold=0.22, centre_threshold=0.12, pitch_threshold=0.12, retention_days=730, dpia_reference="",
        pad_reference="", step_up_required=False, cors_origins=(),
    )
    values.update(overrides)
    return Settings(**values)
