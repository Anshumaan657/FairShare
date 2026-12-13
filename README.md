# FairShare

FairShare helps a marketing team decide which ads and placements should receive a client's remaining campaign budget. It uses the request, campaign brief, and performance evidence available at that request's `as_of` date. It respects client goals, eligibility, ad-specific limits, shared placement limits, and the metric the client wants to protect. It leaves money unallocated when the evidence does not support spending it.

This is the full solution guide for the repository landing page. Implementation flow and design decisions are also recorded in [`code/FLOW.md`](code/FLOW.md) and [`code/DECISION.md`](code/DECISION.md); the Python package has its own [README](code/README.md).

## What FairShare produces

The agent reads each request and returns one recommended plan. The root [`output.csv`](output.csv) contains one row per scored request, using this exact column order:

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

Each JSON column contains structured plan details, metrics, creative recommendations, comparison/test information, or evidence references. A rationale explains the decision in plain language. The evaluator also produces per-case verdicts and run-level evaluation and usage reports under [`code/evaluation/`](code/evaluation/).

## Architecture

Gemini interprets request-specific language, extracts terms with their source text, inspects relevant creative, and explains evidence or proposes a follow-up test. Python retrieves evidence, applies dates, computes metrics, selects eligible options, calculates and allocates spend, validates model-extracted terms, and checks the final output. A model suggestion cannot override the code's budget, cap, eligibility, or protected-metric checks.

```text
Request CSV + campaign brief + local SQLite/media files
                         |
                         v
Python: retrieve evidence, filter by as_of, calculate metrics and limits
                         |
                         v
Gemini: parse sourced terms, inspect relevant creative, explain evidence/tests
                         |
                         v
Python: allocate budget, validate plan, save checkpoint and trace
                         |
                         v
                    output.csv
                         |
                         v
Evaluator: deterministic checks + optional Gemini judge
```

### Evidence and allocation

- Evidence is tied to a request and filtered to what was available by its `as_of` date. Future, unsettled, or late-reported results do not support today's allocation.
- Python computes objective and guard metrics from dated report counts. When records can be pooled consistently, rates are computed from pooled numerators and denominators rather than averaging percentages.
- The applicable ad-limit revision is selected from effective and reported dates and the reason text. Superseded or future-window limits do not silently constrain the plan. Ad-specific limits and shared scope caps are separate constraints: multiple ads in one scope share its scope cap, while each ad has its own limit.
- Passing options are ranked for the client's objective and filled to the applicable cap; allocation can spill to the next passing ad or placement. For `net_value`, ranking uses net contribution per dollar. The protected metric and each cap remain binding during allocation.
- `remaining_capacity` is in units. It only becomes a dollar restriction when evidence supplies a defensible unit-to-spend conversion. Positive unit capacity alone is not converted into an invented dollar cap; an explicit zero capacity can bind at zero.
- The agent can inspect images and selected video frames when creative could change a decision. Inspections are cached locally. Tool calls are read-only and scoped to the request's evidence.
- Question-specific prices, dates, delivery periods, slot requirements, and creative restrictions must include exact source text and source IDs. Python validates their source and meaning before using them.

## Comparisons and test proposals

FairShare retrieves completed A/B comparisons with both arms and available design details. It attributes an effect to a specific creative element only when the comparison isolates that element. If audience, assignment, timing, or another factor is confounded, it reports the observed whole-ad result without claiming the changed element caused it.

When available evidence cannot answer the question, the agent can propose a controlled follow-up with a primary metric and a guard metric. Python validates quoted prices, timing, slot requirements, eligibility, delivery feasibility, and budget/cap fit. A proposed test is described as a future test, never as a completed experiment or proven lift. Fixed, non-proratable booking options are evaluated as complete alternatives rather than split into unsupported fractional spends.

## Setup

Requires Python 3.10 or newer. Runtime dependency: `certifi` in [`code/requirements.txt`](code/requirements.txt). `pytest` is used for unit and integration tests.

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r code/requirements.txt pytest
cp code/.env.example .env
```

Set `FAIRSHARE_API_KEY` in the repository-root `.env`; never commit or share the key. The example configuration selects Google's OpenAI-compatible endpoint and `gemini-3.5-flash-lite`, sets both token cost values to zero, and provides environment variables for local RPM/TPM/RPD throttling, retry limits, and usage tracking. Do not place a real key in documentation, source control, or traces. Model availability, free-tier terms, and project quotas can change; check access in Google AI Studio before a live run. Billing is not enabled by this solution and there is no paid-model fallback.

## Commands

Run a single scored case with the model (replace `case_52` with a request ID). Use separate trace and checkpoint locations for an isolated pilot.

```bash
python3 code/main.py --case-ids case_52 --max-case-cost-usd 0 \
  --output code/.cache/pilot/output.csv \
  --trace-dir code/traces/pilot \
  --checkpoint-dir code/.cache/pilot/checkpoints
```

Run all scored requests with the resumable controller. It prioritizes difficult and unresolved term-extraction cases, checkpoints each case, and judges groups of up to five. The controller stops at quota or configured failure boundaries. Run the same command again to resume; compatible successful calls are not repeated.

```bash
python3 code/resume_full_run.py
```

Evaluate the saved output using genuine verdicts already in the traces. This command makes no model calls; cases without a saved judge verdict are reported as unjudged or code-only rather than given a fabricated verdict.

```bash
python3 code/evaluation/main.py --output output.csv \
  --trace-dir code/traces/full-run \
  --evaluation-dir code/evaluation \
  --reuse-saved-judges
```

Run unit and integration tests (provider/model calls are mocked), then package the full submission. The package command validates the 500-row output, reports, and trace coverage before writing `code.zip` in the repository root.

```bash
python3 -m pytest -c code/pytest.ini code/tests/unit code/tests/integration -q
python3 code/package_submission.py --trace-dir code/traces/full-run
```

For every supported option, see `python3 code/main.py --help`, `python3 code/evaluation/main.py --help`, and `python3 code/package_submission.py --help`.

## Evaluation and verified run

The evaluator checks output schema and request coverage, cited evidence, date validity, computed metrics, eligibility, ad and scope caps, total budget, protected metric limits, and whether comparisons support the claims. It can then ask an LLM judge to review evidence use, reasoning, and the decision. Judge batches contain up to five cases, with a separate verdict for each case ID. A malformed batch is retried once; if parsing fails again, the judge handles cases one by one. All requests and retries are counted in the usage report. Saved real verdicts can be reused without model calls.

Recorded final results:

- **Scored requests:** 500 output rows; 500 unique IDs; no missing, extra, or duplicate IDs.
- **Agent and judge:** 500 cases had valid model output and genuine LLM judgments; **500 judge passes, 0 failures**; no no-model or unjudged cases in the final run.
- **Usage:** 761 model calls and 762 request attempts; 113 judge attempts covering up to five cases per request; one judge-parse retry, zero provider retries; estimated token cost $0.
- **Worked samples:** 37/37 matched funded options, amounts, unallocated budget, and key metrics. This was a no-model deterministic baseline.
- **Tests:** 143 unit and integration tests passed in the final code verification.

Reports: [`evaluation.md`](code/evaluation/evaluation.md), [`usage_report.md`](code/evaluation/usage_report.md), [`sample_mismatches.md`](code/evaluation/sample_mismatches.md), and [`low_verdict_review.md`](code/evaluation/low_verdict_review.md).

## Limitations and reproducibility

- The LLM judge uses the same Gemini model as the agent. Its mistakes and preferences may be correlated, so a pass is not independent proof of correctness.
- The 37 worked samples informed and tuned the allocation rules. A 37/37 match is regression coverage, not an independent generalization benchmark.
- Language and creative interpretation can vary between model runs. Checkpoints are keyed to evidence, model, prompt, and decision version; changing these may require rerunning affected cases.
- Some A/B results do not isolate one creative change. FairShare avoids element-level causal claims in those cases and proposes a cleaner test when possible.
- Performance data and media are limited to the supplied snapshot and synthetic records. Pending or late evidence is excluded at the decision date, and unsupported spend remains unallocated.
- Free-tier model access and project quota are controlled by Google and may change. Throttling and checkpoints aid recovery but cannot guarantee provider availability or completion in one quota window.
