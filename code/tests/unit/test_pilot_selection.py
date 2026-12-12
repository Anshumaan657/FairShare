from evaluation.pilot_selection import request_complexity, select_pilots
from evaluation.run_pilot import _save_case_usage


def test_dynamic_pilot_selects_four_slot_cases_and_varied_objectives():
    requests = []
    for index in range(12):
        slot = index < 6
        objective = "cost_per_outcome" if slot else ["net_value", "max_confirmed_outcomes", "cost_per_outcome"][index % 3]
        question = ("Design an A/B test slot requiring at least $20 per arm and inspect the video creative."
                    if slot else "Inspect the image and compare the campaign creative.")
        requests.append({"case_id": f"request_{index}", "campaign_id": f"campaign_{index}",
                         "objective": objective, "question": question})
    selected = select_pilots(requests)
    assert len(selected["two"]) == 2
    assert len(selected["ten"]) == 10
    assert sum(item["slot_requirement"] for item in selected["ten"]) == 4
    assert {item["objective"] for item in selected["ten"]} == {
        "cost_per_outcome", "net_value", "max_confirmed_outcomes",
    }


def test_full_run_complexity_rank_puts_constraint_dense_cases_first_without_ids():
    simple = {"case_id": "request-z", "objective": "cost_per_outcome", "question": "Fund the best ad."}
    hard = {"case_id": "request-a", "objective": "net_value", "question": "Compare two signed reservation blocks; apply pending settled limits, a per-arm slot capacity, full review days, and a return ceiling."}
    assert request_complexity(hard) > request_complexity(simple)


def test_case_usage_report_persists_attempts_retries_and_tokens(tmp_path):
    import json
    row = {"case_id": "case_a", "requests": 2, "retries": 1, "input_tokens": 10,
           "output_tokens": 5, "judge_requests": 1, "judge_retries": 0,
           "judge_input_tokens": 7, "judge_output_tokens": 2,
           "judge_batch_id": "judge-batch-0001", "judge_batch_size": 1}
    _save_case_usage(tmp_path, [row])
    assert json.loads((tmp_path / "case_usage.json").read_text()) == [row]
    report = (tmp_path / "case_usage.md").read_text()
    assert "Case | Agent attempts | Agent retries" in report
    assert "| case_a | 2 | 1 | 10 | 5 | judge-batch-0001 | 1 | 1 | 0 | 7 | 2 |" in report


def test_case_usage_attributes_shared_batch_usage_without_multiplying_totals(tmp_path):
    import json
    from fairshare.tracing import TraceWriter
    from evaluation.run_pilot import _case_usage
    ids = [f"case_{index}" for index in range(5)]
    batch = TraceWriter(tmp_path, "judge-batch-0001")
    batch.append("judge_batch_request", batch_id="judge-batch-0001", case_ids=ids)
    batch.append("model_response", phase="judge_batch", batch_id="judge-batch-0001", case_ids=ids,
                 attempts=2, retries=1, input_tokens=100, output_tokens=50)
    TraceWriter(tmp_path, ids[0]).append("judge_batch_link", batch_id="judge-batch-0001", case_ids=ids)
    row = _case_usage(tmp_path, ids[:1])[0]
    assert row["judge_batch_size"] == 5
    assert row["judge_requests"] == 0.4
    assert row["judge_retries"] == 0.2
    assert row["judge_input_tokens"] == 20
    assert row["judge_output_tokens"] == 10


def test_pilot_comparison_reports_actual_verdict_delta_and_case_attempts(tmp_path):
    import json
    from pathlib import Path
    from evaluation.run_pilot import _write_pilot_comparison
    from fairshare.store import EvidenceStore
    from fairshare.planning import create_plan
    from fairshare.tracing import TraceWriter
    from main import _write_output
    case_id = EvidenceStore(Path(__file__).resolve().parents[3]).list_requests()[0]["case_id"]
    plan = create_plan(EvidenceStore(Path(__file__).resolve().parents[3]).get_case_evidence(case_id), [], None)
    prior = tmp_path / "prior"
    (prior / "evaluation").mkdir(parents=True)
    _write_output(prior / "output.csv", [plan])
    (prior / "evaluation" / "case_usage.json").write_text(json.dumps([{
        "case_id": case_id, "requests": 2, "judge_requests": 1,
    }]))
    old_trace = tmp_path / "old-trace"
    verdict = {"evidence": True, "reasoning": True, "decision": True, "issues": []}
    TraceWriter(old_trace, f"judge-{case_id}").append("model_response", phase="judge", text=json.dumps(verdict))
    current = tmp_path / "current.csv"
    _write_output(current, [plan])
    report_dir = tmp_path / "new-evaluation"
    summary = _write_pilot_comparison(report_dir, [case_id], [{"case_id": case_id, "requests": 1,
        "judge_requests": 0.2}], {case_id: {**verdict, "status": "judged"}}, current,
        prior_dir=prior, prior_trace_dir=old_trace)
    assert summary["judge_dimension_drops"] == 0
    report = (report_dir / "pilot_comparison.md").read_text()
    assert "2 → 1" in report
    assert "3/3 old → 3/3 new" in report
