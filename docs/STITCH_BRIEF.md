# FairShare UI brief

The CLI is the delivery path for this challenge. This brief records the smallest useful review interface if a UI is added after the required CSV, evaluator, and packaging checks pass.

## Screens and user flow

1. **Run setup:** choose request set (37 samples or 500 scored cases), model/provider, per-case cost cap, and trace/checkpoint directories; show a cost estimate and require explicit full-run confirmation.
2. **Run monitor:** show completed, resumed, failed, and remaining cases; token use and estimated cost; allow pause/resume and open a failed case trace.
3. **Case review:** show the request and cutoff, proposed allocations by ad and scope, remaining budget, primary/secondary metrics, separate ad and shared-scope caps, warnings, and evidence citations.
4. **Evaluation review:** show sample score, every mismatch reason, one evidence/reasoning/decision verdict per scored case, LLM judge status, and model usage report; export CSV and package artifacts.

## Components and data fields

- **Run configuration panel:** `request_set`, `provider`, `model`, `per_case_cost_cap_usd`, `confirm_full_run`, `resume_enabled`.
- **Progress and usage cards:** `request_count`, `completed`, `resumed`, `failed`, `input_tokens`, `output_tokens`, `estimated_cost_usd`.
- **Allocation table:** `ad_variant_id`, `scope_id`, `allocation_usd`, `primary.name/value/status`, `secondary.name/value/status/operator/limit/meets_limit`, `ad_limit_id`, `scope_cap_usd`.
- **Evidence drawer:** `source_id`, source text or media preview, report dates, effective/reported dates, reason text, timestamp, retrieval tool, and claim supported.
- **Warnings and evaluation table:** `case_id`, `verdict`, `issues`, `unallocated_budget_usd`, `sample_differences`, `judge_status`.

## States and visual style

Show idle, estimating, awaiting full-run confirmation, running, paused, resuming, completed, partial failure, and blocked-by-cost-cap states. Use a calm, high-contrast audit-console style: neutral backgrounds, restrained green for verified passes, amber for pending or ambiguous evidence, and red for cap/limit violations. Keep source IDs and dates visible; distinguish reported facts from model-generated suggestions.
