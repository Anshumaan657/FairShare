"""Validate and package FairShare code, reports, and full-run traces."""

from __future__ import annotations

import argparse
import csv
import os
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fairshare.scorer import OUTPUT_FIELDS


EXCLUDED_PARTS = {".venv", "venv", "node_modules", "__pycache__", ".cache", ".checkpoints", "build", "dist"}
EXCLUDED_SUFFIXES = {".pyc", ".zip"}


def _validate_run(root: Path, trace_dir: Path, *, expected_requests: int = 500,
                  evaluation_dir: Path | None = None, allow_partial: bool = False) -> None:
    output_path = root / "output.csv"
    with output_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != OUTPUT_FIELDS:
            raise ValueError("output.csv header does not match the required schema")
        rows = list(reader)
    ids = [row.get("case_id", "") for row in rows]
    if len(rows) != expected_requests or len(set(ids)) != expected_requests:
        raise ValueError(f"output.csv must contain {expected_requests} unique request rows")
    with (root / "dataset" / "marketing_requests.csv").open(newline="", encoding="utf-8") as handle:
        expected_ids = {row["case_id"] for row in csv.DictReader(handle)}
    if len(expected_ids) != 500:
        raise ValueError("the scored request CSV must contain exactly 500 case IDs")
    if allow_partial:
        if expected_requests > 500 or not set(ids) <= expected_ids:
            raise ValueError("trial output IDs must be a subset of the scored request IDs")
    elif expected_requests != 500 or set(ids) != expected_ids:
        raise ValueError("final output.csv case IDs must match all 500 scored request IDs exactly")

    reports = evaluation_dir or root / "code" / "evaluation"
    evaluation_path = reports / "evaluation.md"
    evaluation = evaluation_path.read_text(encoding="utf-8")
    if f"Missing: 0; extra: 0; duplicate: 0" not in evaluation:
        raise ValueError("evaluation.md must confirm complete, unique output coverage")
    verdict_lines = [line for line in evaluation.splitlines() if line.startswith("- `")]
    if len(verdict_lines) != expected_requests:
        raise ValueError(f"evaluation.md must contain one per-case verdict for each of {expected_requests} output rows")
    verdict_ids = [line.split("`", 2)[1] for line in verdict_lines]
    if set(verdict_ids) != set(ids) or len(set(verdict_ids)) != expected_requests:
        raise ValueError("evaluation.md verdict IDs must match the packaged output case IDs exactly")
    llm_lines = [line for line in verdict_lines if "LLM judge judged" in line]
    code_only_lines = [line for line in verdict_lines if "code-only deterministic verdict; LLM unjudged" in line]
    if len(llm_lines) + len(code_only_lines) != expected_requests:
        raise ValueError("each verdict must be explicitly labeled as LLM judged or deterministic code-only")
    if f"LLM judged cases: {len(llm_lines)}; code-only cases: {len(code_only_lines)}" not in evaluation:
        raise ValueError("evaluation.md must report separate LLM and deterministic verdict counts")
    usage = (reports / "usage_report.md").read_text(encoding="utf-8")
    if "Total tokens:" not in usage or "Estimated total cost" not in usage:
        raise ValueError("usage_report.md is incomplete")
    mismatches = (root / "code" / "evaluation" / "sample_mismatches.md").read_text(encoding="utf-8")
    if "Passed: 37/37" not in mismatches:
        raise ValueError("The 37-sample scorer report must show 37/37 passed")
    agent_traces = [path for path in trace_dir.rglob("*.jsonl") if not path.name.startswith("judge-")]
    if len(agent_traces) < expected_requests:
        raise ValueError(f"Expected at least {expected_requests} scored case traces")


def _safe_arcname(path: Path, base: Path) -> str:
    relative = path.relative_to(base).as_posix()
    if relative.startswith("../") or relative.startswith("/"):
        raise ValueError("Archive path escapes code directory")
    return relative


def package_submission(repo_root: str | Path, trace_dir: str | Path, *, expected_requests: int = 500,
                       evaluation_dir: str | Path | None = None, output_path: str | Path | None = None,
                       allow_partial: bool = False) -> Path:
    root = Path(repo_root).resolve()
    code_dir = (root / "code").resolve()
    traces = Path(trace_dir).resolve()
    if not traces.is_dir():
        raise FileNotFoundError("Full-run trace directory not found")
    try:
        traces.relative_to((code_dir / "traces").resolve())
    except ValueError as exc:
        raise ValueError("Scored traces must be stored under code/traces") from exc
    reports = Path(evaluation_dir).resolve() if evaluation_dir else None
    _validate_run(root, traces, expected_requests=expected_requests,
                  evaluation_dir=reports, allow_partial=allow_partial)

    output = Path(output_path).resolve() if output_path else root / "code.zip"
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=".code.", suffix=".zip", dir=root)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary_name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(code_dir.rglob("*")):
                if not path.is_file() or path.is_symlink() or EXCLUDED_PARTS.intersection(path.parts):
                    continue
                try:
                    path.relative_to(code_dir / "traces")
                    continue
                except ValueError:
                    pass
                if path.name == ".env" or (path.name.startswith(".env") and path.name != ".env.example"):
                    continue
                if path.suffix.lower() in EXCLUDED_SUFFIXES:
                    continue
                archive.write(path, _safe_arcname(path, code_dir))
            for path in sorted(traces.rglob("*.jsonl")):
                if path.is_file() and not path.is_symlink():
                    arcname = (Path("traces") / path.relative_to(traces)).as_posix()
                    archive.write(path, arcname)
        if output.exists():
            suffix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup = root / f"code.zip.previous-{suffix}"
            counter = 1
            while backup.exists():
                backup = root / f"code.zip.previous-{suffix}-{counter}"
                counter += 1
            output.replace(backup)
        os.replace(temporary_name, output)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--trace-dir", type=Path, required=True, help="Dedicated code/traces directory for the final 500-case run.")
    parser.add_argument("--expected-requests", type=int, default=500, help=argparse.SUPPRESS)
    parser.add_argument("--evaluation-dir", type=Path, help="Reports to package; defaults to code/evaluation.")
    parser.add_argument("--output-path", type=Path, help="Archive path; defaults to repository-root/code.zip.")
    parser.add_argument("--allow-partial", action="store_true", help="Build a labeled partial trial archive for preflight only.")
    args = parser.parse_args()
    print(package_submission(args.repo_root, args.trace_dir, expected_requests=args.expected_requests,
                             evaluation_dir=args.evaluation_dir, output_path=args.output_path,
                             allow_partial=args.allow_partial))


if __name__ == "__main__":
    main()
