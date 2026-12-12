"""Run FairShare against sample or scored marketing requests."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from fairshare.agent import CampaignAgent, SYSTEM_PROMPT
from fairshare.planning import create_plan
from fairshare.provider import DailyQuotaExceeded, ModelProvider, OpenAICompatibleProvider
from fairshare.scorer import OUTPUT_FIELDS
from fairshare.store import EvidenceStore
from fairshare.tools import CaseToolset
from fairshare.tracing import TraceWriter, usage_from_trace
from evaluation.pilot_selection import request_complexity


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _checkpoint_key(evidence: dict[str, Any], model: str) -> str:
    encoded = json.dumps({"evidence": evidence, "model": model, "prompt": SYSTEM_PROMPT,
                          "decision_version": "fairshare-plan-v3"}, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def _safe_case_name(case_id: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(case_id))
    if not name or name in {".", ".."}:
        raise ValueError("Invalid case identifier for checkpoint")
    digest = hashlib.sha256(str(case_id).encode("utf-8")).hexdigest()[:8]
    return f"{name}-{digest}"


def _fallback_row(request: dict[str, Any], error: str) -> dict[str, Any]:
    return {
        "case_id": request["case_id"], "allocations_json": [],
        "unallocated_budget_usd": f"{float(request['budget_usd']):.2f}", "decision_metrics_json": [],
        "creative_recommendations_json": [], "comparisons_json": [], "evidence_refs_json": [],
        "rationale": f"No allocation was made because this case failed validation or execution ({error[:120]}).",
        "_warnings": [f"case_failed:{error[:120]}"],
    }


def _write_output(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                rationale = str(row["rationale"])
                if rationale[:1] in {"=", "+", "-", "@", "\t", "\r"}:
                    rationale = "'" + rationale
                writer.writerow({
                    "case_id": row["case_id"],
                    "allocations_json": _json(row["allocations_json"]),
                    "unallocated_budget_usd": row["unallocated_budget_usd"],
                    "decision_metrics_json": _json(row["decision_metrics_json"]),
                    "creative_recommendations_json": _json(row["creative_recommendations_json"]),
                    "comparisons_json": _json(row["comparisons_json"]),
                    "evidence_refs_json": _json(row["evidence_refs_json"]),
                    "rationale": rationale,
                })
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run_requests(
    repo_root: str | Path,
    *,
    provider: ModelProvider | None,
    samples: bool = False,
    limit: int | None = None,
    output_path: str | Path | None = None,
    trace_dir: str | Path | None = None,
    checkpoint_dir: str | Path | None = None,
    resume: bool = True,
    max_case_cost_usd: float | None = None,
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    output = Path(output_path) if output_path else root / "output.csv"
    traces = Path(trace_dir) if trace_dir else root / "code" / "traces"
    checkpoints = Path(checkpoint_dir) if checkpoint_dir else root / "code" / ".checkpoints"
    store = EvidenceStore(root)
    requests = store.list_requests(samples=samples)
    request_ids = [row["case_id"] for row in requests]
    if len(set(request_ids)) != len(request_ids):
        raise ValueError("Input requests contain duplicate case IDs")
    if case_ids:
        if len(set(case_ids)) != len(case_ids):
            raise ValueError("case_ids cannot contain duplicates")
        indexed = {row["case_id"]: row for row in requests}
        missing_ids = sorted(set(case_ids) - set(indexed))
        if missing_ids:
            raise ValueError(f"Unknown request IDs for selected input: {', '.join(missing_ids)}")
        requests = [indexed[case_id] for case_id in case_ids]
    if limit is not None:
        requests = requests[:max(0, limit)]
    if case_ids and limit is not None:
        raise ValueError("Select either case_ids or limit, not both")
    if not samples and len(requests) >= 500:
        requests.sort(key=lambda row: (-request_complexity(row)[0], -request_complexity(row)[1], request_complexity(row)[2]))
    model_id = (f"{getattr(provider, 'provider_name', 'provider')}/{getattr(provider, 'model', 'unknown')}@{getattr(provider, 'base_url', '')}"
                if provider else "no-model")
    rows: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    resumed = 0
    stopped_for_quota = False
    for request in requests:
        evidence = store.get_case_evidence(request["case_id"], samples=samples)
        if evidence is None:
            row = _fallback_row(request, "request_not_found")
            failed.append({"case_id": request["case_id"], "error": "request_not_found"})
        else:
            key = _checkpoint_key(evidence, model_id)
            checkpoint = checkpoints / f"{_safe_case_name(request['case_id'])}-{key}.json"
            if resume and checkpoint.is_file():
                try:
                    row = json.loads(checkpoint.read_text(encoding="utf-8"))
                    if any(str(warning).startswith("case_failed:") for warning in row.get("_warnings", [])):
                        row = None
                    else:
                        resumed += 1
                except (OSError, json.JSONDecodeError):
                    checkpoint.unlink(missing_ok=True)
                    row = None
            else:
                row = None
            if row is None:
                try:
                    agent_result = None
                    terms = []
                    if provider is not None:
                        toolset = CaseToolset(store, request["case_id"], samples=samples)
                        agent_result = CampaignAgent(
                            toolset, provider, trace_dir=traces,
                            max_case_cost_usd=max_case_cost_usd,
                        ).run()
                        terms = list(agent_result.valid_terms)
                    else:
                        TraceWriter(traces, request["case_id"]).append(
                            "case_start", case_id=request["case_id"], mode="no-model",
                            reason="provider_disabled_by_run_configuration",
                        )
                    row = create_plan(evidence, terms, agent_result)
                except DailyQuotaExceeded as exc:
                    row = _fallback_row(request, "daily_quota_exhausted")
                    failed.append({"case_id": request["case_id"], "error": "DailyQuotaExceeded"})
                    stopped_for_quota = True
                except Exception as exc:
                    row = _fallback_row(request, type(exc).__name__)
                    failed.append({"case_id": request["case_id"], "error": type(exc).__name__})
                checkpoints.mkdir(parents=True, exist_ok=True)
                fd, temporary = tempfile.mkstemp(prefix=f".{checkpoint.name}.", dir=checkpoints, text=True)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write(json.dumps(row, ensure_ascii=False, default=str))
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, checkpoint)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
        rows.append(row)
        _write_output(output, rows)
        if stopped_for_quota:
            break
    usage = usage_from_trace(traces) if traces.exists() else {"models": [], "total_calls": 0, "input_tokens": 0,
                                                              "output_tokens": 0, "estimated_cost_usd": 0.0}
    return {"requests": len(requests), "completed": len(rows), "failed": failed, "resumed": resumed,
            "no_model_cases": [row["case_id"] for row in requests] if provider is None else [],
            "stopped_for_quota": stopped_for_quota, "usage": usage, "output": str(output), "trace_dir": str(traces), "checkpoint_dir": str(checkpoints)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--samples", action="store_true", help="Run the 37 worked sample requests.")
    parser.add_argument("--limit", type=int, help="Process only the first N requests (for a pilot).")
    parser.add_argument("--case-ids", help="Comma-separated request IDs for a targeted pilot.")
    parser.add_argument("--output", type=Path, help="Output CSV path; defaults to repo-root/output.csv.")
    parser.add_argument("--trace-dir", type=Path, help="Trace directory; defaults to code/traces.")
    parser.add_argument("--checkpoint-dir", type=Path, help="Checkpoint directory; defaults to code/.checkpoints.")
    parser.add_argument("--no-model", action="store_true", help="Build a deterministic evidence baseline without provider calls.")
    parser.add_argument("--no-resume", action="store_true", help="Ignore previously completed compatible checkpoints.")
    parser.add_argument("--max-case-cost-usd", type=float, help="Maximum estimated model cost per case (use 0 for the verified free-tier model).")
    parser.add_argument("--confirm-full-run", action="store_true", help="Confirm that the 500-request cost was reviewed before starting.")
    args = parser.parse_args()
    case_ids = [value.strip() for value in args.case_ids.split(",") if value.strip()] if args.case_ids else None
    if case_ids and args.limit is not None:
        parser.error("use either --case-ids or --limit")
    if case_ids and len(set(case_ids)) != len(case_ids):
        parser.error("--case-ids cannot contain duplicates")
    if not args.no_model and args.max_case_cost_usd is None:
        parser.error("model runs require --max-case-cost-usd (use 0 for free-tier-only Gemini)")
    full_run = not args.samples and not case_ids and (args.limit is None or args.limit >= 500)
    if (full_run or (case_ids is not None and len(case_ids) >= 500)) and not args.confirm_full_run:
        parser.error("full scored run requires --confirm-full-run after its cost review")
    provider = None if args.no_model else OpenAICompatibleProvider.from_env(args.repo_root.resolve() / ".env")
    if provider is not None and (provider.input_cost_per_million_usd is None or provider.output_cost_per_million_usd is None):
        parser.error("model runs require FAIRSHARE_INPUT_COST_PER_MILLION_USD and FAIRSHARE_OUTPUT_COST_PER_MILLION_USD; use 0 for verified free-tier Gemini")
    if full_run and provider is not None:
        from fairshare.freeze import assert_manifest
        identity = f"{getattr(provider, 'provider_name', 'provider')}/{getattr(provider, 'model', 'unknown')}@{getattr(provider, 'base_url', '')}"
        try:
            assert_manifest(args.repo_root.resolve() / "code" / ".cache" / "fairshare-freeze.json", identity)
        except ValueError as exc:
            parser.error(str(exc))
    result = run_requests(args.repo_root, provider=provider, samples=args.samples, limit=args.limit,
                          output_path=args.output, trace_dir=args.trace_dir, checkpoint_dir=args.checkpoint_dir,
                          resume=not args.no_resume, max_case_cost_usd=args.max_case_cost_usd, case_ids=case_ids)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
