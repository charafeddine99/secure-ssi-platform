"""OpenCV YuNet detection and SFace recognition. Frames are decoded in memory and never written anywhere."""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass

import cv2
import numpy as np

from app.liveness import Observation
from app.models import verify_models

MAX_FRAME_BYTES = 120_000
MIN_SIDE, MAX_SIDE = 160, 1280
_JPEG = b"\xff\xd8\xff"
_PNG = b"\x89PNG\r\n\x1a\n"


class UnreadableImageError(ValueError):
    pass


@dataclass(frozen=True)
class FrameResult:
    observation: Observation
    embedding: np.ndarray | None  # unit vector of the single face, else None


def _pose(face: np.ndarray) -> tuple[float, float]:
    """Yaw and pitch from the five YuNet landmarks (subject right eye, left eye, nose, right and left mouth corner)."""
    right_eye, left_eye, nose = face[4:6], face[6:8], face[8:10]
    mouth = (face[10:12] + face[12:14]) / 2
    eyes = (right_eye + left_eye) / 2
    inter_eye = float(np.linalg.norm(left_eye - right_eye))
    eye_to_mouth = float(mouth[1] - eyes[1])
    if inter_eye < 1e-3 or eye_to_mouth < 1e-3:
        return 0.0, 0.0
    # Camera images are not mirrored: a head turned toward the user's own left moves the nose to image right.
    yaw = float((nose[0] - eyes[0]) / inter_eye)
    pitch = float((nose[1] - eyes[1]) / eye_to_mouth - 0.5)
    return yaw, pitch


class FaceEngine:
    """Not thread-safe underneath, so every call holds one lock; a request is a few frames."""

    def __init__(self, model_dir: str) -> None:
        paths = verify_models(model_dir)
        self._detector = cv2.FaceDetectorYN.create(str(paths["detector"]), "", (320, 320), 0.8, 0.3, 50)
        self._recognizer = cv2.FaceRecognizerSF.create(str(paths["recognizer"]), "")
        self._lock = threading.Lock()

    @staticmethod
    def decode(data: bytes) -> np.ndarray:
        if not data or len(data) > MAX_FRAME_BYTES or not (data.startswith(_JPEG) or data.startswith(_PNG)):
            raise UnreadableImageError("Frame must be a JPEG or PNG under 120 kB.")
        image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise UnreadableImageError("Frame could not be decoded.")
        height, width = image.shape[:2]
        if not (MIN_SIDE <= width <= MAX_SIDE and MIN_SIDE <= height <= MAX_SIDE):
            raise UnreadableImageError("Frame size is outside 160-1280 px.")
        return image

    def analyse(self, data: bytes) -> FrameResult:
        image = self.decode(data)
        digest = hashlib.sha256(data).hexdigest()
        height, width = image.shape[:2]
        with self._lock:
            self._detector.setInputSize((width, height))
            _, faces = self._detector.detect(image)
            faces = faces if faces is not None else np.empty((0, 15), dtype=np.float32)
            if len(faces) != 1:
                return FrameResult(Observation(faces=len(faces), digest=digest), None)
            face = faces[0]
            aligned = self._recognizer.alignCrop(image, face)
            feature = self._recognizer.feature(aligned).flatten().astype(np.float32)
        x, y, w, h = (int(round(v)) for v in face[:4])
        x0, y0 = max(0, x), max(0, y)
        crop = cv2.cvtColor(image[y0 : max(y0 + 1, y + h), x0 : max(x0 + 1, x + w)], cv2.COLOR_BGR2GRAY)
        yaw, pitch = _pose(face)
        norm = float(np.linalg.norm(feature))
        return FrameResult(
            Observation(
                faces=1,
                face_width_ratio=float(w) / width,
                brightness=float(crop.mean()) if crop.size else 0.0,
                sharpness=float(cv2.Laplacian(crop, cv2.CV_64F).var()) if crop.size else 0.0,
                yaw=yaw,
                pitch=pitch,
                digest=digest,
            ),
            feature / norm if norm > 0 else None,
        )


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))
