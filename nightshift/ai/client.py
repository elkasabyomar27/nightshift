"""A tiny client for chat models that speak the OpenAI-compatible protocol.

Supports free tiers (Gemini, Groq) and local models (Ollama). Model names on free tiers
change often, so unless one is set we ask the provider what it offers today.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

Message = dict[str, Any]


class ModelError(RuntimeError):
    """The model could not be used. Callers fall back to the built-in investigator."""


class Unavailable(ModelError):
    """This model is overloaded or no longer offered. Another one may work."""


class ChatModel(Protocol):
    @property
    def name(self) -> str: ...

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message: ...


@dataclass(frozen=True, slots=True)
class Provider:
    label: str
    base_url: str
    key_variable: str
    prefer: tuple[str, ...]  # patterns, best first
    avoid: str = r"image|tts|audio|live|embed|whisper|guard|vision|thinking|preview|exp"


PROVIDERS: tuple[Provider, ...] = (
    Provider(
        "Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        (r"^gemini-flash-latest$", r"^gemini-[\d.]+-flash$", r"^gemini-[\d.]+-flash-lite$", r"flash"),
    ),
    Provider(
        "Groq",
        "https://api.groq.com/openai/v1",
        "GROQ_API_KEY",
        (r"gpt-oss-120b", r"llama-.*70b", r"gpt-oss", r"llama"),
    ),
)


@dataclass
class OpenAICompatibleModel:
    label: str
    base_url: str
    model: str
    key: str = ""
    timeout: float = 30.0
    #: Tried in turn when a model is overloaded or gone. Never used to get around a rate limit.
    spares: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return f"{self.label} {self.model}"

    def reply(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        while True:
            try:
                return self._ask(messages, tools)
            except Unavailable:
                if not self.spares:
                    raise
                self.model, self.spares = self.spares[0], self.spares[1:]

    def _ask(self, messages: list[Message], tools: list[dict[str, Any]]) -> Message:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0.1}
        if tools:
            body["tools"] = tools
        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                headers=_auth(self.key),
                json=body,
                timeout=self.timeout,
            )
            response.raise_for_status()
            message: Message = response.json()["choices"][0]["message"]
        except httpx.HTTPStatusError as error:
            code = error.response.status_code
            kind = Unavailable if code in (404, 500, 503) else ModelError
            raise kind(f"{self.label} answered {code}") from error
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as error:
            raise ModelError(f"{self.label} failed: {type(error).__name__}") from error
        return message


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def choose_model(provider: Provider, offered: list[str]) -> str:
    return choose_models(provider, offered)[0]


def choose_models(provider: Provider, offered: list[str]) -> list[str]:
    """The best offered model for each preference, best first."""
    names = [n.removeprefix("models/") for n in offered]
    usable = [n for n in names if not re.search(provider.avoid, n)]
    found: list[str] = []
    for pattern in provider.prefer:
        matches = sorted((n for n in usable if re.search(pattern, n)), reverse=True)
        found += [n for n in matches if n not in found][:1]
    if found:
        return found
    raise ModelError(f"{provider.label} offers no suitable model; set NIGHTSHIFT_MODEL")


def find_model(env: Mapping[str, str] = os.environ) -> ChatModel | None:
    """The model configured in the environment, or None. No key means no network traffic."""
    wanted = env.get("NIGHTSHIFT_MODEL", "")
    if local := env.get("OLLAMA_MODEL"):
        return OpenAICompatibleModel("Ollama", "http://localhost:11434/v1", local, timeout=120)
    for provider in PROVIDERS:
        key = env.get(provider.key_variable, "").strip()
        if not key:
            continue
        spares: tuple[str, ...] = ()
        if not wanted:
            try:
                response = httpx.get(f"{provider.base_url}/models", headers=_auth(key), timeout=10)
                response.raise_for_status()
                offered = [m["id"] for m in response.json()["data"]]
            except (httpx.HTTPError, KeyError, ValueError) as error:
                raise ModelError(f"{provider.label} rejected the key or is offline") from error
            wanted, *others = choose_models(provider, offered)
            spares = tuple(others)
        return OpenAICompatibleModel(provider.label, provider.base_url, wanted, key, spares=spares)
    return None
