"""Model provider boundary; no calls occur until an explicit caller invokes it."""

from __future__ import annotations

import base64
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ModelReply:
    text: str | None = None
    tool_calls: tuple[dict[str, Any], ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = "unknown"
    provider: str = "unknown"
    finish_reason: str | None = None
    error: str | None = None
    assistant_message: dict[str, Any] | None = None
    attempts: int = 1
    retries: int = 0


class DailyQuotaExceeded(RuntimeError):
    """Raised when the configured local daily request cap is exhausted."""


class ModelProvider(Protocol):
    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        image_paths: tuple[Path, ...] = (),
        max_output_tokens: int = 1200,
    ) -> ModelReply: ...

    def estimate_max_cost(self, input_chars: int, max_output_tokens: int) -> float | None: ...


PROVIDER_ENV_KEYS = {
    "FAIRSHARE_API_KEY", "FAIRSHARE_API_BASE_URL", "FAIRSHARE_MODEL",
    "FAIRSHARE_INPUT_COST_PER_MILLION_USD", "FAIRSHARE_OUTPUT_COST_PER_MILLION_USD",
    "FAIRSHARE_RPM", "FAIRSHARE_TPM", "FAIRSHARE_RPD", "FAIRSHARE_MAX_RETRIES", "FAIRSHARE_USAGE_PATH",
}

GEMINI_FREE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_FREE_MODELS = {"gemini-3.5-flash-lite"}


def load_local_provider_env(path: str | Path) -> None:
    """Load literal FAIRSHARE key/value lines without evaluating shell syntax."""
    config = Path(path)
    if not config.is_file():
        return
    for raw_line in config.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key not in PROVIDER_ENV_KEYS or key in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        os.environ[key] = value


@dataclass
class OpenAICompatibleProvider:
    """Small configurable chat-completions client with strict time/size bounds."""

    base_url: str
    api_key: str
    model: str
    input_cost_per_million_usd: float | None = None
    output_cost_per_million_usd: float | None = None
    timeout_seconds: int = 45
    max_image_bytes: int = 5_000_000
    provider_name: str = "openai-compatible"
    rpm: int | None = None
    tpm: int | None = None
    rpd: int | None = None
    max_retries: int = 3
    usage_path: Path | None = None

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "OpenAICompatibleProvider":
        if env_file is not None:
            load_local_provider_env(env_file)
        key = os.environ.get("FAIRSHARE_API_KEY", "")
        base_url = os.environ.get("FAIRSHARE_API_BASE_URL", "")
        model = os.environ.get("FAIRSHARE_MODEL", "")
        if not key or not base_url or not model:
            raise RuntimeError("Set FAIRSHARE_API_KEY, FAIRSHARE_API_BASE_URL, and FAIRSHARE_MODEL")
        def price(name: str) -> float | None:
            value = os.environ.get(name)
            return float(value) if value else None
        provider = cls(
            base_url=base_url.rstrip("/"),
            api_key=key,
            model=model,
            input_cost_per_million_usd=price("FAIRSHARE_INPUT_COST_PER_MILLION_USD"),
            output_cost_per_million_usd=price("FAIRSHARE_OUTPUT_COST_PER_MILLION_USD"),
            provider_name="gemini-free",
            rpm=_positive_int_env("FAIRSHARE_RPM"),
            tpm=_positive_int_env("FAIRSHARE_TPM"),
            rpd=_positive_int_env("FAIRSHARE_RPD"),
            max_retries=int(os.environ.get("FAIRSHARE_MAX_RETRIES", "3")),
            usage_path=Path(os.environ.get("FAIRSHARE_USAGE_PATH", ".cache/gemini-usage.json")),
        )
        provider._validate_free_tier()
        return provider

    def _validate_free_tier(self) -> None:
        if self.base_url.rstrip("/") != GEMINI_FREE_BASE_URL:
            raise ValueError("Gemini free-tier mode requires the verified OpenAI-compatible endpoint")
        if self.model not in GEMINI_FREE_MODELS:
            raise ValueError("Model is not in the explicitly verified Gemini free-tier allowlist")
        if self.input_cost_per_million_usd != 0 or self.output_cost_per_million_usd != 0:
            raise ValueError("Gemini free-tier mode requires both configured token costs to be zero")
        if not 0 <= self.max_retries <= 8:
            raise ValueError("FAIRSHARE_MAX_RETRIES must be between 0 and 8")

    @staticmethod
    def _day_key() -> str:
        return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()

    def _throttle(self, token_estimate: int) -> None:
        """Persist local limits; absent dashboard limits stay unbounded, not guessed."""
        if self.usage_path is None:
            return
        path = Path(self.usage_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        now = time.time()
        try:
            state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            state = {}
        day = self._day_key()
        if state.get("day") != day:
            state = {"day": day, "requests_today": 0, "recent": []}
        recent = [item for item in state.get("recent", []) if now - float(item[0]) < 60]
        if self.rpd is not None and int(state.get("requests_today", 0)) >= self.rpd:
            raise DailyQuotaExceeded("Configured local RPD limit reached")
        if self.tpm is not None and token_estimate > self.tpm:
            raise DailyQuotaExceeded("Single request exceeds configured local TPM")
        wait_for = 0.0
        if self.rpm is not None and len(recent) >= self.rpm:
            wait_for = max(wait_for, 60 - (now - float(recent[0][0])))
        recent_tokens = sum(int(item[1]) for item in recent)
        if self.tpm is not None and recent_tokens + token_estimate > self.tpm and recent:
            wait_for = max(wait_for, 60 - (now - float(recent[0][0])))
        if wait_for > 0:
            time.sleep(wait_for)
            self._throttle(token_estimate)
            return
        recent.append([now, token_estimate])
        state["recent"] = recent
        state["requests_today"] = int(state.get("requests_today", 0)) + 1
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, path)

    def estimate_max_cost(self, input_chars: int, max_output_tokens: int) -> float | None:
        if self.input_cost_per_million_usd is None or self.output_cost_per_million_usd is None:
            return None
        estimated_input_tokens = max(1, (max(0, input_chars) + 3) // 4)
        return (
            estimated_input_tokens * self.input_cost_per_million_usd
            + max_output_tokens * self.output_cost_per_million_usd
        ) / 1_000_000

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        image_paths: tuple[Path, ...] = (),
        max_output_tokens: int = 1200,
    ) -> ModelReply:
        endpoint = urlsplit(self.base_url)
        loopback = endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
        if endpoint.scheme != "https" and not (endpoint.scheme == "http" and loopback):
            raise ValueError("Model endpoint must use HTTPS or loopback HTTP")
        if endpoint.username or endpoint.password or not endpoint.hostname:
            raise ValueError("Model endpoint must not embed credentials")
        if self.provider_name == "gemini-free":
            self._validate_free_tier()
        if not 1 <= max_output_tokens <= 4000:
            raise ValueError("max_output_tokens is outside the allowed range")
        payload_messages = json.loads(json.dumps(messages))
        if image_paths:
            if not payload_messages or payload_messages[-1].get("role") != "user":
                raise ValueError("Images can only be attached to the current user message")
            content = payload_messages[-1].get("content")
            if not isinstance(content, str):
                raise ValueError("Expected text user content before adding images")
            blocks: list[dict[str, Any]] = [{"type": "text", "text": content}]
            for path in image_paths[:4]:
                if path.stat().st_size > self.max_image_bytes:
                    raise ValueError("Creative image exceeds configured size limit")
                suffix = path.suffix.lower()
                mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(suffix)
                if mime is None:
                    raise ValueError("Only validated raster images can be sent to the model")
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                blocks.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
            payload_messages[-1]["content"] = blocks
        body: dict[str, Any] = {
            "model": self.model,
            "messages": payload_messages,
            "max_tokens": max_output_tokens,
            "temperature": 0,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        data = json.dumps(body).encode("utf-8")
        if len(data) > 12_000_000:
            raise ValueError("Model request exceeds the configured payload limit")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=data,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        attempts = 0
        self.last_attempts = 0
        self.last_retries = 0
        estimated_tokens = max(1, (len(data) + 3) // 4) + max_output_tokens
        while True:
            self._throttle(estimated_tokens)
            attempts += 1
            self.last_attempts = attempts
            self.last_retries = attempts - 1
            try:
                import certifi
                context = ssl.create_default_context(cafile=certifi.where())
                with urllib.request.urlopen(request, timeout=self.timeout_seconds, context=context) as response:
                    raw = response.read(16_000_001)
                if len(raw) > 16_000_000:
                    raise RuntimeError("Model response exceeds configured size limit")
                result = json.loads(raw)
                break
            except urllib.error.HTTPError as exc:
                # Inspect only transient-limit detail; never expose response content.
                detail = exc.read(4096).decode("utf-8", "ignore").lower() if exc.code == 429 else ""
                if exc.code != 429:
                    raise RuntimeError(f"Model provider returned HTTP {exc.code}") from None
                if any(word in detail for word in ("perday", "per_day", "daily", "requests_per_day")):
                    raise DailyQuotaExceeded("Gemini daily quota exhausted; checkpoint and resume after reset") from None
                if attempts > self.max_retries:
                    raise RuntimeError("Model provider returned HTTP 429 after bounded retries") from None
                try:
                    delay = min(30.0, max(0.0, float(exc.headers.get("Retry-After", ""))))
                except (TypeError, ValueError):
                    delay = min(30.0, 2 ** (attempts - 1))
                time.sleep(delay)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Model provider request failed: {type(exc).__name__}") from None
        choice = (result.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except json.JSONDecodeError:
                arguments = None
            calls.append({"id": call.get("id"), "name": function.get("name"), "arguments": arguments})
        usage = result.get("usage") or {}
        return ModelReply(
            text=message.get("content"),
            tool_calls=tuple(calls),
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            model=str(result.get("model") or self.model),
            provider=self.provider_name,
            finish_reason=choice.get("finish_reason"),
            assistant_message=message,
            attempts=attempts,
            retries=attempts - 1,
        )


def _positive_int_env(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value < 1:
        raise ValueError(f"{name} must be a positive integer or blank")
    return value


@dataclass
class ScriptedProvider:
    """Test provider; returns pre-scripted replies and makes no network calls."""

    replies: list[ModelReply]
    input_cost_per_million_usd: float = 0.0
    output_cost_per_million_usd: float = 0.0
    calls: list[dict[str, Any]] = field(default_factory=list)

    def estimate_max_cost(self, input_chars: int, max_output_tokens: int) -> float | None:
        return ((input_chars + 3) // 4 * self.input_cost_per_million_usd + max_output_tokens * self.output_cost_per_million_usd) / 1_000_000

    def complete(self, messages, tools, *, image_paths=(), max_output_tokens=1200) -> ModelReply:
        self.calls.append({"messages": messages, "tools": tools, "image_paths": image_paths, "max_output_tokens": max_output_tokens})
        if not self.replies:
            raise RuntimeError("Scripted provider has no reply")
        return self.replies.pop(0)
