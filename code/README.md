# FairShare

FairShare uses a bounded language-model agent to parse question terms, select case-pinned evidence tools, inspect relevant creatives, and explain a recommendation. Python computes metrics, resolves applicable ad revisions, enforces independent ad and scope caps, allocates budget, and validates the CSV.

Completed comparisons are retrieved with both arms and their design fields. The agent reports an element-level result only when the comparison isolates that element; otherwise it describes the full-ad result or proposes a controlled follow-up with a primary/secondary decision rule. The evaluator recomputes supported metrics and verifies citations, eligibility, caps, budget reconciliation, and secondary limits, then can ask an LLM judge to review evidence support and comparison reasoning. Judge output is advisory alongside deterministic checks.

## Run

Requires Python 3.10+ and the standard library. Tests use `pytest`.

```bash
python3 -m pytest -c code/pytest.ini code/tests/unit code/tests/integration -q
python3 code/main.py --samples --no-model --output code/.cache/sample-baseline.csv
python3 code/evaluation/main.py --score-samples --output code/.cache/sample-baseline.csv
```

Before a paid pilot, copy `code/.env.example` to the repository-root `.env` and set `FAIRSHARE_API_KEY`, `FAIRSHARE_API_BASE_URL`, `FAIRSHARE_MODEL`, `FAIRSHARE_INPUT_COST_PER_MILLION_USD`, and `FAIRSHARE_OUTPUT_COST_PER_MILLION_USD`, or export them in the process environment. No credentials belong in chat, source control, or traces. A targeted pilot uses `--case-ids <comma-separated-scored-ids> --max-case-cost-usd <cap> --trace-dir code/traces/pilot`. Run its whole-agent checks and LLM judge in a separate report directory with `code/evaluation/main.py --case-ids <same-ids> --llm-judge --judge-case-cost-cap-usd <cap> --trace-dir code/traces/pilot --evaluation-dir code/.cache/pilot-evaluation`. Use the same trace and checkpoint directories to resume a run.

The full scored run requires a separately reviewed cost estimate and `--confirm-full-run`. Successful cases resume from compatible checkpoints; failed cases are retried on the next invocation:

```bash
python3 code/main.py --max-case-cost-usd <approved-per-case-cap> --confirm-full-run --trace-dir code/traces/full-run
python3 code/evaluation/main.py --output output.csv --trace-dir code/traces/full-run
```

Add `--llm-judge --judge-case-cost-cap-usd <approved-per-case-cap> --confirm-full-run` to request one additional judge call for each scored case. The judge is optional; deterministic evidence, arithmetic, eligibility, cap, budget, and secondary-limit checks always run. The 37-sample scorer reports every field-level mismatch in `evaluation/sample_mismatches.md`.

After the approved 500-case run and LLM-judge evaluation pass, package the code, reports, and traces with:

```bash
python3 code/package_submission.py --trace-dir code/traces/full-run
```

The packager checks the 500-row schema, complete per-case judge verdicts, usage report, 37/37 sample score, and trace count. It excludes local secrets, caches, checkpoints, datasets, and nested ZIPs.

## Reproducibility

The output and evaluator use evidence available at each request's `as_of`. Model name, prompt, evidence, and decision version determine checkpoint compatibility. Resume from the same checkpoint and trace directories; model wording and visual interpretation can vary by provider. The provider loop is limited to six model turns, twelve read-only tool calls, and configured per-case cost caps.
