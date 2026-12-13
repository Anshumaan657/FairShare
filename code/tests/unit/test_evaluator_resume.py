import json

from fairshare.evaluator import _next_judge_batch_index, _saved_judge_verdict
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


def test_next_batch_index_ignores_unrelated_trace_names(tmp_path):
    (tmp_path / "judge-batch-0004.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "judge-batch-old.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "judge-batch-0011.jsonl").write_text("{}\n", encoding="utf-8")
    assert _next_judge_batch_index(tmp_path) == 12
