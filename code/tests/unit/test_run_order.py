import json

from fairshare.run_order import resume_priority, unresolved_fallback_term_cases


def test_unresolved_question_terms_rank_before_ordinary_case_without_ids(tmp_path):
    ordinary = {"case_id": "case_alpha", "question": "Improve qualified downloads."}
    term_case = {"case_id": "case_beta", "question": "At least $25 per arm in media is required."}
    assert resume_priority(term_case, tmp_path) < resume_priority(ordinary, tmp_path)


def test_fallback_failure_priority_applies_only_while_required_term_is_unresolved(tmp_path):
    case = {"case_id": "case_alpha", "question": "At least $25 per arm in media is required."}
    assert resume_priority(case, tmp_path, {"case_alpha"})[0] == 0
    trace = tmp_path / "case_alpha.jsonl"
    trace.write_text(json.dumps({"event": "validated_final", "valid_terms": [
        {"kind": "test_budget_requirement"}]}) + "\n", encoding="utf-8")
    assert resume_priority(case, tmp_path, {"case_alpha"})[0] == 2


def test_unfinished_fallback_term_cases_are_discovered_from_request_text(tmp_path):
    requests = [
        {"case_id": "case_alpha", "question": "At least $25 per arm in media is required."},
        {"case_id": "case_beta", "question": "Improve qualified downloads."},
    ]
    assert unresolved_fallback_term_cases(requests, tmp_path) == {"case_alpha"}
