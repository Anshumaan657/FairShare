from pathlib import Path

from fairshare.evaluator import _deterministic_check, evaluate_run
from fairshare.planning import create_plan
from fairshare.store import EvidenceStore
from main import _write_output


ROOT = Path(__file__).resolve().parents[3]


def test_whole_agent_checks_validate_case26_budget_caps_and_secondary_limit(tmp_path):
    store = EvidenceStore(ROOT)
    evidence = store.get_case_evidence("case_26", samples=True)
    row = create_plan(evidence, [], None)
    verdict = _deterministic_check(evidence["request"], evidence, row, traces=tmp_path)
    assert verdict["evidence"] is True
    assert verdict["reasoning"] is True
    assert verdict["decision"] is True
    assert verdict["issues"] == []


def test_whole_agent_evaluator_flags_budget_and_secondary_violations(tmp_path):
    store = EvidenceStore(ROOT)
    evidence = store.get_case_evidence("case_26", samples=True)
    row = create_plan(evidence, [], None)
    row["allocations_json"][0]["allocation_usd"] += 1000
    funded = next(metric for metric in row["decision_metrics_json"]
                  if metric["ad_variant_id"] == "ad_117" and metric["scope"]["scope_id"] == "scope_70")
    funded["secondary"]["meets_limit"] = False
    verdict = _deterministic_check(evidence["request"], evidence, row, traces=tmp_path)
    assert verdict["decision"] is False
    assert any("reconcile" in issue for issue in verdict["issues"])
    assert any("secondary pass" in issue for issue in verdict["issues"])


def test_evaluator_can_report_a_targeted_scored_pilot_without_full_run_noise(tmp_path):
    store = EvidenceStore(ROOT)
    evidence = store.get_case_evidence("case_36")
    row = create_plan(evidence, [], None)
    output = tmp_path / "pilot.csv"
    _write_output(output, [row])
    result = evaluate_run(ROOT, output, trace_dir=tmp_path / "traces", evaluation_dir=tmp_path / "evaluation",
                          case_ids=["case_36"])
    assert result["request_count"] == 1
    assert len(result["verdicts"]) == 1
    report = (tmp_path / "evaluation" / "evaluation.md").read_text()
    assert "`case_36`" in report
    assert "Missing: 0; extra: 0; duplicate: 0" in report
