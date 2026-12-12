import csv
import json
from pathlib import Path

from fairshare.provider import DailyQuotaExceeded, ModelReply, ScriptedProvider
from fairshare.scorer import OUTPUT_FIELDS
from main import run_requests


ROOT = Path(__file__).resolve().parents[3]


def test_runner_writes_schema_and_resumes_without_repeating_mock_calls(tmp_path):
    final = {
        "terms": [], "creative_recommendations": [], "comparisons": [],
        "rationale": "The case evidence supports the plan.", "evidence_source_ids": ["case_01"],
    }
    provider = ScriptedProvider([
        ModelReply(tool_calls=({"id": "evidence", "name": "get_case_evidence", "arguments": {}},), provider="mock", model="mock-v1"),
        ModelReply(text=json.dumps(final), provider="mock", model="mock-v1"),
    ])
    output = tmp_path / "output.csv"
    kwargs = {"provider": provider, "samples": True, "limit": 1, "output_path": output,
              "trace_dir": tmp_path / "traces", "checkpoint_dir": tmp_path / "checkpoints"}
    first = run_requests(ROOT, **kwargs)
    assert first["completed"] == 1 and first["failed"] == []
    assert len(provider.calls) == 2
    assert first["usage"]["total_calls"] == 2
    with output.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == OUTPUT_FIELDS
        row = next(reader)
    assert row["case_id"] == "case_01"
    assert len(json.loads(row["allocations_json"])) > 0

    second = run_requests(ROOT, **kwargs)
    assert second["resumed"] == 1
    assert len(provider.calls) == 2


def test_runner_retries_failed_checkpoint_instead_of_resuming_empty_plan(tmp_path):
    provider = ScriptedProvider([])
    output = tmp_path / "retry.csv"
    kwargs = {"provider": provider, "samples": True, "limit": 1, "output_path": output,
              "trace_dir": tmp_path / "traces", "checkpoint_dir": tmp_path / "checkpoints"}
    first = run_requests(ROOT, **kwargs)
    assert first["failed"][0]["case_id"] == "case_01"
    provider.replies.extend([
        ModelReply(tool_calls=({"id": "evidence", "name": "get_case_evidence", "arguments": {}},), provider="mock", model="mock-v1"),
        ModelReply(text=json.dumps({"terms": [], "creative_recommendations": [], "comparisons": [],
                                    "rationale": "Recovered from the failed attempt.", "evidence_source_ids": ["case_01"]}),
                   provider="mock", model="mock-v1"),
    ])
    second = run_requests(ROOT, **kwargs)
    assert second["failed"] == []
    assert second["resumed"] == 0
    assert len(provider.calls) == 3


def test_runner_stops_on_daily_quota_and_resume_skips_successful_case(tmp_path):
    final = {"terms": [], "creative_recommendations": [], "comparisons": [],
             "rationale": "Supported by the case evidence.", "evidence_source_ids": ["case_01"]}
    class QuotaProvider(ScriptedProvider):
        def complete(self, *args, **kwargs):
            if len(self.calls) >= 2:
                raise DailyQuotaExceeded("daily quota exhausted")
            return super().complete(*args, **kwargs)
    provider = QuotaProvider([
        ModelReply(tool_calls=({"id": "evidence", "name": "get_case_evidence", "arguments": {}},), provider="mock", model="mock-v1"),
        ModelReply(text=json.dumps(final), provider="mock", model="mock-v1"),
    ])
    kwargs = {"samples": True, "case_ids": ["case_01", "case_02"], "output_path": tmp_path / "output.csv",
              "trace_dir": tmp_path / "traces", "checkpoint_dir": tmp_path / "checkpoints"}
    first = run_requests(ROOT, provider=provider, **kwargs)
    assert first["stopped_for_quota"] is True
    assert first["completed"] == 2 and len(provider.calls) == 2
    resumed_provider = ScriptedProvider([
        ModelReply(tool_calls=({"id": "evidence", "name": "get_case_evidence", "arguments": {}},), provider="mock", model="mock-v1"),
        ModelReply(text=json.dumps({**final, "evidence_source_ids": ["case_02"]}), provider="mock", model="mock-v1"),
    ])
    second = run_requests(ROOT, provider=resumed_provider, **kwargs)
    assert second["stopped_for_quota"] is False
    assert second["resumed"] == 1 and len(resumed_provider.calls) == 2
