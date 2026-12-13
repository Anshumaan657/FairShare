import csv
import json

from fairshare.assembly import assemble_results
from fairshare.scorer import OUTPUT_FIELDS
from fairshare.tracing import TraceWriter
from main import _write_output


def _row(case_id, rationale):
    return {"case_id": case_id, "allocations_json": [], "unallocated_budget_usd": "10.00",
        "decision_metrics_json": [], "creative_recommendations_json": [], "comparisons_json": [],
        "evidence_refs_json": [{"source_id": case_id, "detail": "request"}], "rationale": rationale}


def test_assembly_writes_model_and_no_model_fallback_with_truthful_provenance(tmp_path):
    root = tmp_path
    (root / "dataset").mkdir()
    (root / "dataset" / "marketing_requests.csv").write_text("case_id\ncase_a\ncase_b\n", encoding="utf-8")
    model_output, fallback_output = root / "model.csv", root / "fallback.csv"
    _write_output(model_output, [_row("case_a", "model plan")])
    _write_output(fallback_output, [_row("case_a", "fallback plan"), _row("case_b", "fallback plan")])
    traces, fallback_traces = root / "code" / "traces" / "full", root / "fallback-traces"
    TraceWriter(traces, "case_a").append("case_start", mode="model")
    TraceWriter(traces, "case_a").append("validated_final", valid_terms=[])
    TraceWriter(fallback_traces, "case_b").append("case_start", mode="no-model")
    result = assemble_results(root, model_output=model_output, fallback_output=fallback_output,
        trace_dir=traces, fallback_trace_dir=fallback_traces, output_csv=root / "output.csv",
        provenance_path=root / "provenance.json")
    assert result == {"rows": 2, "model_output_cases": 1, "deterministic_fallback_cases": 1,
                      "llm_judged_cases": 0, "unjudged_cases": 2}
    with (root / "output.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == OUTPUT_FIELDS
    assert [row["rationale"] for row in rows] == ["model plan", "fallback plan"]
    labels = json.loads((root / "provenance.json").read_text(encoding="utf-8"))
    assert labels["deterministic_fallback_cases"] == ["case_b"]
    assert labels["unjudged_cases"] == ["case_a", "case_b"]
    trace_events = [json.loads(line) for line in (traces / "case_b.jsonl").read_text().splitlines()]
    assert any(event.get("event") == "fallback_row_assembled" for event in trace_events)
    assemble_results(root, model_output=model_output, fallback_output=fallback_output,
        trace_dir=traces, fallback_trace_dir=fallback_traces, output_csv=root / "output.csv",
        provenance_path=root / "provenance.json")
    replayed_events = [json.loads(line) for line in (traces / "case_b.jsonl").read_text().splitlines()]
    assert sum(event.get("event") == "fallback_row_assembled" for event in replayed_events) == 1
    trace_path = traces / "case_b.jsonl"
    trace_lines = trace_path.read_text().splitlines()
    trace_path.write_text("\n".join(trace_lines[:-1]) + "\n", encoding="utf-8")
    assemble_results(root, model_output=model_output, fallback_output=fallback_output,
        trace_dir=traces, fallback_trace_dir=fallback_traces, output_csv=root / "output.csv",
        provenance_path=root / "provenance.json")
    recovered = [json.loads(line) for line in trace_path.read_text().splitlines()]
    assert sum(event.get("event") == "case_start" and event.get("mode") == "no-model" for event in recovered) == 1
