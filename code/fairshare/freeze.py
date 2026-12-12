"""Prompt and model fingerprint used to gate a full scored run."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .agent import SYSTEM_PROMPT
from .evaluator import JUDGE_BATCH_SYSTEM_PROMPT


def manifest_for(model_identity: str) -> dict[str, str]:
    prompt_hash = hashlib.sha256((SYSTEM_PROMPT + "\n---JUDGE---\n" + JUDGE_BATCH_SYSTEM_PROMPT).encode()).hexdigest()
    return {"model_identity": model_identity, "prompt_sha256": prompt_hash}


def write_manifest(path: str | Path, model_identity: str) -> dict[str, str]:
    target = Path(path)
    manifest = manifest_for(model_identity)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return manifest


def assert_manifest(path: str | Path, model_identity: str) -> None:
    target = Path(path)
    if not target.is_file():
        raise ValueError("Full run blocked: complete the ten-case pilot and create its prompt/model freeze manifest first")
    try:
        saved: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Full run blocked: prompt/model freeze manifest is unreadable") from exc
    expected = manifest_for(model_identity)
    if saved.get("model_identity") != expected["model_identity"] or saved.get("prompt_sha256") != expected["prompt_sha256"]:
        raise ValueError("Full run blocked: current model or prompt differs from the frozen ten-case pilot")
