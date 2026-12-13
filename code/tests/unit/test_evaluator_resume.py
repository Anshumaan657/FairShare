import json

from fairshare.evaluator import _deterministic_check, _next_judge_batch_index, _saved_judge_verdict
from fairshare.replay import restore_unaffected_judgments
from fairshare.tracing import TraceWriter


def test_saved_judge_verdict_requires_complete_typed_result(tmp_path):
    TraceWriter(tmp_path, "case_x").append(
        "judge_batch_link", batch_id="judge-batch-0004", case_ids=["case_x"],
        verdict={"status": "judged", "evidence": True, "reasoning": False,
                 "decision": True, "issues": ["reviewed"]},
    )
    assert _saved_judge_verdict(tmp_path, "case_x") == {
        "status": "judged", "evidence": True, "reasoning": False,
        "decision": True, "issues": ["reviewed"],
    }

    TraceWriter(tmp_path, "case_y").append(
        "judge_batch_link", batch_id="judge-batch-0004", case_ids=["case_y"],
        verdict={"status": "judged", "evidence": True, "reasoning": "true", "decision": True},
    )
    assert _saved_judge_verdict(tmp_path, "case_y") is None


def test_stale_saved_judge_verdict_is_not_reused_until_a_new_link_is_appended(tmp_path):
    writer = TraceWriter(tmp_path, "case_x")
    writer.append("judge_batch_link", batch_id="judge-batch-0004", case_ids=["case_x"],
                  verdict={"status": "judged", "evidence": True, "reasoning": True,
                           "decision": True, "issues": []})
    writer.append("judge_verdict_stale", reason="plan changed during replay")
    assert _saved_judge_verdict(tmp_path, "case_x") is None
    writer.append("judge_batch_link", batch_id="judge-batch-0005", case_ids=["case_x"],
                  verdict={"status": "judged", "evidence": True, "reasoning": False,
                           "decision": True, "issues": ["reviewed new plan"]})
    assert _saved_judge_verdict(tmp_path, "case_x")["reasoning"] is False


def test_restored_verdict_must_match_archived_batch_and_have_plan_fingerprint(tmp_path):
    writer = TraceWriter(tmp_path, "case_x")
    verdict = {"status": "judged", "evidence": True, "reasoning": True,
               "decision": True, "issues": []}
    writer.append("judge_batch_link", batch_id="judge-batch-0004", case_ids=["case_x"], verdict=verdict)
    writer.append("judge_verdict_stale", reason="temporary replay divergence")
    writer.append("judge_verdict_restored", batch_id="judge-batch-9999", verdict=verdict,
                  plan_sha256="a" * 64)
    assert _saved_judge_verdict(tmp_path, "case_x") is None


def test_next_batch_index_ignores_unrelated_trace_names(tmp_path):
    (tmp_path / "judge-batch-0004.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "judge-batch-old.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "judge-batch-0011.jsonl").write_text("{}\n", encoding="utf-8")
    assert _next_judge_batch_index(tmp_path) == 12


def test_replay_restores_only_genuine_verdict_when_decision_matches_archive(tmp_path):
    checkpoint_dir, trace_dir = tmp_path / "checkpoints", tmp_path / "traces"
    checkpoint_dir.mkdir(); trace_dir.mkdir()
    row = {"case_id": "case_x", "allocations_json": [{"ad": "a", "usd": 10}], "rationale": "Fund a."}
    (checkpoint_dir / "case_x-hash.json").write_text(json.dumps(row), encoding="utf-8")
    verdict = {"status": "judged", "evidence": True, "reasoning": True, "decision": True, "issues": []}
    TraceWriter(trace_dir, "case_x").append("judge_batch_link", batch_id="judge-batch-0004",
        case_ids=["case_x"], verdict=verdict)
    TraceWriter(trace_dir, "case_x").append("judge_verdict_stale", reason="temporary replay divergence")
    audit = {"cases": [{"case_id": "case_x", "checkpoint": row,
        "judge_links_before_replay": [{"event": "judge_batch_link", "batch_id": "judge-batch-0004",
                                       "verdict": verdict}]}]}
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")
    assert restore_unaffected_judgments(audit_path, checkpoint_dir, trace_dir) == ["case_x"]
    assert _saved_judge_verdict(trace_dir, "case_x") == verdict


def test_replay_does_not_restore_verdict_when_rationale_changed(tmp_path):
    checkpoint_dir, trace_dir = tmp_path / "checkpoints", tmp_path / "traces"
    checkpoint_dir.mkdir(); trace_dir.mkdir()
    row = {"case_id": "case_x", "allocations_json": [], "rationale": "new rationale"}
    (checkpoint_dir / "case_x-hash.json").write_text(json.dumps(row), encoding="utf-8")
    verdict = {"status": "judged", "evidence": True, "reasoning": True, "decision": True, "issues": []}
    TraceWriter(trace_dir, "case_x").append("judge_batch_link", batch_id="judge-batch-0004",
        case_ids=["case_x"], verdict=verdict)
    TraceWriter(trace_dir, "case_x").append("judge_verdict_stale", reason="plan changed")
    audit = {"cases": [{"case_id": "case_x", "checkpoint": {**row, "rationale": "old rationale"},
        "judge_links_before_replay": [{"event": "judge_batch_link", "batch_id": "judge-batch-0004",
                                       "verdict": verdict}]}]}
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(audit), encoding="utf-8")
    assert restore_unaffected_judgments(audit_path, checkpoint_dir, trace_dir) == []
    assert _saved_judge_verdict(trace_dir, "case_x") is None


def test_no_model_trace_uses_cited_evidence_without_requiring_tool_call(tmp_path):
    request = {"case_id": "case_x", "budget_usd": "10", "as_of": "2026-01-01",
        "objective": "max_confirmed_outcomes", "success_event": "order",
        "secondary_metric": "returns", "secondary_operator": "<=", "secondary_limit_pct": 8,
        "decision_deadline": "2026-01-01"}
    row = {"allocations_json": [], "unallocated_budget_usd": "10", "decision_metrics_json": [],
        "evidence_refs_json": [{"source_id": "case_x"}], "comparisons_json": []}
    evidence = {"scopes": [], "deliveries": [], "outcome_reports": [], "secondary_reports": [],
        "ad_limits": [], "ads": [], "ab_tests": [], "video_segments": []}
    TraceWriter(tmp_path, "case_x").append("case_start", mode="no-model")
    result = _deterministic_check(request, evidence, row, traces=tmp_path)
    assert result["evidence"] is True
    assert not any("no evidence retrieval tool results" in issue for issue in result["issues"])
