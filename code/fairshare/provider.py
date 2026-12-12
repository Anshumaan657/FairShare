"""Model provider boundary; no calls occur until an explicit caller invokes it."""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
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
}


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
        return cls(
            base_url=base_url.rstrip("/"),
            api_key=key,
            model=model,
            input_cost_per_million_usd=price("FAIRSHARE_INPUT_COST_PER_MILLION_USD"),
            output_cost_per_million_usd=price("FAIRSHARE_OUTPUT_COST_PER_MILLION_USD"),
        )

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
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read(16_000_001)
            if len(raw) > 16_000_000:
                raise RuntimeError("Model response exceeds configured size limit")
            result = json.loads(raw)
        except urllib.error.HTTPError as exc:
            # Do not expose response body or authorization headers in errors/traces.
            raise RuntimeError(f"Model provider returned HTTP {exc.code}") from None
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
        )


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
