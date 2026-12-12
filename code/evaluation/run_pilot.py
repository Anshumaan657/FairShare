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
from fairshare.provider import OpenAICompatibleProvider
from fairshare.store import EvidenceStore
from main import run_requests
from evaluation.pilot_selection import select_pilots


def _case_usage(trace_dir: Path, case_ids: list[str]) -> list[dict[str, int | str]]:
    usage = []
    for case_id in case_ids:
        totals = {"requests": 0, "retries": 0, "input_tokens": 0, "output_tokens": 0,
                  "judge_requests": 0, "judge_retries": 0, "judge_input_tokens": 0, "judge_output_tokens": 0}
        for path in (trace_dir / f"{case_id}.jsonl", trace_dir / f"judge-{case_id}.jsonl"):
            if not path.is_file():
                continue
            judge = path.name.startswith("judge-")
            for line in path.read_text(encoding="utf-8").splitlines():
                event = json.loads(line)
                if event.get("event") not in {"model_response", "model_error", "judge_error"}:
                    continue
                prefix = "judge_" if judge else ""
                totals[prefix + "requests"] += int(event.get("attempts", 1 if event.get("event") == "model_response" else 0))
                totals[prefix + "retries"] += int(event.get("retries", 0))
                totals[prefix + "input_tokens"] += int(event.get("input_tokens", 0))
                totals[prefix + "output_tokens"] += int(event.get("output_tokens", 0))
        usage.append({"case_id": case_id, **totals})
    return usage


def _save_case_usage(path: Path, rows: list[dict[str, int | str]]) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "case_usage.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    lines = ["# Pilot case-level model usage", "",
             "Request counts are attempts, including retries. Token totals are actual provider-reported usage.", "",
             "| Case | Agent attempts | Agent retries | Agent input | Agent output | Judge attempts | Judge retries | Judge input | Judge output |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        lines.append("| {case_id} | {requests} | {retries} | {input_tokens} | {output_tokens} | {judge_requests} | {judge_retries} | {judge_input_tokens} | {judge_output_tokens} |".format(**row))
    (path / "case_usage.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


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
    case_usage = _case_usage(trace_dir, case_ids)
    _save_case_usage(stage_dir / "evaluation", case_usage)
    evaluation = None
    if not result["stopped_for_quota"]:
        evaluation = evaluate_run(ROOT, stage_dir / "output.csv", trace_dir=trace_dir,
                                  use_llm_judge=True, provider=provider, judge_cost_cap_usd=0,
                                  evaluation_dir=stage_dir / "evaluation", case_ids=case_ids)
    print(json.dumps({"stage": args.stage, "run_id": run_id, "selection": chosen, "selection_file": str(selection_file),
                      "run": result, "case_usage": case_usage,
                      "evaluation": ({"request_count": evaluation["request_count"],
                                     "judge_statuses": {item["case_id"]: item["llm_judge"]["status"]
                                                        for item in evaluation["verdicts"]}}
                                    if evaluation else {"status": "not_run_due_to_daily_quota"}),
                      "evaluation_report": str(stage_dir / "evaluation" / "usage_report.md"),
                      "case_usage_report": str(stage_dir / "evaluation" / "case_usage.md")},
                     indent=2, default=str))


if __name__ == "__main__":
    main()
