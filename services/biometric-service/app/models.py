"""Pinned model files. A missing or altered file stops the feature instead of degrading it."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelFile:
    role: str
    name: str
    sha256: str
    url: str
    license: str


DETECTOR = ModelFile(
    role="detector",
    name="face_detection_yunet_2023mar.onnx",
    sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    url="https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    license="MIT",
)
RECOGNIZER = ModelFile(
    role="recognizer",
    name="face_recognition_sface_2021dec.onnx",
    sha256="0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    url="https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    license="Apache-2.0",
)
MODELS = (DETECTOR, RECOGNIZER)
MODEL_ID = "yunet-2023mar+sface-2021dec"


class ModelIntegrityError(RuntimeError):
    def __init__(self, model: ModelFile, problem: str) -> None:
        super().__init__(f"{model.name}: {problem}")
        self.model = model
        self.problem = problem


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_models(directory: str | Path) -> dict[str, Path]:
    """Returns the verified paths by role, or raises for the first missing or altered file."""
    found: dict[str, Path] = {}
    for model in MODELS:
        path = Path(directory) / model.name
        if not path.is_file():
            raise ModelIntegrityError(model, "missing")
        if sha256_of(path) != model.sha256:
            raise ModelIntegrityError(model, "SHA-256 mismatch")
        found[model.role] = path
    return found
