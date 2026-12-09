"""Runs the real OpenCV models (present in the image) on images without a face and on tampered model files."""

import shutil

import cv2
import numpy as np
import pytest

from app.models import MODELS, ModelIntegrityError, verify_models
from app.vision import FaceEngine, UnreadableImageError

MODEL_DIR = "/app/models"
pytestmark = pytest.mark.skipif(not all((__import__("pathlib").Path(MODEL_DIR) / m.name).is_file() for m in MODELS), reason="model files are fetched at image build")


def jpeg(image) -> bytes:
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


def test_models_pass_their_integrity_check():
    assert set(verify_models(MODEL_DIR)) == {"detector", "recognizer"}


def test_an_altered_model_is_refused(tmp_path):
    for model in MODELS:
        shutil.copyfile(f"{MODEL_DIR}/{model.name}", tmp_path / model.name)
    with (tmp_path / MODELS[1].name).open("r+b") as handle:
        handle.seek(1000)
        handle.write(b"\x00\x01\x02")
    with pytest.raises(ModelIntegrityError, match="SHA-256"):
        FaceEngine(str(tmp_path))


def test_no_face_in_blank_or_noise_images():
    engine = FaceEngine(MODEL_DIR)
    blank = np.full((480, 640, 3), 128, np.uint8)
    noise = np.random.default_rng(1).integers(0, 255, (240, 320, 3), dtype=np.uint8)
    for image in (blank, noise):
        result = engine.analyse(jpeg(image))
        assert result.observation.faces == 0 and result.embedding is None


@pytest.mark.parametrize("data", [b"", b"GIF89a....", b"\xff\xd8\xff" + b"\x00" * 50, b"\xff\xd8\xff" + b"\x00" * 130_000])
def test_bad_frames_are_refused(data):
    with pytest.raises(UnreadableImageError):
        FaceEngine.decode(data)


def test_tiny_and_huge_images_are_refused():
    with pytest.raises(UnreadableImageError):
        FaceEngine.decode(jpeg(np.zeros((100, 100, 3), np.uint8)))
    with pytest.raises(UnreadableImageError):
        FaceEngine.decode(jpeg(np.zeros((1400, 200, 3), np.uint8)))
