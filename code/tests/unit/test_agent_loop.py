import json

import pytest

from fairshare.agent import CampaignAgent, SYSTEM_PROMPT
from fairshare.provider import ModelReply, OpenAICompatibleProvider, ScriptedProvider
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

