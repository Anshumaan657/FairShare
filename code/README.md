# FairShare

FairShare helps a marketing team decide which ads and placements should receive a client's remaining budget. It uses the brief and evidence available on each request's `as_of` date, respects eligibility and spending limits, and leaves money unallocated when the evidence does not support spending it.

## How it works

Gemini reads the request, identifies question-specific terms, inspects relevant creative when that could change the plan, and explains comparisons or follow-up tests. Python retrieves and dates the evidence, calculates metrics, chooses applicable ad-limit revisions, checks eligibility, applies ad and shared-scope caps, allocates budget, and validates the final plan and CSV. Model suggestions cannot override those code checks.

```text
CSV request + local databases/media
                 |
                 v
Python evidence retrieval, as_of filtering, metrics and cap checks
                 |
                 v
Gemini: parse terms, inspect relevant creative, explain evidence / tests
                 |
                 v
Python allocation + validation + checkpoint/trace  ---> output.csv
                 |
                 v
Evaluator: deterministic checks + optional Gemini judge
```

## Setup

Requires Python 3.10 or newer. Runtime dependency: `certifi` (listed in `requirements.txt`). Install `pytest` as a development dependency to run tests.

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r code/requirements.txt pytest
cp code/.env.example .env
```

Set `FAIRSHARE_API_KEY` in the repository-root `.env`; keep the key private. The template configures the Gemini OpenAI-compatible endpoint and model, zero input/output token prices, local request throttles (`FAIRSHARE_RPM`, `FAIRSHARE_TPM`, `FAIRSHARE_RPD`), retry limit, and local usage file. Do not put real credentials in this README, source control, or traces. The configured free-tier model and provider quotas can change; check current Google AI Studio access before running.

## Commands

Run one scored case with the model. Replace the example ID as needed; use a fresh trace/checkpoint directory for an isolated run.

```bash
python3 code/main.py --case-ids case_52 --max-case-cost-usd 0 \
  --output code/.cache/pilot/output.csv \
  --trace-dir code/traces/pilot \
  --checkpoint-dir code/.cache/pilot/checkpoints
```

Run all scored requests with the resumable controller. It orders difficult cases first, checkpoints each case, judges in groups of up to five, and stops at configured quota or failure boundaries. Run the same command again to resume; compatible successful checkpoints are reused.

```bash
python3 code/resume_full_run.py
```

Evaluate the saved full-run output and reuse genuine saved judge verdicts. This command makes no model calls; without saved verdicts, unjudged cases remain clearly labeled.

```bash
python3 code/evaluation/main.py --output output.csv \
  --trace-dir code/traces/full-run \
  --evaluation-dir code/evaluation \
  --reuse-saved-judges
```

Run unit and integration tests (model calls are mocked in tests), or package the full submission from the repository root:

```bash
python3 -m pytest -c code/pytest.ini code/tests/unit code/tests/integration -q
python3 code/package_submission.py --trace-dir code/traces/full-run
```

The package command writes `code.zip` at the repository root and validates the run artifacts before packaging. Use `python3 code/main.py --help`, `python3 code/evaluation/main.py --help`, or `python3 code/package_submission.py --help` to see all supported options.

## Comparisons and proposed tests

FairShare retrieves completed A/B comparisons with their arms and design details. It only attributes a result to a changed element when the comparison isolates that element. If assignment, audience, timing, or another factor is confounded, it describes the observed whole-ad result and proposes a controlled follow-up instead of claiming a causal lift. A proposed test includes a decision metric and a guard metric when the evidence supports them; Python checks that any extracted price, timing, or slot requirement is grounded in source text and fits the budget and limits. A proposal is not reported as a completed experiment or as proven lift.

## Evaluation and verified results

The evaluator first runs code checks: request coverage and schema, cited evidence, dates, metrics, eligibility, ad and scope caps, budget reconciliation, and protected metric limits. It then records one verdict per scored case from an LLM judge, normally sending up to five cases in each request. A malformed batch is retried once; if it still cannot be parsed, cases are judged individually. Attempts and retries are included in usage reporting. Saved verdicts can be reused without calls.

The final reports record **500/500 scored requests with valid model output and genuine LLM judgments; 500 passed and 0 failed**. The recorded run used 761 model calls, 762 request attempts, 113 judge attempts, one judge-parse retry, no provider retries, and $0 estimated token cost. The sample scorer matched **37/37** worked plans on funded options, amounts, leftover budget, and key metrics; that run is explicitly labeled a **no-model baseline**. See [`evaluation/evaluation.md`](evaluation/evaluation.md), [`evaluation/usage_report.md`](evaluation/usage_report.md), and [`evaluation/sample_mismatches.md`](evaluation/sample_mismatches.md) for the reports.

## Limitations and reproducibility

- The LLM judge uses the same Gemini model as the agent, so its errors and preferences may be correlated; a passing judge result is not independent proof of correctness.
- The 37 worked samples informed and tuned allocation rules. Their 37/37 match is useful regression coverage, not an independent measure of generalization.
- Model wording and creative interpretation can vary. Checkpoints are tied to the model, prompt, evidence, and decision version; changing those inputs may require rerunning affected cases.
- A/B evidence may not isolate one creative change. In those cases FairShare avoids attributing element-level lift and recommends a clean test where possible.
- Data and media are limited to the supplied snapshot and its synthetic reports. Pending or late evidence is excluded at the decision date; unsupported spending stays unallocated.
- Gemini free-tier availability and project quotas can change. The local throttle and checkpoints help with limits and recovery but cannot guarantee provider availability or completion in one quota window.
