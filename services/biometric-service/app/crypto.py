"""AES-256-GCM sealing of face templates. Associated data binds a template to its user, version and model."""

from __future__ import annotations

import base64
import os

import numpy as np
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TEMPLATE_DIMENSIONS = 128


class TemplateIntegrityError(RuntimeError):
    pass


def _aad(user_id: str, version: int, model_id: str) -> bytes:
    return f"biometric-template|{user_id}|{version}|{model_id}".encode()


def seal(key: bytes, template: np.ndarray, *, user_id: str, version: int, model_id: str) -> str:
    vector = np.asarray(template, dtype=np.float32)
    if vector.shape != (TEMPLATE_DIMENSIONS,):
        raise ValueError("Template must be a 128-d vector.")
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, vector.tobytes(), _aad(user_id, version, model_id))
    return base64.b64encode(nonce + sealed).decode()


def open_sealed(key: bytes, blob: str, *, user_id: str, version: int, model_id: str) -> np.ndarray:
    try:
        raw = base64.b64decode(blob, validate=True)
        plain = AESGCM(key).decrypt(raw[:12], raw[12:], _aad(user_id, version, model_id))
    except (InvalidTag, ValueError) as error:
        raise TemplateIntegrityError("Stored template failed its integrity check.") from error
    vector = np.frombuffer(plain, dtype=np.float32)
    if vector.shape != (TEMPLATE_DIMENSIONS,):
        raise TemplateIntegrityError("Stored template has the wrong size.")
    return vector
