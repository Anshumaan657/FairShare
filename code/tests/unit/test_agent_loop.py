import json
import io
import urllib.error
from email.message import Message

import pytest

from fairshare.agent import CampaignAgent, SYSTEM_PROMPT
from fairshare.provider import DailyQuotaExceeded, ModelReply, OpenAICompatibleProvider, ScriptedProvider, load_local_provider_env
from fairshare.tools import ToolDefinition, ToolRegistry, ToolResult


class FakeToolset:
    case_id = "case_unit"
    request = {
        "case_id": case_id, "campaign_id": "campaign_1", "as_of": "2026-06-05",
        "decision_deadline": "2026-06-12", "budget_usd": 50,
        "objective": "cost_per_outcome", "success_event": "order",
        "secondary_metric": "return_rate", "secondary_operator": "<=",
        "secondary_limit_pct": 8, "question": "Try a test for $10.",
    }
    evidence = {"brief": {"source_id": "brief_1", "text": "Test $10."}}
    ads = {"ad_1": {"ad_id": "ad_1"}}
    scopes = {"scope_1": {"scope_id": "scope_1"}}

    def registry(self):
        return ToolRegistry([ToolDefinition(
            "read", "Read evidence", {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            lambda _: ToolResult("Evidence", ("brief_1",)),
        )])


def final_json(**updates):
    final = {
        "terms": [{"kind": "test_price_usd", "value": 10, "unit": "USD",
                   "source_id": "brief_1", "source_text": "$10"}],
        "creative_recommendations": [], "comparisons": [],
        "rationale": "The cited brief supports a $10 test.", "evidence_source_ids": ["brief_1"],
    }
    final.update(updates)
    return json.dumps(final)


def test_agent_runs_allowlisted_tool_then_validates_source_terms_and_traces(tmp_path):
    provider = ScriptedProvider([
        ModelReply(tool_calls=({"id": "t1", "name": "read", "arguments": {}},), provider="mock", model="mock-v1"),
        ModelReply(text=final_json(), input_tokens=20, output_tokens=10, provider="mock", model="mock-v1"),
    ])
    result = CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    assert result.turns == 2 and result.tool_calls == 1
    assert result.valid_terms[0]["value"] == "10"
    assert result.estimated_cost_usd == 0
    trace = (tmp_path / "case_unit.jsonl").read_text()
    assert '"event":"tool_result"' in trace
    assert '"source_ids":["brief_1"]' in trace
    assert "FAIRSHARE_API_KEY" not in trace


def test_agent_preserves_gemini_thought_signature_and_starts_with_evidence(tmp_path):
    raw = {"role": "assistant", "content": None,
           "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "read", "arguments": "{}"}}],
           "extra_content": {"google": {"thought_signature": "opaque-signature"}}}
    provider = ScriptedProvider([
        ModelReply(tool_calls=({"id": "t1", "name": "read", "arguments": {}},), assistant_message=raw),
        ModelReply(text=final_json()),
    ])
    CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    sent = provider.calls[0]["messages"]
    assert "precomputed_evidence" in sent[1]["content"]
    assert provider.calls[1]["messages"][2]["extra_content"]["google"]["thought_signature"] == "opaque-signature"


def test_agent_rejects_model_allocations_and_stops_after_six_turns(tmp_path):
    provider = ScriptedProvider([ModelReply(text=final_json(allocations=[]))])
    with pytest.raises(ValueError, match="cannot set allocations"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    provider = ScriptedProvider([ModelReply(tool_calls=({"name": "read", "arguments": {}},)) for _ in range(6)])
    with pytest.raises(RuntimeError, match="within six model turns"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path / "exhausted").run()
    assert len(provider.calls) == 6


def test_final_parser_accepts_one_json_fence_but_not_surrounding_prose():
    from fairshare.agent import _parse_final
    assert _parse_final('```json\n{"rationale":"ok"}\n```')["rationale"] == "ok"
    with pytest.raises(ValueError, match="not valid JSON"):
        _parse_final('Here is JSON: ```json\n{"rationale":"ok"}\n```')


def test_tool_registry_rejects_unknown_extra_and_oversized_calls():
    registry = FakeToolset().registry()
    assert registry.execute("run_sql", {}).error
    assert registry.execute("read", {"sql": "DROP TABLE"}).error
    assert registry.execute("read", []).error
    assert "untrusted data" in SYSTEM_PROMPT


def test_provider_rejects_remote_http_and_embedded_credentials_without_network():
    provider = OpenAICompatibleProvider("http://model.example/v1", "secret", "model")
    with pytest.raises(ValueError, match="HTTPS"):
        provider.complete([], [])
    provider = OpenAICompatibleProvider("https://user:pass@model.example/v1", "secret", "model")
    with pytest.raises(ValueError, match="credentials"):
        provider.complete([], [])


def test_gemini_compatible_request_covers_tool_calls_images_json_and_raw_message(tmp_path, monkeypatch):
    image = tmp_path / "creative.png"
    image.write_bytes(b"png-bytes")
    captured = {}
    payload = {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": None,
        "tool_calls": [{"id": "call1", "type": "function", "function": {"name": "read", "arguments": '{"ad_id":"ad1"}'}}],
        "extra_content": {"google": {"thought_signature": "opaque"}},
    }}], "usage": {"prompt_tokens": 17, "completion_tokens": 5}, "model": "gemini-3.5-flash-lite"}
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit): return json.dumps(payload).encode()
    def fake_urlopen(request, **kwargs):
        captured["request"] = request
        captured["body"] = json.loads(request.data)
        return Response()
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    provider = OpenAICompatibleProvider(
        "https://generativelanguage.googleapis.com/v1beta/openai", "test-key", "gemini-3.5-flash-lite",
        0, 0, provider_name="gemini-free", usage_path=None,
    )
    reply = provider.complete([{"role": "user", "content": "inspect"}], [{"type": "function"}], image_paths=(image,))
    assert captured["body"]["model"] == "gemini-3.5-flash-lite"
    assert captured["body"]["tools"] == [{"type": "function"}]
    assert captured["body"]["messages"][-1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert reply.tool_calls[0]["arguments"] == {"ad_id": "ad1"}
    assert json.loads(json.dumps(reply.assistant_message))["extra_content"]["google"]["thought_signature"] == "opaque"
    assert reply.input_tokens == 17 and reply.output_tokens == 5


def test_gemini_provider_retries_429_with_bounded_backoff_and_counts_attempts(tmp_path, monkeypatch):
    calls, sleeps = [], []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit): return b'{"choices":[{"message":{"content":"{}"}}],"usage":{}}'
    def fake_urlopen(_request, **_kwargs):
        calls.append(1)
        if len(calls) == 1:
            headers = Message(); headers["Retry-After"] = "2"
            raise urllib.error.HTTPError("https://example", 429, "quota", headers, io.BytesIO(b"transient"))
        return Response()
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
    provider = OpenAICompatibleProvider(
        "https://generativelanguage.googleapis.com/v1beta/openai", "test-key", "gemini-3.5-flash-lite",
        0, 0, provider_name="gemini-free", max_retries=2, usage_path=None,
    )
    reply = provider.complete([{"role": "user", "content": "{}"}], [])
    assert len(calls) == 2 and sleeps == [2.0]
    assert reply.attempts == 2 and reply.retries == 1


def test_gemini_provider_stops_on_daily_429_without_exposing_body(tmp_path, monkeypatch):
    def fake_urlopen(_request, **_kwargs):
        raise urllib.error.HTTPError("https://example", 429, "quota", Message(), io.BytesIO(b"requests_per_day quota exhausted"))
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    provider = OpenAICompatibleProvider(
        "https://generativelanguage.googleapis.com/v1beta/openai", "test-key", "gemini-3.5-flash-lite",
        0, 0, provider_name="gemini-free", usage_path=None,
    )
    with pytest.raises(DailyQuotaExceeded, match="daily quota exhausted"):
        provider.complete([{"role": "user", "content": "{}"}], [])
    assert provider.last_attempts == 1


def test_local_rpd_limit_is_persistent_and_stops_before_next_request(tmp_path):
    provider = OpenAICompatibleProvider(
        "https://generativelanguage.googleapis.com/v1beta/openai", "test-key", "gemini-3.5-flash-lite",
        0, 0, provider_name="gemini-free", rpd=1, usage_path=tmp_path / "usage.json",
    )
    provider._throttle(10)
    with pytest.raises(DailyQuotaExceeded, match="RPD"):
        provider._throttle(10)


def test_agent_cost_cap_fails_closed_when_provider_prices_are_unknown(tmp_path):
    provider = ScriptedProvider([ModelReply(text=final_json())])
    provider.estimate_max_cost = lambda input_chars, output_tokens: None
    with pytest.raises(RuntimeError, match="without configured token prices"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path, max_case_cost_usd=0.10).run()
    assert provider.calls == []


def test_agent_reports_terms_and_citations_rejected_by_validation(tmp_path):
    response = final_json(
        terms=[{"kind": "price_usd", "value": 10, "unit": "USD", "source_id": "invented", "source_text": "$10"}],
        creative_recommendations=[{"ad_variant_id": "ad_1", "source_ids": ["invented"]}],
        comparisons=[{"finding": "Lift", "source_ids": ["invented"]}],
    )
    provider = ScriptedProvider([ModelReply(text=response)])
    result = CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    assert len(result.rejected_terms) == 1
    assert result.rejected_creative and result.rejected_comparisons


def test_agent_repairs_an_invalid_slot_quote_once_with_current_source_text(tmp_path):
    quote = "US slot for ad_1 costs $10, needs 2 users per arm, has capacity 2, delivers 2 per day, starts June 5, review 1 day."
    class SlotToolset(FakeToolset):
        case_id = "request_slot"
        request = {**FakeToolset.request, "case_id": case_id, "as_of": "2026-06-05",
                   "decision_deadline": "2026-06-10", "question": "Choose a test slot."}
        evidence = {"brief": None, "ad_limits": [{"limit_id": "limit_1", "ad_id": "ad_1", "scope_id": "scope_1",
                    "max_spend_usd": 10, "remaining_capacity": None, "effective_on": "2026-06-01",
                    "reported_on": "2026-06-01", "reason": quote, "reported_by_cutoff": True,
                    "effective_by_cutoff": True}]}
        ads = {"ad_1": {"ad_id": "ad_1"}}
        scopes = {"scope_1": {"scope_id": "scope_1", "region": "US"}}

    def slot_term(source_text):
        return {"kind": "test_slot_option", "source_id": "limit_1", "source_text": source_text,
                "value": {"label": "US slot", "ad_id": "ad_1", "scope_id": "scope_1",
                          "price_usd": 10, "minimum_per_arm": 2, "capacity_per_arm": 2,
                          "delivery_per_arm_per_day": 2, "start_date": "2026-06-05", "review_days": 1}}

    bad_quote = "US slot costs $10, needs 2 users per arm [...]"
    valid_final = final_json(terms=[slot_term(quote)])
    provider = ScriptedProvider([ModelReply(text=final_json(terms=[slot_term(bad_quote)])),
                                 ModelReply(text=valid_final)])
    result = CampaignAgent(SlotToolset(), provider, trace_dir=tmp_path).run()
    assert len(provider.calls) == 2
    assert result.valid_terms[0]["kind"] == "test_slot_option"
    assert '"event":"term_repair_requested"' in (tmp_path / "request_slot.jsonl").read_text()


def test_agent_repairs_invalid_single_reservation_quote_once(tmp_path):
    class ReservationToolset(FakeToolset):
        request = {**FakeToolset.request, "question": "Use at most one reservation, and leave the rest unallocated."}
    bad = {"kind": "single_reservation_only", "value": True, "source_id": "case_unit", "source_text": "Use at most one."}
    good = {**bad, "source_text": "Use at most one reservation"}
    provider = ScriptedProvider([ModelReply(text=final_json(terms=[bad])), ModelReply(text=final_json(terms=[good]))])
    result = CampaignAgent(ReservationToolset(), provider, trace_dir=tmp_path).run()
    assert len(provider.calls) == 2
    assert result.valid_terms == (good,)
    trace = (tmp_path / "case_unit.jsonl").read_text()
    assert '"event":"term_repair_requested"' in trace


def test_missing_current_signed_unit_value_triggers_one_bounded_repair(tmp_path):
    class NetValueToolset(FakeToolset):
        request = {**FakeToolset.request, "objective": "net_value", "outcome_value_usd": "",
                   "question": "Compare the signed contribution per qualifying order."}
        evidence = {"brief": None, "ad_limits": [{"limit_id": "limit_1", "ad_id": "ad_1", "scope_id": "scope_1",
                    "max_spend_usd": 50, "effective_on": "2026-06-01", "reported_on": "2026-06-01",
                    "reported_by_cutoff": True, "effective_by_cutoff": True,
                    "reason": "Signed contribution is $6.00 per qualifying order."}]}
    term = {"kind": "unit_value_usd", "value": 6, "unit": "USD", "source_id": "limit_1",
            "source_text": "Signed contribution is $6.00 per qualifying order.", "ad_id": "ad_1", "scope_id": "scope_1"}
    provider = ScriptedProvider([ModelReply(text=final_json(terms=[])), ModelReply(text=final_json(terms=[term]))])
    result = CampaignAgent(NetValueToolset(), provider, trace_dir=tmp_path).run()
    assert len(provider.calls) == 2
    assert result.valid_terms[0]["kind"] == "unit_value_usd"
    assert '"event":"term_repair_requested"' in (tmp_path / "case_unit.jsonl").read_text()


def test_agent_does_not_spend_a_repair_turn_on_unneeded_or_unsupported_terms(tmp_path):
    class StructuredValueToolset(FakeToolset):
        request = {**FakeToolset.request, "objective": "net_value", "outcome_value_usd": "26.0",
                   "question": "Which ad should receive the budget?"}
    response = final_json(terms=[{"kind": "single_reservation_only", "value": True, "source_id": "case_unit",
                                  "source_text": "Which ad should receive the budget?"},
                                 {"kind": "unit_value_usd", "value": 30, "unit": "USD",
                                  "source_id": "invented", "source_text": "$30"}])
    provider = ScriptedProvider([ModelReply(text=response)])
    result = CampaignAgent(StructuredValueToolset(), provider, trace_dir=tmp_path).run()
    assert len(provider.calls) == 1
    assert len(result.rejected_terms) == 2


def test_missing_per_arm_test_minimum_triggers_one_bounded_repair(tmp_path):
    question = "Recommend an A/B test. A useful comparison requires at least $28 of media per arm."
    class TestBudgetToolset(FakeToolset):
        request = {**FakeToolset.request, "question": question}
    term = {"kind": "test_budget_requirement", "value": {"media_per_arm_usd": 28, "setup_fee_usd": 0},
            "source_id": "case_unit", "source_text": "A useful comparison requires at least $28 of media per arm."}
    provider = ScriptedProvider([ModelReply(text=final_json(terms=[])), ModelReply(text=final_json(terms=[term]))])
    result = CampaignAgent(TestBudgetToolset(), provider, trace_dir=tmp_path).run()
    assert len(provider.calls) == 2
    assert result.valid_terms[0]["kind"] == "test_budget_requirement"


def test_model_judge_requires_typed_boolean_verdicts(tmp_path):
    from fairshare.evaluator import _judge_case

    request = {"case_id": "case_judge", "question": "Use the evidence."}
    evidence = {"brief": None, "scopes": [], "deliveries": [], "outcome_reports": [], "secondary_reports": [],
                "ad_limits": [], "ads": [], "ab_tests": [], "video_segments": []}
    row = {"evidence_refs_json": [], "allocations_json": []}
    provider = ScriptedProvider([ModelReply(text=json.dumps({"evidence": "true", "reasoning": True, "decision": False, "issues": []}))])
    verdict = _judge_case(provider, request, evidence, row, {"evidence": True}, trace_dir=tmp_path, max_cost_usd=None)
    assert verdict["status"] == "judged"
    assert verdict["evidence"] is False
    assert verdict["reasoning"] is True
    assert verdict["decision"] is False


def test_local_provider_env_reads_only_literal_allowlisted_values(tmp_path, monkeypatch):
    config = tmp_path / ".env"
    marker = tmp_path / "should-not-run"
    config.write_text(f"FAIRSHARE_API_KEY='local-secret'\nOTHER=value\nFAIRSHARE_MODEL=$(touch {marker})\n", encoding="utf-8")
    monkeypatch.delenv("FAIRSHARE_API_KEY", raising=False)
    monkeypatch.delenv("FAIRSHARE_MODEL", raising=False)
    load_local_provider_env(config)
    import os
    assert os.environ["FAIRSHARE_API_KEY"] == "local-secret"
    assert os.environ["FAIRSHARE_MODEL"] == f"$(touch {marker})"
    assert not marker.exists()
    assert "OTHER" not in os.environ


def test_from_env_fails_closed_to_verified_gemini_free_model_and_zero_rates(tmp_path, monkeypatch):
    import os
    for name in ("FAIRSHARE_API_KEY", "FAIRSHARE_API_BASE_URL", "FAIRSHARE_MODEL",
                 "FAIRSHARE_INPUT_COST_PER_MILLION_USD", "FAIRSHARE_OUTPUT_COST_PER_MILLION_USD",
                 "FAIRSHARE_RPM", "FAIRSHARE_TPM", "FAIRSHARE_RPD", "FAIRSHARE_MAX_RETRIES",
                 "FAIRSHARE_USAGE_PATH"):
        monkeypatch.delenv(name, raising=False)
    config = tmp_path / ".env"
    config.write_text("FAIRSHARE_API_KEY=local-placeholder\n"
                      "FAIRSHARE_API_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/\n"
                      "FAIRSHARE_MODEL=gemini-3.5-flash-lite\n"
                      "FAIRSHARE_INPUT_COST_PER_MILLION_USD=0\nFAIRSHARE_OUTPUT_COST_PER_MILLION_USD=0\n"
                      "FAIRSHARE_RPM=11\nFAIRSHARE_TPM=250000\nFAIRSHARE_RPD=300\n", encoding="utf-8")
    provider = OpenAICompatibleProvider.from_env(config)
    assert provider.model == "gemini-3.5-flash-lite"
    assert provider.input_cost_per_million_usd == provider.output_cost_per_million_usd == 0
    assert (provider.rpm, provider.tpm, provider.rpd) == (11, 250000, 300)
    config.write_text(config.read_text().replace("gemini-3.5-flash-lite", "gemini-4-argon"), encoding="utf-8")
    for name in ("FAIRSHARE_API_KEY", "FAIRSHARE_API_BASE_URL", "FAIRSHARE_MODEL",
                 "FAIRSHARE_INPUT_COST_PER_MILLION_USD", "FAIRSHARE_OUTPUT_COST_PER_MILLION_USD"):
        os.environ.pop(name, None)
    with pytest.raises(ValueError, match="not in the explicitly verified"):
        OpenAICompatibleProvider.from_env(config)


def test_ffmpeg_subprocess_receives_no_provider_secrets(monkeypatch):
    from fairshare.media import _ffmpeg_environment

    monkeypatch.setenv("FAIRSHARE_API_KEY", "not-for-child-process")
    monkeypatch.setenv("PATH", "/usr/bin")
    child_env = _ffmpeg_environment()
    assert child_env["PATH"] == "/usr/bin"
    assert set(child_env) <= {"PATH", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"}
    assert "FAIRSHARE_API_KEY" not in child_env
