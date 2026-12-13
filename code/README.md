# FairShare

FairShare uses a bounded language-model agent to parse question terms, select case-pinned evidence tools, inspect relevant creatives, and explain a recommendation. Python computes metrics, resolves applicable ad revisions, enforces independent ad and scope caps, allocates budget, and validates the CSV. When a request explicitly states fixed non-proratable booking alternatives, the model extracts source-quoted option data and Python validates and ranks complete options under budget, current caps, and combined secondary limits.

Completed comparisons are retrieved with both arms and their design fields. The agent reports an element-level result only when the comparison isolates that element; otherwise it describes the full-ad result or proposes a controlled follow-up with a primary/secondary decision rule. The evaluator recomputes supported metrics and verifies citations, eligibility, caps, budget reconciliation, and secondary limits, then can ask an LLM judge to review evidence support and comparison reasoning. Judge output is advisory alongside deterministic checks.

## Run

Requires Python 3.10+, `certifi` for verified TLS trust roots, and `pytest` for tests.

```bash
python3 -m pip install -r code/requirements.txt
python3 -m pytest -c code/pytest.ini code/tests/unit code/tests/integration -q
python3 code/main.py --samples --no-model --output code/.cache/sample-baseline.csv
python3 code/evaluation/main.py --score-samples --sample-source no-model-baseline --output code/.cache/sample-baseline.csv
```

FairShare uses Google's OpenAI-compatible endpoint and verified free-tier `gemini-3.5-flash-lite`. The model page lists image/video/audio/PDF inputs, function calling, and free-of-charge free-tier input/output. The key's `/models` response included this model. Google assigns RPM/TPM/RPD by project; configure exact values from AI Studio in `FAIRSHARE_RPM`, `FAIRSHARE_TPM`, and `FAIRSHARE_RPD`, or leave blank (no quota is guessed). Local limits persist under `.cache/`, and transient 429s use bounded retries. Keep billing disabled and both token cost values at `0`.

The 70 model IDs returned for the configured key are listed in [`evaluation/gemini_models.md`](evaluation/gemini_models.md); access does not imply free-tier eligibility. Run `python3 code/compatibility_smoke.py` for a live two-request image/tool/JSON/signature check. It records actual usage in an ignored trace directory and makes no paid calls.

Run the dynamically selected cost-free pilot in order:

```bash
python3 code/evaluation/run_pilot.py two
python3 code/evaluation/run_pilot.py ten
```

The ten-case selection includes at least four questions with explicit test-slot requirements and spans all request objectives. Each stage writes actual per-case agent/judge usage, traces, checkpoints, output, evaluation, and a 500-case token/request projection under ignored `code/.cache/` and `code/traces/` paths. Review the ten-case report and confirmed AI Studio quota before starting any 500-case run.

Each stage defaults to a stable run directory so rerunning resumes checkpoints; pass `--run-id <name>` to isolate a fresh measurement while retaining prior traces.

Copy `code/.env.example` to repository-root `.env`, set only `FAIRSHARE_API_KEY`, and keep other free-tier values. Never put credentials in chat, source control, or traces. A targeted free-tier pilot uses `--case-ids <comma-separated-scored-ids> --max-case-cost-usd 0 --trace-dir code/traces/pilot`. Run its checks and optional judge separately with `code/evaluation/main.py --case-ids <same-ids> --llm-judge --judge-case-cost-cap-usd 0 --trace-dir code/traces/pilot --evaluation-dir code/.cache/pilot-evaluation`. Reuse the same trace and checkpoint directories when resuming.

The full scored run uses the confirmed free-tier Gemini provider, with billing disabled and local quota limits configured. Successful cases resume from compatible checkpoints; failed cases are retried on the next invocation:

```bash
python3 code/resume_full_run.py
```

The controller uses the frozen provider manifest, resumes successful checkpoints, puts unresolved question-specific terms first, judges up to five cases per request, reports after the first 25 new cases, and stops at its quota-safe boundary or configured retry/failure limits. Re-run the same command after quota reset to continue. Deterministic evidence, arithmetic, eligibility, cap, budget, and secondary-limit checks always run. The 37-sample scorer reports every field-level mismatch in `evaluation/sample_mismatches.md`.

If the quota or deadline leaves requests without model output, generate a separate deterministic fallback without a provider call and assemble the complete result programmatically:

```bash
python3 code/main.py --no-model --no-resume --output code/.cache/fallback-current/output.csv --trace-dir code/.cache/fallback-current/traces --checkpoint-dir code/.cache/fallback-current/checkpoints
PYTHONPATH=code python3 code/assemble_results.py --model-output output.csv --fallback-output code/.cache/fallback-current/output.csv --trace-dir code/traces/full-run --fallback-trace-dir code/.cache/fallback-current/traces --output output.csv --provenance code/.cache/final/output_provenance.json
PYTHONPATH=code python3 code/evaluation/main.py --output output.csv --trace-dir code/traces/full-run --evaluation-dir code/evaluation/final --reuse-saved-judges
```

The assembler keeps valid model rows, fills missing IDs from the fallback, imports their no-model traces, and records source and verdict status in the provenance file. The evaluator reports genuine LLM judgments separately from deterministic code-only cases. Never describe a fallback row as model-run or LLM-judged. The fallback cannot extract question-specific test terms or inspect media, so those cases should be prioritized for a model run; if quota prevents it, the report retains their no-model/unjudged labels and deterministic checks.

After the approved 500-case run and LLM-judge evaluation pass, package the code, reports, and traces with:

```bash
python3 code/package_submission.py --trace-dir code/traces/full-run
```

The packager checks the 500-row schema, one per-case LLM-judged or clearly labeled code-only verdict, usage report, 37/37 sample score, and trace count. `--allow-partial` is only for a preflight package and is not a submission. It excludes local secrets, caches, checkpoints, datasets, and nested ZIPs.

## Reproducibility

The output and evaluator use evidence available at each request's `as_of`. Model name, prompt, evidence, and decision version determine checkpoint compatibility. Resume from the same checkpoint and trace directories; wording and visual interpretation can vary. The first prompt includes precomputed case evidence, and the complete Gemini assistant turn is retained so thought signatures survive tool rounds. A local daily cap or provider daily quota stops cleanly; successful checkpoints are reused, and quota-skipped judge cases remain unjudged.
