"""Rebuild completed plans from genuine saved model finals without provider calls."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import shutil
import time
from typing import Any

from fairshare.planning import create_plan
from fairshare.replay import replay_final_response
from fairshare.scorer import OUTPUT_FIELDS
from fairshare.store import EvidenceStore
from fairshare.tools import CaseToolset
from fairshare.tracing import TraceWriter, trace_filename
from main import _checkpoint_key, _safe_case_name, run_requests


def _latest_saved_response(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    starts = [index for index, event in enumerate(events) if event.get("event") == "case_start"]
    if not starts:
        return None
    start = starts[-1]
    stop = next((i for i in range(start + 1, len(events)) if events[i].get("event") == "case_start"), len(events))
    segment = events[start:stop]
    responses = [event for event in segment if event.get("event") == "model_response" and not event.get("phase")]
    has_validated_final = any(event.get("event") == "validated_final" for event in segment)
    if not responses or not has_validated_final or events[start].get("mode") == "no-model":
        return None
    return responses[-1], segment


def replay_completed(repo_root: str | Path, *, checkpoint_dir: str | Path, trace_dir: str | Path,
                     output_csv: str | Path, audit_path: str | Path,
                     baseline_audit_path: str | Path | None = None) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    checkpoints, traces = Path(checkpoint_dir), Path(trace_dir)
    output_path, audit = Path(output_csv), Path(audit_path)
    store = EvidenceStore(root)
    rows: dict[str, dict[str, Any]] = {}
    checkpoint_paths: dict[str, Path] = {}
    for path in sorted(checkpoints.glob("*.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(row, dict) and isinstance(row.get("case_id"), str):
            rows[row["case_id"]] = row
            checkpoint_paths[row["case_id"]] = path
    if not rows:
        raise ValueError("No completed checkpoint rows found")
    baseline_rows: dict[str, dict[str, Any]] = {}
    if baseline_audit_path:
        baseline_audit = json.loads(Path(baseline_audit_path).read_text(encoding="utf-8"))
        baseline_rows = {item["case_id"]: item["checkpoint"] for item in baseline_audit.get("cases", [])}

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    archive = checkpoints.parent / f"checkpoints-before-replay-{stamp}"
    shutil.copytree(checkpoints, archive)
    output_backup = checkpoints.parent / f"output-before-replay-{stamp}.csv"
    shutil.copy2(output_path, output_backup)

    archive_cases = []
    valid_model_ids: list[str] = []
    skipped: list[dict[str, str]] = []
    changed: list[dict[str, Any]] = []
    store_requests = {item["case_id"]: item for item in store.list_requests()}
    for case_id, old_row in sorted(rows.items()):
        trace_path = traces / trace_filename(case_id)
        saved = _latest_saved_response(trace_path) if trace_path.is_file() else None
        old_links = []
        if trace_path.is_file():
            events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            old_links = [event for event in events if event.get("event") == "judge_batch_link"]
        archive_cases.append({"case_id": case_id, "checkpoint": old_row, "judge_links_before_replay": old_links})
        if saved is None:
            skipped.append({"case_id": case_id, "reason": "no saved final model response in latest model run"})
            continue
        response, segment = saved
        evidence = store.get_case_evidence(case_id)
        if evidence is None:
            skipped.append({"case_id": case_id, "reason": "case evidence unavailable"})
            continue
        valid_model_ids.append(case_id)
        toolset = CaseToolset(store, case_id)
        agent_result = replay_final_response(
            toolset, str(response.get("text", "")),
            provider_name=str(response.get("provider", "saved-model")),
            model=str(response.get("model", "saved-model")),
            turns=sum(event.get("event") == "model_response" and not event.get("phase") for event in segment),
            tool_calls=sum(len(event.get("tool_names", [])) for event in segment
                           if event.get("event") == "model_response" and not event.get("phase")),
            input_tokens=sum(int(event.get("input_tokens", 0) or 0) for event in segment
                             if event.get("event") == "model_response" and not event.get("phase")),
            output_tokens=sum(int(event.get("output_tokens", 0) or 0) for event in segment
                              if event.get("event") == "model_response" and not event.get("phase")),
        )
        new_row = create_plan(evidence, list(agent_result.valid_terms), agent_result)
        comparison_row = baseline_rows.get(case_id, old_row)
        allocation_changed = comparison_row.get("allocations_json") != new_row.get("allocations_json")
        rationale_changed = comparison_row.get("rationale") != new_row.get("rationale")
        other_fields_changed = [field for field in OUTPUT_FIELDS
                                if field not in {"case_id", "allocations_json", "rationale"}
                                and comparison_row.get(field) != new_row.get(field)]
        plan_changed = allocation_changed or rationale_changed or bool(other_fields_changed)
        current_plan_changed = any(old_row.get(field) != new_row.get(field) for field in OUTPUT_FIELDS
                                   if field != "case_id")
        if plan_changed:
            changed.append({"case_id": case_id, "allocation_changed": allocation_changed,
                            "rationale_changed": rationale_changed,
                            "other_fields_changed": other_fields_changed,
                            "old_allocations": old_row.get("allocations_json"),
                            "new_allocations": new_row.get("allocations_json"),
                            "old_rationale": old_row.get("rationale"),
                            "new_rationale": new_row.get("rationale")})
        if current_plan_changed:
            TraceWriter(traces, case_id).append(
                "judge_verdict_stale", reason="plan fields changed during offline replay",
                source_model=agent_result.model, source_trace=trace_path.name,
            )
        checkpoint_paths[case_id].write_text(json.dumps(new_row, ensure_ascii=False, default=str), encoding="utf-8")
        TraceWriter(traces, case_id).append(
            "model_output_replayed", source_model=agent_result.model, source_trace=trace_path.name,
            allocation_changed=allocation_changed, rationale_changed=rationale_changed,
            other_fields_changed=other_fields_changed,
            current_plan_changed=current_plan_changed,
            provider_calls=0, source_response_turn=response.get("turn"),
        )

    audit.parent.mkdir(parents=True, exist_ok=True)
    audit_data = {"replay_time_utc": stamp, "completed_checkpoints": len(rows),
                  "valid_saved_model_output_cases": len(valid_model_ids), "valid_model_case_ids": sorted(valid_model_ids),
                  "skipped": skipped, "changed_cases": changed, "original_archive": str(archive),
                  "original_output_backup": str(output_backup), "provider_calls": 0,
                  "judge_links_archived": sum(len(item["judge_links_before_replay"]) for item in archive_cases),
                  "comparison_baseline_audit": str(baseline_audit_path) if baseline_audit_path else None,
                  "cases": archive_cases}
    audit.write_text(json.dumps(audit_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with output_path.open(newline="", encoding="utf-8") as handle:
        prior_ids = [row["case_id"] for row in csv.DictReader(handle)]
    model_identity = json.loads((root / "code/.cache/fairshare-freeze.json").read_text(encoding="utf-8"))["model_identity"]
    provider_name, rest = model_identity.split("/", 1)
    model, base_url = rest.split("@", 1)
    missing_checkpoints = []
    for case_id in prior_ids:
        evidence = store.get_case_evidence(case_id)
        if evidence is None:
            missing_checkpoints.append(case_id)
            continue
        expected_path = checkpoints / f"{_safe_case_name(case_id)}-{_checkpoint_key(evidence, model_identity)}.json"
        if not expected_path.is_file():
            missing_checkpoints.append(case_id)
    if missing_checkpoints:
        raise RuntimeError("Offline output rebuild lacks compatible checkpoints for: " + ", ".join(missing_checkpoints))

    class CheckpointOnlyProvider:
        """Identity-only provider; run_requests must find every compatible cache row."""
        def __init__(self) -> None:
            self.provider_name, self.model, self.base_url = provider_name, model, base_url

        def complete(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("Offline replay attempted a provider call")

    rebuilt = run_requests(root, provider=CheckpointOnlyProvider(), case_ids=prior_ids,
                           output_path=output_path, trace_dir=traces,
                           checkpoint_dir=checkpoints, resume=True, max_case_cost_usd=0)
    if rebuilt["resumed"] != len(prior_ids) or rebuilt["failed"]:
        raise RuntimeError("Output rebuild did not resume every completed case checkpoint")
    audit_data["output_rebuild_resumed_cases"] = rebuilt["resumed"]
    audit.write_text(json.dumps(audit_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"completed_checkpoints": len(rows), "valid_model_output_cases": len(valid_model_ids),
            "skipped": skipped, "changed_cases": changed, "judge_links_archived": audit_data["judge_links_archived"],
            "provider_calls": 0, "output": str(output_path), "audit": str(audit)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--checkpoint-dir", type=Path, required=True)
    parser.add_argument("--trace-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--baseline-audit", type=Path, help="Earlier replay audit to compare against the pre-fix completed outputs.")
    args = parser.parse_args()
    print(json.dumps(replay_completed(args.repo_root, checkpoint_dir=args.checkpoint_dir,
                                      trace_dir=args.trace_dir, output_csv=args.output,
                                      audit_path=args.audit, baseline_audit_path=args.baseline_audit),
                       ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
