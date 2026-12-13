"""Run sample scoring and whole-agent evaluations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from fairshare.evaluator import evaluate_run
from fairshare.provider import OpenAICompatibleProvider
from fairshare.scorer import score_samples, write_mismatch_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, help="CSV to evaluate; defaults to repo-root/output.csv")
    parser.add_argument("--score-samples", action="store_true", help="Compare against all 37 worked plans.")
    parser.add_argument("--sample-source", choices=("model-run", "no-model-baseline", "not-recorded"),
                        default="not-recorded", help="Record how the sample plans were produced.")
    parser.add_argument("--llm-judge", action="store_true", help="Use one additional model call per scored request.")
    parser.add_argument("--reuse-saved-judges", action="store_true", help="Reuse genuine judge verdicts from traces without making calls; report other cases as code-only.")
    parser.add_argument("--judge-case-cost-cap-usd", type=float, help="Per-request judge cost cap; requires configured pricing.")
    parser.add_argument("--trace-dir", type=Path, help="Trace directory for the run being evaluated.")
    parser.add_argument("--evaluation-dir", type=Path, help="Report directory; use a separate path for pilot results.")
    parser.add_argument("--case-ids", help="Comma-separated scored case IDs for a targeted pilot evaluation.")
    parser.add_argument("--rejudge-case-ids", help="Comma-separated IDs to judge again, appending new verdicts to existing traces.")
    parser.add_argument("--confirm-full-run", action="store_true", help="Confirm the full scored run and judge cost were reviewed.")
    args = parser.parse_args()
    root = args.repo_root.resolve()
    case_ids = [value.strip() for value in args.case_ids.split(",") if value.strip()] if args.case_ids else None
    rejudge_case_ids = {value.strip() for value in args.rejudge_case_ids.split(",") if value.strip()} if args.rejudge_case_ids else set()
    if case_ids and len(set(case_ids)) != len(case_ids):
        parser.error("--case-ids cannot contain duplicates")
    if rejudge_case_ids and not args.llm_judge:
        parser.error("--rejudge-case-ids requires --llm-judge")
    if rejudge_case_ids and (not case_ids or not rejudge_case_ids <= set(case_ids)):
        parser.error("--rejudge-case-ids must be a subset of --case-ids")
    output = args.output or root / "output.csv"
    if args.score_samples:
        result = score_samples(output, root / "dataset" / "sample_output.csv")
        write_mismatch_report(result, root / "code" / "evaluation" / "sample_mismatches.md",
                              source_label=args.sample_source)
        print(json.dumps({key: value for key, value in result.items() if key != "verdicts"}, indent=2))
        if not args.llm_judge:
            return
    if args.llm_judge and args.judge_case_cost_cap_usd is None:
        parser.error("LLM judge runs require --judge-case-cost-cap-usd")
    if args.llm_judge and (not case_ids or len(case_ids) >= 500) and not args.confirm_full_run:
        parser.error("500-case LLM judging requires --confirm-full-run after cost review")
    provider = OpenAICompatibleProvider.from_env(root / ".env") if args.llm_judge else None
    if provider is not None and (provider.input_cost_per_million_usd is None or provider.output_cost_per_million_usd is None):
        parser.error("LLM judge runs require FAIRSHARE input/output token prices; set both to 0 for the verified free tier")
    result = evaluate_run(root, output, use_llm_judge=args.llm_judge, provider=provider,
                          judge_cost_cap_usd=args.judge_case_cost_cap_usd, trace_dir=args.trace_dir,
                          evaluation_dir=args.evaluation_dir, case_ids=case_ids,
                          rejudge_case_ids=rejudge_case_ids, reuse_saved_judges=args.reuse_saved_judges)
    print(json.dumps({key: value for key, value in result.items() if key != "verdicts"}, indent=2))


if __name__ == "__main__":
    main()
