"""LLM providers. Only a locally hosted Ollama runtime is wired; anything else is NOT_CONFIGURED."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

DEFAULT_MODEL = "qwen2.5:1.5b"
MAX_OUTPUT_TOKENS = 400
CONTEXT_TOKENS = 4096
TIMEOUT_SECONDS = 25.0  # the gateway gives a proxied call 30 seconds


class AssistantUnavailableError(RuntimeError):
    """The model cannot answer. The reason is a code the UI shows; no answer is invented."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Provider(Protocol):
    name: str
    model: str

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]: ...

    def ready(self) -> bool: ...


@dataclass
class DisabledProvider:
    name: str = "none"
    model: str = ""

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
        raise AssistantUnavailableError("PROVIDER_NOT_CONFIGURED")

    def ready(self) -> bool:
        return False


class OllamaProvider:
    """Talks to an Ollama server on the internal network. No tools are ever offered to the model."""

    name = "ollama"

    def __init__(self, base_url: str, model: str, client: httpx.Client | None = None) -> None:
        self._url = base_url.rstrip("/")
        self.model = model
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)

    def complete(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(f"{self._url}/api/chat", json={
                "model": self.model, "messages": messages, "stream": False, "format": schema,
                "options": {"temperature": 0.1, "num_predict": MAX_OUTPUT_TOKENS, "num_ctx": CONTEXT_TOKENS},
            })
        except httpx.TimeoutException as error:
            raise AssistantUnavailableError("PROVIDER_TIMEOUT") from error
        except httpx.HTTPError as error:
            raise AssistantUnavailableError("PROVIDER_UNREACHABLE") from error
        if response.status_code == 429:
            raise AssistantUnavailableError("PROVIDER_RATE_LIMITED")
        if response.status_code == 404:
            raise AssistantUnavailableError("MODEL_NOT_INSTALLED")
        if response.status_code >= 400:
            raise AssistantUnavailableError("PROVIDER_ERROR")
        try:
            content = response.json()["message"]["content"]
            parsed = json.loads(content)
        except (ValueError, KeyError, TypeError) as error:
            raise AssistantUnavailableError("INVALID_MODEL_OUTPUT") from error
        if not isinstance(parsed, dict):
            raise AssistantUnavailableError("INVALID_MODEL_OUTPUT")
        return parsed

    def ready(self) -> bool:
        try:
            response = self._client.get(f"{self._url}/api/tags", timeout=3.0)
            names = {item.get("name") for item in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
        return self.model in names


def provider_from_environment() -> Provider:
    kind = os.getenv("SECURITY_ASSISTANT_PROVIDER", "none").strip().lower()
    if kind != "ollama":
        return DisabledProvider()
    url = os.getenv("SECURITY_ASSISTANT_URL", "").strip()
    if not url.startswith(("http://", "https://")):
        return DisabledProvider()
    return OllamaProvider(url, os.getenv("SECURITY_ASSISTANT_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL)
