"""Append-only, credential-free JSONL traces and model usage accounting."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def trace_filename(case_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", case_id)
    if not safe or safe in {".", ".."}:
        raise ValueError("Invalid case identifier")
    return f"{safe}.jsonl"


class TraceWriter:
    def __init__(self, trace_dir: str | Path, case_id: str):
        self.trace_dir = Path(trace_dir)
        self.path = self.trace_dir / trace_filename(case_id)

    def append(self, event: str, **fields: Any) -> None:
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **fields,
        }
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")


def usage_from_trace(trace_dir: str | Path) -> dict[str, Any]:
    totals: dict[str, dict[str, Any]] = {}
    for path in sorted(Path(trace_dir).glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("event") != "model_response":
                continue
            provider, model = str(event.get("provider", "unknown")), str(event.get("model", "unknown"))
            key = f"{provider}/{model}"
            row = totals.setdefault(key, {"provider": provider, "model": model, "calls": 0, "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0})
            row["calls"] += 1
            row["input_tokens"] += int(event.get("input_tokens", 0))
            row["output_tokens"] += int(event.get("output_tokens", 0))
            row["estimated_cost_usd"] += float(event.get("estimated_cost_usd") or 0)
    return {"models": list(totals.values()), "total_calls": sum(x["calls"] for x in totals.values()),
            "input_tokens": sum(x["input_tokens"] for x in totals.values()),
            "output_tokens": sum(x["output_tokens"] for x in totals.values()),
            "estimated_cost_usd": sum(x["estimated_cost_usd"] for x in totals.values())}
