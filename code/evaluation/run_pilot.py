"""Run a dynamically selected two- or ten-request Gemini free-tier pilot."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

CODE_DIR = Path(__file__).resolve().parents[1]
ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from fairshare.evaluator import evaluate_run
from fairshare.evaluator import _load_output
from fairshare.provider import OpenAICompatibleProvider
from fairshare.freeze import write_manifest
from fairshare.store import EvidenceStore
from main import run_requests
from evaluation.pilot_selection import select_pilots


def _case_usage(trace_dir: Path, case_ids: list[str]) -> list[dict[str, int | float | str]]:
    usage = []
    batches: dict[str, dict[str, object]] = {}
    for path in trace_dir.glob("judge-batch-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            batch_id = str(event.get("batch_id") or path.stem)
            row = batches.setdefault(batch_id, {"case_ids": [], "attempts": 0, "retries": 0, "input_tokens": 0, "output_tokens": 0})
            if event.get("event") == "judge_batch_request":
                row["case_ids"] = event.get("case_ids", [])
            elif event.get("event") == "model_response" and event.get("phase") == "judge_batch":
                row.update(attempts=event.get("attempts", 1), retries=event.get("retries", 0),
                           input_tokens=event.get("input_tokens", 0), output_tokens=event.get("output_tokens", 0))
            elif event.get("event") == "judge_error":
                row.update(attempts=event.get("attempts", 0), retries=event.get("retries", 0))
    for case_id in case_ids:
        totals = {"requests": 0, "retries": 0, "input_tokens": 0, "output_tokens": 0,
                  "judge_requests": 0, "judge_retries": 0, "judge_input_tokens": 0, "judge_output_tokens": 0}
        batch_ids = []
        for path in (trace_dir / f"{case_id}.jsonl", trace_dir / f"judge-{case_id}.jsonl"):
            if not path.is_file():
                continue
            judge = path.name.startswith("judge-")
            for line in path.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if event.get("event") == "judge_batch_link":
                    batch_ids.append(str(event.get("batch_id")))
                    continue
                if event.get("event") not in {"model_response", "model_error", "judge_error"}:
                    continue
                prefix = "judge_" if judge else ""
                totals[prefix + "requests"] += int(event.get("attempts", 1 if event.get("event") == "model_response" else 0))
                totals[prefix + "retries"] += int(event.get("retries", 0))
                totals[prefix + "input_tokens"] += int(event.get("input_tokens", 0))
                totals[prefix + "output_tokens"] += int(event.get("output_tokens", 0))
        batch_id = batch_ids[-1] if batch_ids else ""
        batch = batches.get(batch_id, {})
        members = batch.get("case_ids", []) if isinstance(batch, dict) else []
        size = max(1, len(members))
        if batch_id:
            totals["judge_requests"] = round(float(batch.get("attempts", 0)) / size, 3)
            totals["judge_retries"] = round(float(batch.get("retries", 0)) / size, 3)
            totals["judge_input_tokens"] = round(float(batch.get("input_tokens", 0)) / size, 1)
            totals["judge_output_tokens"] = round(float(batch.get("output_tokens", 0)) / size, 1)
        usage.append({"case_id": case_id, **totals, "judge_batch_id": batch_id, "judge_batch_size": len(members)})
    return usage


def _save_case_usage(path: Path, rows: list[dict[str, int | float | str]]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "case_usage.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    lines = ["# Pilot case-level model usage", "",
             "Agent counts are attempts, including retries. Judge calls are batched up to five cases; shared judge attempts and provider tokens are attributed equally across the batch for this per-case view. Run-level totals remain authoritative.", "",
             "| Case | Agent attempts | Agent retries | Agent input | Agent output | Judge batch | Batch size | Judge attempts (shared) | Judge retries (shared) | Judge input (shared) | Judge output (shared) |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        lines.append("| {case_id} | {requests} | {retries} | {input_tokens} | {output_tokens} | {judge_batch_id} | {judge_batch_size} | {judge_requests} | {judge_retries} | {judge_input_tokens} | {judge_output_tokens} |".format(**row))
    (path / "case_usage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _judge_trace_verdicts(trace_dir: Path, case_ids: list[str]) -> dict[str, dict[str, object]]:
    verdicts = {}
    for case_id in case_ids:
        trace = trace_dir / f"judge-{case_id}.jsonl"
        if not trace.is_file():
            continue
        for line in trace.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("event") != "model_response" or event.get("phase") != "judge":
                continue
            text = str(event.get("text") or "").strip()
            if text.startswith("```"):
                text = "\n".join(text.splitlines()[1:-1])
            try:
                result = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(result, dict):
                verdicts[case_id] = {key: result.get(key) is True for key in ("evidence", "reasoning", "decision")}
    return verdicts


def _write_pilot_comparison(path: Path, case_ids: list[str], current_usage: list[dict[str, object]],
                            current_judges: dict[str, dict[str, object]], current_output: Path, *,
                            prior_dir: Path | None = None, prior_trace_dir: Path | None = None) -> dict[str, object]:
    prior_dir = prior_dir or (CODE_DIR / ".cache" / "pilot-ten-ten-feasibility")
    old_usage_path = prior_dir / "evaluation" / "case_usage.json"
    old_trace = prior_trace_dir or (ROOT / "code" / "traces" / "pilot-ten-ten-feasibility")
    old_output_path = prior_dir / "output.csv"
    if not old_usage_path.is_file() or not old_output_path.is_file():
        (path / "pilot_comparison.md").write_text("# Pilot comparison\n\nEarlier ten-case pilot artifacts are unavailable; no comparison was inferred.\n", encoding="utf-8")
        return {"status": "prior_artifacts_missing"}
    prior_usage = {row["case_id"]: row for row in json.loads(old_usage_path.read_text(encoding="utf-8"))}
    old_judges = _judge_trace_verdicts(old_trace, case_ids)
    old_output, _ = _load_output(old_output_path)
    new_output, _ = _load_output(current_output)
    new_usage = {str(row["case_id"]): row for row in current_usage}
    old_pass = new_pass = possible = 0
    quality_drop = 0
    lines = ["# Ten-case pilot comparison", "", "Compared with the saved earlier ten-case Gemini pilot. Judge dimensions come from actual saved model responses. Judge attempts and tokens for the new run are divided evenly across the five-case batch for this per-case view; batch totals are authoritative.", "",
             "| Case | Agent attempts old → new | Total attempts/case old → new | Judge verdict dimensions old → new | Funded placements changed | Leftover old → new |",
             "|---|---:|---:|---|---|---:|"]
    for case_id in case_ids:
        old, new = prior_usage.get(case_id, {}), new_usage.get(case_id, {})
        old_verdict, new_verdict = old_judges.get(case_id, {}), current_judges.get(case_id, {})
        dims = ("evidence", "reasoning", "decision")
        shared = [dim for dim in dims if old_verdict.get(dim) is not None and new_verdict.get(dim) is not None]
        old_pass += sum(old_verdict.get(dim) is True for dim in shared)
        new_pass += sum(new_verdict.get(dim) is True for dim in shared)
        possible += len(shared)
        quality_drop += sum(old_verdict.get(dim) is True and new_verdict.get(dim) is False for dim in shared)
        old_alloc = old_output.get(case_id, {}).get("allocations_json", [])
        new_alloc = new_output.get(case_id, {}).get("allocations_json", [])
        def signature(rows):
            return sorted((str(row.get("ad_variant_id")), str((row.get("scope") or {}).get("scope_id")),
                           round(float(row.get("allocation_usd", 0)), 2)) for row in rows)
        changed = signature(old_alloc) != signature(new_alloc)
        old_total = float(old.get("requests", 0)) + float(old.get("judge_requests", 0))
        new_total = float(new.get("requests", 0)) + float(new.get("judge_requests", 0))
        old_left = old_output.get(case_id, {}).get("unallocated_budget_usd", "n/a")
        new_left = new_output.get(case_id, {}).get("unallocated_budget_usd", "n/a")
        dim_text = ("/".join("✓" if old_verdict.get(dim) is True else "✗" if old_verdict.get(dim) is False else "?" for dim in dims)
                    + " → " + "/".join("✓" if new_verdict.get(dim) is True else "✗" if new_verdict.get(dim) is False else "?" for dim in dims))
        lines.append(f"| {case_id} | {old.get('requests', 0)} → {new.get('requests', 0)} | {old_total:.2f} → {new_total:.2f} | {dim_text} | {'yes' if changed else 'no'} | {old_left} → {new_left} |")
    lines.extend(["", f"Comparable judge dimensions passed: {old_pass}/{possible} old → {new_pass}/{possible} new.",
                  f"Judge-supported dimension drops: {quality_drop}.",
                  "A changed allocation is not automatically a quality regression; the independent judge verdict and deterministic case checks determine whether the change is supported."])
    path.mkdir(parents=True, exist_ok=True)
    (path / "pilot_comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"comparable_judge_dimensions": possible, "old_passed_dimensions": old_pass,
            "new_passed_dimensions": new_pass, "judge_dimension_drops": quality_drop}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("two", "ten"))
    parser.add_argument("--run-id", help="Optional safe run name; reuse it to resume the same stage.")
    args = parser.parse_args()
    run_id = args.run_id or args.stage
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", run_id) or run_id in {".", ".."}:
        parser.error("--run-id must be a safe 1-40 character name")
    requests = EvidenceStore(ROOT).list_requests()
    selection = select_pilots(requests)
    selection_file = CODE_DIR / ".cache" / "pilot-selection.json"
    selection_file.parent.mkdir(parents=True, exist_ok=True)
    selection_file.write_text(json.dumps(selection, indent=2), encoding="utf-8")
    chosen = selection[args.stage]
    case_ids = [item["case_id"] for item in chosen]
    stage_name = f"pilot-{args.stage}-{run_id}"
    stage_dir = CODE_DIR / ".cache" / stage_name
    trace_dir = CODE_DIR / "traces" / stage_name
    provider = OpenAICompatibleProvider.from_env(ROOT / ".env")
    result = run_requests(ROOT, provider=provider, case_ids=case_ids,
                          output_path=stage_dir / "output.csv", trace_dir=trace_dir,
                          checkpoint_dir=stage_dir / "checkpoints", max_case_cost_usd=0)
    evaluation = None
    if not result["stopped_for_quota"]:
        evaluation = evaluate_run(ROOT, stage_dir / "output.csv", trace_dir=trace_dir,
                                  use_llm_judge=True, provider=provider, judge_cost_cap_usd=0,
                                  evaluation_dir=stage_dir / "evaluation", case_ids=case_ids)
    case_usage = _case_usage(trace_dir, case_ids)
    _save_case_usage(stage_dir / "evaluation", case_usage)
    current_judges = {item["case_id"]: item["llm_judge"] for item in evaluation["verdicts"]} if evaluation else {}
    comparison = _write_pilot_comparison(stage_dir / "evaluation", case_ids, case_usage, current_judges,
                                         stage_dir / "output.csv")
    freeze = None
    if args.stage == "ten" and evaluation and all(item["llm_judge"].get("status") == "judged" for item in evaluation["verdicts"]):
        identity = f"{getattr(provider, 'provider_name', 'provider')}/{getattr(provider, 'model', 'unknown')}@{getattr(provider, 'base_url', '')}"
        freeze_path = CODE_DIR / ".cache" / "fairshare-freeze.json"
        freeze = write_manifest(freeze_path, identity)
        with (stage_dir / "evaluation" / "usage_report.md").open("a", encoding="utf-8") as report:
            report.write(f"\n## Frozen full-run configuration\n\nModel identity: `{identity}`\n\nAgent and judge prompt SHA-256: `{freeze['prompt_sha256']}`\n\nManifest: `{freeze_path}`\n")
    print(json.dumps({"stage": args.stage, "run_id": run_id, "selection": chosen, "selection_file": str(selection_file),
                      "run": result, "case_usage": case_usage,
                      "comparison": comparison,
                      "freeze_manifest": str(CODE_DIR / ".cache" / "fairshare-freeze.json") if freeze else None,
                      "evaluation": ({"request_count": evaluation["request_count"],
                                     "judge_statuses": {item["case_id"]: item["llm_judge"]["status"]
                                                        for item in evaluation["verdicts"]}}
                                    if evaluation else {"status": "not_run_due_to_daily_quota"}),
                      "evaluation_report": str(stage_dir / "evaluation" / "usage_report.md"),
                      "case_usage_report": str(stage_dir / "evaluation" / "case_usage.md"),
                      "pilot_comparison_report": str(stage_dir / "evaluation" / "pilot_comparison.md")},
                     indent=2, default=str))


if __name__ == "__main__":
    main()
