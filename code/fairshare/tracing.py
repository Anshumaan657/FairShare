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
    total_attempts = total_retries = judge_calls = judge_retries = judge_batches = 0
    judge_case_submissions = judge_parse_retry_requests = judge_single_case_fallback_calls = 0
    judge_parse_attempts = 0
    parse_failure_groups: set[str] = set()
    judged_case_ids: set[str] = set()
    agent_calls = judge_completed_calls = 0
    agent_input_tokens = agent_output_tokens = judge_input_tokens = judge_output_tokens = 0
    for path in sorted(Path(trace_dir).glob("*.jsonl")):
        responded_batch_ids: set[str] = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            event_name = event.get("event")
            batch_id = str(event.get("batch_id", ""))
            already_responded = event_name == "judge_error" and batch_id in responded_batch_ids
            if event_name in {"model_response", "model_error"}:
                total_attempts += int(event.get("attempts", 1 if event_name == "model_response" else 0))
                total_retries += int(event.get("retries", 0))
            elif event_name == "judge_error" and not already_responded:
                total_attempts += int(event.get("attempts", 0))
                total_retries += int(event.get("retries", 0))
            if event_name == "judge_batch_request":
                judge_batches += 1
                case_ids = event.get("case_ids", [])
                judge_case_submissions += len(case_ids) if isinstance(case_ids, list) else 0
                judge_parse_retry_requests += int(bool(event.get("parse_retry_of")))
                judge_single_case_fallback_calls += int(event.get("request_kind") == "single_case_parse_fallback")
            if event_name == "model_response" and event.get("phase") == "judge_batch":
                responded_batch_ids.add(batch_id)
            if event_name == "judge_error" and event.get("phase") == "judge_batch":
                if event.get("failure_kind") == "parse" or (event.get("error") == "ValueError" and already_responded):
                    judge_parse_attempts += 1
                    ids = event.get("case_ids", [])
                    group = "cases:" + ",".join(sorted(str(value) for value in ids))
                    parse_failure_groups.add(group)
            if event_name == "judge_batch_verdicts":
                verdicts = event.get("verdicts", {})
                if isinstance(verdicts, dict):
                    judged_case_ids.update(case_id for case_id, verdict in verdicts.items()
                                           if isinstance(verdict, dict) and verdict.get("status") == "judged")
            if event_name == "model_response" and event.get("phase") in {"judge", "judge_batch"}:
                judge_calls += int(event.get("attempts", 1))
                judge_retries += int(event.get("retries", 0))
                judge_completed_calls += 1
                judge_input_tokens += int(event.get("input_tokens", 0))
                judge_output_tokens += int(event.get("output_tokens", 0))
            elif event_name == "judge_error" and not already_responded:
                judge_calls += int(event.get("attempts", 0))
                judge_retries += int(event.get("retries", 0))
            elif event_name == "model_response":
                agent_calls += 1
                agent_input_tokens += int(event.get("input_tokens", 0))
                agent_output_tokens += int(event.get("output_tokens", 0))
            if event_name != "model_response":
                continue
            provider, model = str(event.get("provider", "unknown")), str(event.get("model", "unknown"))
            key = f"{provider}/{model}"
            row = totals.setdefault(key, {"provider": provider, "model": model, "calls": 0, "attempts": 0, "retries": 0, "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0})
            row["calls"] += 1
            row["attempts"] += int(event.get("attempts", 1))
            row["retries"] += int(event.get("retries", 0))
            row["input_tokens"] += int(event.get("input_tokens", 0))
            row["output_tokens"] += int(event.get("output_tokens", 0))
            row["estimated_cost_usd"] += float(event.get("estimated_cost_usd") or 0)
    return {"models": list(totals.values()), "total_calls": sum(x["calls"] for x in totals.values()),
            "total_attempts": total_attempts, "total_retries": total_retries,
            "judge_calls": judge_calls, "judge_retries": judge_retries,
            "judge_batches": judge_batches, "judge_cases": len(judged_case_ids),
            "judge_case_submissions": judge_case_submissions,
            "judge_parse_attempts": judge_parse_attempts,
            "judge_parse_failure_groups": len(parse_failure_groups),
            "judge_parse_retry_requests": judge_parse_retry_requests,
            "judge_single_case_fallback_calls": judge_single_case_fallback_calls,
            "agent_calls": agent_calls, "judge_completed_calls": judge_completed_calls,
            "agent_attempts": max(0, total_attempts - judge_calls),
            "agent_retries": max(0, total_retries - judge_retries),
            "agent_input_tokens": agent_input_tokens, "agent_output_tokens": agent_output_tokens,
            "judge_input_tokens": judge_input_tokens, "judge_output_tokens": judge_output_tokens,
            "input_tokens": sum(x["input_tokens"] for x in totals.values()),
            "output_tokens": sum(x["output_tokens"] for x in totals.values()),
            "estimated_cost_usd": sum(x["estimated_cost_usd"] for x in totals.values())}
