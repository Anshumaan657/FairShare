"""Compare generated sample plans to the supplied worked plans."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


NUMERIC_TOLERANCE = Decimal("0.011")
OUTPUT_FIELDS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _json_array(row: dict[str, str], field: str) -> list[dict[str, Any]]:
    value = json.loads(row[field])
    if not isinstance(value, list):
        raise ValueError(f"{field} must contain a JSON array")
    return value


def _amount(value: Any) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid amount: {value}") from exc
    if not result.is_finite():
        raise ValueError("Amounts must be finite")
    return result


def _allocation_map(row: dict[str, str]) -> dict[tuple[str, str], Decimal]:
    allocations: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for entry in _json_array(row, "allocations_json"):
        key = (str(entry.get("ad_variant_id")), str((entry.get("scope") or {}).get("scope_id")))
        allocations[key] += _amount(entry.get("allocation_usd"))
    return dict(allocations)


def _metric_map(row: dict[str, str]) -> dict[tuple[str, str, str], dict[str, Any]]:
    metrics = {}
    for entry in _json_array(row, "decision_metrics_json"):
        key = (
            str(entry.get("ad_variant_id")),
            str((entry.get("scope") or {}).get("scope_id")),
            str((entry.get("primary") or {}).get("name")),
        )
        metrics[key] = entry
    return metrics


def compare_plans(expected: dict[str, str], actual: dict[str, str]) -> list[str]:
    differences: list[str] = []
    expected_allocations = _allocation_map(expected)
    actual_allocations = _allocation_map(actual)
    for key in sorted(set(expected_allocations) | set(actual_allocations)):
        wanted = expected_allocations.get(key)
        got = actual_allocations.get(key)
        label = f"{key[0]}@{key[1]}"
        if wanted is None:
            differences.append(f"unexpected funded option {label}: ${got}")
        elif got is None:
            differences.append(f"missing funded option {label}: expected ${wanted}")
        elif abs(wanted - got) > NUMERIC_TOLERANCE:
            differences.append(f"allocation amount differs for {label}: expected ${wanted}, got ${got}")

    expected_left = _amount(expected["unallocated_budget_usd"])
    actual_left = _amount(actual["unallocated_budget_usd"])
    if abs(expected_left - actual_left) > NUMERIC_TOLERANCE:
        differences.append(f"unallocated budget differs: expected ${expected_left}, got ${actual_left}")

    expected_metrics, actual_metrics = _metric_map(expected), _metric_map(actual)
    for key in sorted(set(expected_metrics) | set(actual_metrics)):
        label = f"{key[0]}@{key[1]}:{key[2]}"
        ref, got = expected_metrics.get(key), actual_metrics.get(key)
        if ref is None:
            differences.append(f"unexpected key metric {label}")
            continue
        if got is None:
            differences.append(f"missing key metric {label}")
            continue
        for group in ("primary", "secondary"):
            left, right = ref.get(group) or {}, got.get(group) or {}
            for field in ("name", "status", "operator", "limit", "meets_limit"):
                if field in left and left.get(field) != right.get(field):
                    differences.append(f"{group} {field} differs for {label}: expected {left.get(field)!r}, got {right.get(field)!r}")
            left_value, right_value = left.get("value"), right.get("value")
            if left_value is None or right_value is None:
                if left_value != right_value:
                    differences.append(f"{group} value/status differs for {label}: expected {left_value!r}, got {right_value!r}")
            elif abs(_amount(left_value) - _amount(right_value)) > NUMERIC_TOLERANCE:
                differences.append(f"{group} value differs for {label}: expected {left_value}, got {right_value}")
    return differences


def score_samples(actual_csv: str | Path, sample_csv: str | Path) -> dict[str, Any]:
    def load(path: str | Path) -> dict[str, dict[str, str]]:
        with Path(path).open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != OUTPUT_FIELDS:
                raise ValueError(f"Unexpected output header in {path}")
            return {row["case_id"]: row for row in reader}

    actual, expected = load(actual_csv), load(sample_csv)
    verdicts = []
    for case_id in sorted(expected):
        row = actual.get(case_id)
        differences = ["missing output row"] if row is None else compare_plans(expected[case_id], row)
        verdicts.append({"case_id": case_id, "passed": not differences, "differences": differences})
    extra_cases = sorted(set(actual) - set(expected))
    return {
        "sample_count": len(expected),
        "passed": sum(v["passed"] for v in verdicts),
        "failed": sum(not v["passed"] for v in verdicts),
        "extra_case_ids": extra_cases,
        "verdicts": verdicts,
    }


def write_mismatch_report(result: dict[str, Any], path: str | Path, *, source_label: str | None = None) -> None:
    lines = ["# Sample mismatch report", "", f"Passed: {result['passed']}/{result['sample_count']}"]
    if source_label:
        safe_label = str(source_label).replace("\r", " ").replace("\n", " ")
        lines.append(f"Plan source: {safe_label}")
    lines.append("")
    failures = [item for item in result["verdicts"] if not item["passed"]]
    if not failures:
        lines.append("All sample plans match the reference on funded options, amounts, leftover budget, and key metrics.")
    else:
        for item in failures:
            case_id = str(item["case_id"]).replace("\r", " ").replace("\n", " ").replace("`", "\\`")
            lines.append(f"## `{case_id}`")
            for reason in item["differences"]:
                safe = str(reason).replace("\r", " ").replace("\n", " ")
                safe = safe.replace("\\", "\\\\").replace("`", "\\`").replace("|", "\\|")
                lines.append(f"- {safe}")
            lines.append("")
    Path(path).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
