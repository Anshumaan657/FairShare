"""Data-driven resume priority for cases that need validated model-extracted terms."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .terms import requires_test_budget_requirement
from .tracing import trace_filename
from evaluation.pilot_selection import SLOT_REQUIREMENT, request_complexity


def _saved_terms(trace_dir: Path, case_id: str) -> set[str]:
    path = trace_dir / trace_filename(case_id)
    if not path.is_file():
        return set()
    terms: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "validated_final":
            terms = {str(item.get("kind")) for item in event.get("valid_terms", [])
                     if isinstance(item, dict)}
    return terms


def resume_priority(row: dict[str, Any], trace_dir: str | Path,
                    fallback_failure_ids: set[str] | None = None) -> tuple[int, int, int, str]:
    """Rank unresolved fallback/term cases first, then use the established complexity score."""
    case_id = str(row.get("case_id", ""))
    terms = _saved_terms(Path(trace_dir), case_id)
    needs_budget_term = requires_test_budget_requirement(str(row.get("question", "")))
    needs_slot_term = bool(SLOT_REQUIREMENT.search(str(row.get("question", ""))))
    unresolved_terms = (needs_budget_term and "test_budget_requirement" not in terms) or (
        needs_slot_term and "test_slot_option" not in terms)
    fallback_failure = case_id in (fallback_failure_ids or set())
    bucket = 0 if fallback_failure and unresolved_terms else 1 if unresolved_terms else 2
    score, length, tie = request_complexity(row)
    return bucket, -score, -length, tie


def unresolved_fallback_term_cases(requests: list[dict[str, Any]], fallback_trace_dir: str | Path) -> set[str]:
    """Find no-model fallback cases whose request language requires model-extracted terms."""
    result = set()
    traces = Path(fallback_trace_dir)
    for row in requests:
        case_id = str(row.get("case_id", ""))
        requires_term = requires_test_budget_requirement(str(row.get("question", ""))) or bool(
            SLOT_REQUIREMENT.search(str(row.get("question", ""))))
        if requires_term and not _saved_terms(traces, case_id):
            result.add(case_id)
    return result
