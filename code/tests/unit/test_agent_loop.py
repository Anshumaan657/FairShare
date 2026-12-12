import json

import pytest

from fairshare.agent import CampaignAgent, SYSTEM_PROMPT
from fairshare.provider import ModelReply, OpenAICompatibleProvider, ScriptedProvider, load_local_provider_env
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


def test_agent_rejects_model_allocations_and_stops_after_six_turns(tmp_path):
    provider = ScriptedProvider([ModelReply(text=final_json(allocations=[]))])
    with pytest.raises(ValueError, match="cannot set allocations"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    provider = ScriptedProvider([ModelReply(tool_calls=({"name": "read", "arguments": {}},)) for _ in range(6)])
    with pytest.raises(RuntimeError, match="within six model turns"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path / "exhausted").run()
    assert len(provider.calls) == 6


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


def test_agent_cost_cap_fails_closed_when_provider_prices_are_unknown(tmp_path):
    provider = ScriptedProvider([ModelReply(text=final_json())])
    provider.estimate_max_cost = lambda input_chars, output_tokens: None
    with pytest.raises(RuntimeError, match="without configured token prices"):
        CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path, max_case_cost_usd=0.10).run()
    assert provider.calls == []


def test_agent_reports_terms_and_citations_rejected_by_validation(tmp_path):
    response = final_json(
        terms=[{"kind": "unit_value_usd", "value": 10, "unit": "USD", "source_id": "invented", "source_text": "$10"}],
        creative_recommendations=[{"ad_variant_id": "ad_1", "source_ids": ["invented"]}],
        comparisons=[{"finding": "Lift", "source_ids": ["invented"]}],
    )
    provider = ScriptedProvider([ModelReply(text=response)])
    result = CampaignAgent(FakeToolset(), provider, trace_dir=tmp_path).run()
    assert len(result.rejected_terms) == 1
    assert result.rejected_creative and result.rejected_comparisons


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


def test_ffmpeg_subprocess_receives_no_provider_secrets(monkeypatch):
    from fairshare.media import _ffmpeg_environment

    monkeypatch.setenv("FAIRSHARE_API_KEY", "not-for-child-process")
    monkeypatch.setenv("PATH", "/usr/bin")
    child_env = _ffmpeg_environment()
    assert child_env["PATH"] == "/usr/bin"
    assert set(child_env) <= {"PATH", "LANG", "LC_ALL", "TMPDIR", "TMP", "TEMP"}
    assert "FAIRSHARE_API_KEY" not in child_env
