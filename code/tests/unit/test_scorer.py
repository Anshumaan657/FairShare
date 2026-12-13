import csv
import json

from fairshare.scorer import OUTPUT_FIELDS, compare_plans, score_samples, write_mismatch_report


def row(case_id="x", *, amount=12, leftover=3, metric=4.5):
    return {
        "case_id": case_id,
        "allocations_json": json.dumps([{"ad_variant_id": "ad_1", "scope": {"scope_id": "scope_1"}, "allocation_usd": amount}]),
        "unallocated_budget_usd": str(leftover),
        "decision_metrics_json": json.dumps([
            {"ad_variant_id": "ad_1", "scope": {"scope_id": "scope_1"},
             "primary": {"name": "cost_per_outcome", "value": metric, "status": "confirmed"},
             "secondary": {"name": "return_rate", "value": 5, "status": "confirmed", "operator": "<=", "limit": 10, "meets_limit": True}}
        ]),
        "creative_recommendations_json": "[]",
        "comparisons_json": "[]",
        "evidence_refs_json": "[]",
        "rationale": "",
    }


def test_compare_plans_checks_allocation_leftover_and_key_metrics():
    expected = row()
    actual = row(amount=15, leftover=0, metric=6)
    differences = compare_plans(expected, actual)
    assert any("allocation amount" in value for value in differences)
    assert any("unallocated budget" in value for value in differences)
    assert any("primary value" in value for value in differences)


def test_scorer_reports_missing_samples_without_case_specific_logic(tmp_path):
    expected_path = tmp_path / "expected.csv"
    actual_path = tmp_path / "actual.csv"
    for path, rows in ((expected_path, [row("sample-a"), row("sample-b")]), (actual_path, [row("sample-a")] )):
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
    result = score_samples(actual_path, expected_path)
    assert result["passed"] == 1
    assert result["failed"] == 1
    assert result["verdicts"][1]["differences"] == ["missing output row"]
    report_path = tmp_path / "mismatches.md"
    write_mismatch_report(result, report_path, source_label="no-model-baseline")
    assert "sample-b" in report_path.read_text()
    assert "Plan source: no-model-baseline" in report_path.read_text()


def test_published_sample_is_parseable_and_compares_to_itself():
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    result = score_samples(root / "dataset/sample_output.csv", root / "dataset/sample_output.csv")
    assert result["sample_count"] == 37
    assert result["passed"] == 37
    assert result["failed"] == 0
