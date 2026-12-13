from pathlib import Path
import json

from fairshare.evaluator import _deterministic_check, evaluate_run
from fairshare.planning import create_plan
from fairshare.store import EvidenceStore
from fairshare.tracing import TraceWriter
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


def test_offline_evaluation_reuses_real_verdict_and_labels_unjudged_case_code_only(tmp_path):
    store = EvidenceStore(ROOT)
    selected = ["case_36", "case_37"]
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected])
    traces = tmp_path / "traces"
    TraceWriter(traces, "case_36").append(
        "judge_batch_link", batch_id="judge-batch-0001", case_ids=selected,
        verdict={"status": "judged", "evidence": True, "reasoning": True, "decision": True, "issues": []})
    TraceWriter(traces, "case_37").append("case_start", case_id="case_37", mode="no-model")
    result = evaluate_run(ROOT, output, trace_dir=traces, evaluation_dir=tmp_path / "evaluation",
                          case_ids=selected, reuse_saved_judges=True)
    assert result["llm_judged_cases"] == 1
    assert result["code_only_cases"] == ["case_37"]
    assert result["no_model_cases"] == ["case_37"]
    report = (tmp_path / "evaluation" / "evaluation.md").read_text()
    assert "LLM judged cases: 1; code-only cases: 1" in report
    assert "execution no-model fallback" in report
    assert "code-only deterministic verdict; LLM unjudged" in report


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
    from fairshare.tracing import TraceWriter, usage_from_trace
    usage = usage_from_trace(tmp_path / "traces")
    assert usage["judge_batches"] == 2
    assert usage["judge_cases"] == 10
    assert usage["judge_calls"] == 2
    report = (tmp_path / "evaluation" / "usage_report.md").read_text()
    assert "Judge requests (including retries and single-case fallbacks): 2" in report
    assert "Judge case submissions: 10; distinct completed verdicts: 10; maximum group size: 5" in report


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


def test_explicit_rejudge_appends_new_verdict_and_preserves_the_original(tmp_path):
    store = EvidenceStore(ROOT)
    case_id = "case_36"
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None)])
    traces = tmp_path / "traces"
    original = {"status": "judged", "evidence": True, "reasoning": True,
                "decision": False, "issues": ["original verdict"]}
    TraceWriter(traces, case_id).append("judge_batch_link", batch_id="judge-batch-0001",
                                        case_ids=[case_id], verdict=original)
    replacement = {"verdicts": [{"case_id": case_id, "evidence": True, "reasoning": True,
                                  "decision": True, "issues": []}]}
    provider = ScriptedProvider([ModelReply(text=json.dumps(replacement), input_tokens=12, output_tokens=8,
                                             model="test-model", provider="mock")])
    result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=provider,
                          judge_cost_cap_usd=0, evaluation_dir=tmp_path / "evaluation",
                          case_ids=[case_id], rejudge_case_ids={case_id})
    events = [json.loads(line) for line in (traces / f"{case_id}.jsonl").read_text().splitlines()]
    links = [event for event in events if event.get("event") == "judge_batch_link"]
    assert len(provider.calls) == 1
    assert len(links) == 2
    assert links[0]["verdict"] == original
    assert links[1]["verdict"]["decision"] is True
    assert result["verdicts"][0]["llm_judge"]["decision"] is True


def test_parse_failure_retries_same_batch_then_uses_independent_single_case_calls(tmp_path):
    store = EvidenceStore(ROOT)
    selected = [row["case_id"] for row in store.list_requests()[:5]]
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected])

    def reply(ids):
        payload = {"verdicts": [{"case_id": case_id, "evidence": True, "reasoning": True,
                                 "decision": True, "issues": []} for case_id in ids]}
        return ModelReply(text=json.dumps(payload), input_tokens=16, output_tokens=9,
                          model="test-model", provider="mock")

    provider = ScriptedProvider([ModelReply(text="not json", model="test-model", provider="mock"),
                                 ModelReply(text="still not json", model="test-model", provider="mock")]
                                + [reply([case_id]) for case_id in selected])
    traces = tmp_path / "traces"
    result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=provider,
                          judge_cost_cap_usd=0, evaluation_dir=tmp_path / "evaluation", case_ids=selected)
    assert len(provider.calls) == 7
    assert provider.calls[0]["messages"] == provider.calls[1]["messages"]
    assert [item["llm_judge"]["status"] for item in result["verdicts"]] == ["judged"] * 5
    assert len(list(traces.glob("judge-batch-*.jsonl"))) == 7
    for case_id in selected:
        events = [json.loads(line) for line in (traces / f"{case_id}.jsonl").read_text().splitlines()]
        link = [event for event in events if event.get("event") == "judge_batch_link"][-1]
        assert link["case_ids"] == [case_id]
        assert link["verdict"]["status"] == "judged"
    from fairshare.tracing import usage_from_trace
    usage = usage_from_trace(traces)
    assert usage["total_attempts"] == 7
    assert usage["judge_calls"] == 7
    assert usage["judge_parse_attempts"] == 2
    assert usage["judge_parse_failure_groups"] == 1
    assert usage["judge_parse_retry_requests"] == 1
    assert usage["judge_single_case_fallback_calls"] == 5
    assert usage["judge_case_submissions"] == 15
    assert usage["judge_cases"] == 5
    report = (tmp_path / "evaluation" / "usage_report.md").read_text()
    assert "Judge parse failures: 2 across 1 distinct batches" in report
    assert "single-case fallback calls: 5" in report


def test_previous_failed_batch_gets_exactly_one_retry_not_a_second_retry(tmp_path):
    store = EvidenceStore(ROOT)
    selected = [row["case_id"] for row in store.list_requests()[:5]]
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected])
    traces = tmp_path / "traces"
    original = TraceWriter(traces, "judge-batch-0024")
    original.append("judge_batch_request", batch_id="judge-batch-0024", case_ids=selected, batch_size=5)
    original.append("model_response", phase="judge_batch", batch_id="judge-batch-0024",
                    provider="mock", model="test-model", attempts=1, retries=0,
                    input_tokens=50, output_tokens=20, text="not valid JSON")
    original.append("judge_error", phase="judge_batch", batch_id="judge-batch-0024",
                    case_ids=selected, error="ValueError", attempts=1, retries=0)
    for case_id in selected:
        TraceWriter(traces, case_id).append(
            "judge_batch_link", batch_id="judge-batch-0024", case_ids=selected,
            verdict={"status": "error", "reason": "ValueError"},
        )
    payload = {"verdicts": [{"case_id": case_id, "evidence": True, "reasoning": True,
                             "decision": True, "issues": []} for case_id in selected]}
    provider = ScriptedProvider([ModelReply(text=json.dumps(payload), input_tokens=60, output_tokens=25,
                                            model="test-model", provider="mock")])
    result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=provider,
                          judge_cost_cap_usd=0, evaluation_dir=tmp_path / "evaluation", case_ids=selected)
    assert len(provider.calls) == 1
    assert [item["llm_judge"]["status"] for item in result["verdicts"]] == ["judged"] * 5
    assert (traces / "judge-batch-0025.jsonl").is_file()
    assert not (traces / "judge-batch-0026.jsonl").exists()
    from fairshare.tracing import usage_from_trace
    assert usage_from_trace(traces)["judge_calls"] == 2  # original failure plus the one retry


def test_exhausted_single_case_parse_failure_is_not_repeated_on_resume(tmp_path):
    store = EvidenceStore(ROOT)
    selected = [row["case_id"] for row in store.list_requests()[:2]]
    output = tmp_path / "output.csv"
    _write_output(output, [create_plan(store.get_case_evidence(case_id), [], None) for case_id in selected])
    invalid = [ModelReply(text="not json", model="test-model", provider="mock") for _ in range(2)]
    good_payload = {"verdicts": [{"case_id": selected[0], "evidence": True, "reasoning": True,
                                   "decision": True, "issues": []}]}
    first = ScriptedProvider(invalid + [ModelReply(text=json.dumps(good_payload), model="test-model", provider="mock"),
                                        ModelReply(text="still not json", model="test-model", provider="mock")])
    traces = tmp_path / "traces"
    result = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=first,
                          judge_cost_cap_usd=0, evaluation_dir=tmp_path / "eval-first", case_ids=selected)
    assert [item["llm_judge"]["status"] for item in result["verdicts"]] == ["judged", "error"]
    assert len(first.calls) == 4

    second = ScriptedProvider([])
    resumed = evaluate_run(ROOT, output, trace_dir=traces, use_llm_judge=True, provider=second,
                           judge_cost_cap_usd=0, evaluation_dir=tmp_path / "eval-resume", case_ids=selected)
    assert [item["llm_judge"]["status"] for item in resumed["verdicts"]] == ["judged", "error"]
    assert second.calls == []
