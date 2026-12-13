"""Build a complete, provenance-labeled CSV from genuine model and fallback results."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from .evaluator import _latest_execution_status, _load_output, _saved_judge_verdict
from .scorer import OUTPUT_FIELDS
from .tracing import TraceWriter, trace_filename


def select_output_rows(model_rows: dict[str, dict[str, Any]], fallback_rows: dict[str, dict[str, Any]],
                       valid_model_ids: set[str], expected_ids: set[str]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if set(fallback_rows) != expected_ids:
        raise ValueError("deterministic fallback rows must cover the scored request IDs exactly")
    if not set(model_rows) <= expected_ids:
        raise ValueError("model output contains unknown request IDs")
    selected, sources = [], {}
    for case_id in sorted(expected_ids):
        if case_id in valid_model_ids and case_id in model_rows:
            selected.append(model_rows[case_id])
            sources[case_id] = "model"
        else:
            selected.append(fallback_rows[case_id])
            sources[case_id] = "deterministic_fallback"
    return selected, sources


def assemble_results(repo_root: str | Path, *, model_output: str | Path, fallback_output: str | Path,
                     trace_dir: str | Path, fallback_trace_dir: str | Path,
                     output_csv: str | Path, provenance_path: str | Path) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    model_rows, model_duplicates = _load_output(model_output)
    fallback_rows, fallback_duplicates = _load_output(fallback_output)
    if model_duplicates or fallback_duplicates:
        raise ValueError("input output CSV contains duplicate case IDs")
    trace_root, fallback_traces = Path(trace_dir), Path(fallback_trace_dir)
    with (root / "dataset" / "marketing_requests.csv").open(newline="", encoding="utf-8") as handle:
        expected_ids = {row["case_id"] for row in csv.DictReader(handle)}
    valid_model_ids = set()
    for case_id in model_rows:
        mode, valid = _latest_execution_status(trace_root / trace_filename(case_id))
        if mode == "model" and valid:
            valid_model_ids.add(case_id)
    selected, sources = select_output_rows(model_rows, fallback_rows, valid_model_ids, expected_ids)

    from main import _write_output
    _write_output(Path(output_csv), selected)
    provenance: dict[str, Any] = {"request_count": len(expected_ids), "model_output_cases": [],
                                  "deterministic_fallback_cases": [], "llm_judged_cases": [],
                                  "unjudged_cases": [], "cases": []}
    for row in selected:
        case_id = row["case_id"]
        source = sources[case_id]
        verdict = _saved_judge_verdict(trace_root, case_id) if source == "model" else None
        if source == "deterministic_fallback":
            source_trace = fallback_traces / trace_filename(case_id)
            target_trace = trace_root / trace_filename(case_id)
            if (source_trace.is_symlink() or target_trace.is_symlink()
                    or not source_trace.is_file()
                    or source_trace.resolve().parent != fallback_traces.resolve()
                    or target_trace.resolve().parent != trace_root.resolve()):
                raise ValueError(f"no-model trace missing for fallback case {case_id}")
            fallback_events = [json.loads(line) for line in source_trace.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not fallback_events or not any(event.get("event") == "case_start" and event.get("mode") == "no-model"
                                              for event in fallback_events):
                raise ValueError(f"fallback trace is not labeled no-model for {case_id}")
            if any(event.get("event") in {"model_request", "model_response"} for event in fallback_events):
                raise ValueError(f"fallback trace contains model calls for {case_id}")
            existing_events = []
            existing_lines: list[str] = []
            if target_trace.is_file():
                existing_lines = target_trace.read_text(encoding="utf-8").splitlines()
                existing_events = [json.loads(line) for line in existing_lines if line.strip()]
            if not any(event.get("event") == "fallback_row_assembled" for event in existing_events):
                if _saved_judge_verdict(trace_root, case_id):
                    TraceWriter(trace_root, case_id).append(
                        "judge_verdict_stale", reason="model row replaced by deterministic fallback; requires new review",
                    )
                source_lines = source_trace.read_text(encoding="utf-8").splitlines()
                if existing_lines[-len(source_lines):] != source_lines:
                    with target_trace.open("a", encoding="utf-8", newline="\n") as target:
                        for line in source_lines:
                            target.write(line + "\n")
                TraceWriter(trace_root, case_id).append(
                    "fallback_row_assembled", source="deterministic_fallback", provider_calls=0,
                    verdict="code_only_unjudged",
                )
            provenance["deterministic_fallback_cases"].append(case_id)
            provenance["unjudged_cases"].append(case_id)
        else:
            provenance["model_output_cases"].append(case_id)
            if verdict:
                provenance["llm_judged_cases"].append(case_id)
            else:
                provenance["unjudged_cases"].append(case_id)
        provenance["cases"].append({"case_id": case_id, "source": source,
                                    "llm_judged": bool(verdict),
                                    "evaluation_label": "genuine_llm_judged" if verdict else "code_only_unjudged"})
    target = Path(provenance_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"rows": len(selected), "model_output_cases": len(provenance["model_output_cases"]),
            "deterministic_fallback_cases": len(provenance["deterministic_fallback_cases"]),
            "llm_judged_cases": len(provenance["llm_judged_cases"]),
            "unjudged_cases": len(provenance["unjudged_cases"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--model-output", type=Path, required=True)
    parser.add_argument("--fallback-output", type=Path, required=True)
    parser.add_argument("--trace-dir", type=Path, required=True)
    parser.add_argument("--fallback-trace-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("output.csv"))
    parser.add_argument("--provenance", type=Path, default=Path("code/.cache/final/output_provenance.json"))
    args = parser.parse_args()
    print(json.dumps(assemble_results(args.repo_root, model_output=args.model_output,
        fallback_output=args.fallback_output, trace_dir=args.trace_dir,
        fallback_trace_dir=args.fallback_trace_dir, output_csv=args.output,
        provenance_path=args.provenance), indent=2))


if __name__ == "__main__":
    main()
