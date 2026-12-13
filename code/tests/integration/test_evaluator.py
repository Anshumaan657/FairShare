from pathlib import Path
import json

from fairshare.evaluator import _deterministic_check, evaluate_run
from fairshare.planning import create_plan
from fairshare.store import EvidenceStore
from fairshare.provider import DailyQuotaExceeded, ModelReply, ScriptedProvider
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


def test_judge_quota_exhaustion_leaves_later_cases_unjudged(tmp_path):
    store = EvidenceStore(ROOT)
    selected = ["case_36", "case_37"]
    rows = [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected]
    output = tmp_path / "output.csv"
    _write_output(output, rows)
    class QuotaJudge(ScriptedProvider):
        def complete(self, *args, **kwargs):
            raise DailyQuotaExceeded("daily quota exhausted")
    provider = QuotaJudge([])
    result = evaluate_run(ROOT, output, trace_dir=tmp_path / "traces", evaluation_dir=tmp_path / "evaluation",
                          use_llm_judge=True, provider=provider, judge_cost_cap_usd=0, case_ids=selected)
    assert [item["llm_judge"]["status"] for item in result["verdicts"]] == ["daily_quota_exhausted", "daily_quota_exhausted"]
    report = (tmp_path / "evaluation" / "evaluation.md").read_text()
    assert "LLM judge daily_quota_exhausted" in report
    assert len(provider.calls) == 0


def test_llm_judge_batches_five_cases_and_returns_independent_verdicts(tmp_path):
    store = EvidenceStore(ROOT)
    selected = [row["case_id"] for row in store.list_requests()[:10]]
    rows = [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected]
    output = tmp_path / "output.csv"
    _write_output(output, rows)
    replies = []
    for offset in (0, 5):
        ids = selected[offset:offset + 5]
        payload = {"verdicts": [{"case_id": case_id, "evidence": True, "reasoning": True,
                                 "decision": True, "issues": []} for case_id in ids]}
        replies.append(ModelReply(text=json.dumps(payload), input_tokens=120, output_tokens=80,
                                  model="test-model", provider="mock"))
    provider = ScriptedProvider(replies)
    result = evaluate_run(ROOT, output, trace_dir=tmp_path / "traces", use_llm_judge=True,
                          provider=provider, judge_cost_cap_usd=0, evaluation_dir=tmp_path / "evaluation",
                          case_ids=selected)
    assert len(provider.calls) == 2
    assert [item["llm_judge"]["status"] for item in result["verdicts"]] == ["judged"] * 10
    assert [item["case_id"] for item in result["verdicts"]] == selected
    from fairshare.tracing import usage_from_trace
    usage = usage_from_trace(tmp_path / "traces")
    assert usage["judge_batches"] == 2
    assert usage["judge_cases"] == 10
    assert usage["judge_calls"] == 2
    report = (tmp_path / "evaluation" / "usage_report.md").read_text()
    assert "Judge batch requests: 2; submitted case verdicts: 10; maximum batch size: 5" in report


def test_judge_resume_reuses_successful_verdicts_and_continues_batch_ids(tmp_path):
    store = EvidenceStore(ROOT)
    selected = ["case_36", "case_37"]
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected])
    traces = tmp_path / "traces"
    def reply(case_id):
        payload = {"verdicts": [{"case_id": case_id, "evidence": True, "reasoning": True,
                                 "decision": True, "issues": []}]}
        return ModelReply(text=json.dumps(payload), input_tokens=12, output_tokens=8,
                          model="test-model", provider="mock")

    first = ScriptedProvider([reply("case_36")])
    first_result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=first,
                                judge_cost_cap_usd=0, evaluation_dir=tmp_path / "eval-1", case_ids=["case_36"])
    assert first_result["verdicts"][0]["llm_judge"]["status"] == "judged"
    assert len(first.calls) == 1

    second = ScriptedProvider([reply("case_37")])
    second_result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=second,
                                 judge_cost_cap_usd=0, evaluation_dir=tmp_path / "eval-2", case_ids=["case_37"])
    assert second_result["verdicts"][0]["llm_judge"]["status"] == "judged"
    assert len(second.calls) == 1
    assert (traces / "judge-batch-0001.jsonl").is_file()
    assert (traces / "judge-batch-0002.jsonl").is_file()

    resumed = ScriptedProvider([])
    resumed_result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=resumed,
                                  judge_cost_cap_usd=0, evaluation_dir=tmp_path / "eval-resume", case_ids=selected)
    assert [item["llm_judge"]["status"] for item in resumed_result["verdicts"]] == ["judged", "judged"]
    assert resumed.calls == []
