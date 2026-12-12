from evaluation.pilot_selection import select_pilots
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


def test_case_usage_report_persists_attempts_retries_and_tokens(tmp_path):
    import json
    row = {"case_id": "case_a", "requests": 2, "retries": 1, "input_tokens": 10,
           "output_tokens": 5, "judge_requests": 1, "judge_retries": 0,
           "judge_input_tokens": 7, "judge_output_tokens": 2}
    _save_case_usage(tmp_path, [row])
    assert json.loads((tmp_path / "case_usage.json").read_text()) == [row]
    report = (tmp_path / "case_usage.md").read_text()
    assert "Case | Agent attempts | Agent retries" in report
    assert "| case_a | 2 | 1 | 10 | 5 | 1 | 0 | 7 | 2 |" in report
