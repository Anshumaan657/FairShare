# Model usage and cost

Requests in evaluated run: 500
Model calls: 761
Request attempts (including retries): 762
Provider retries: 0; judge parse retry requests: 1; combined retry actions: 1
LLM judge attempts (including retries): 113
Judge requests (including retries and single-case fallbacks): 113
Judge case submissions: 530; distinct completed verdicts: 500; maximum group size: 5
Judge parse failures: 1 across 1 distinct batches; parse retry requests: 1; single-case fallback calls: 0
Input tokens: 4261443
Output tokens: 296158
Total tokens: 4557601
Average tokens per request: 9115.20
Estimated total cost (USD): 0.000000
Estimated cost per request (USD): 0.000000
Valid model output cases: 500
LLM judged cases: 500; code-only deterministic cases: 0
Offline response replays: 500; stale prior verdicts: 0
No-model cases (0): none observed
Unjudged case IDs (0): none

## Projection to 500 requests

Measured agent calls/case: 1.30; projected agent requests including retries: 649
Measured judge calls/judged case: 0.23; projected judge calls: 0
Projected agent tokens: 3177066; projected judge tokens: 0
Projected combined tokens: 3177066
Projection assumes the measured pilot mix; no model call or verdict is inferred for an unrun case.

## Models

- gemini-free/gemini-3.5-flash-lite: 761 calls, 4261443 input tokens, 296158 output tokens, estimated $0.000000.

## Scoped correction and quota accounting

- Replay ran twice over all 500 saved model outputs with zero provider calls. The original Pacific quota date `2026-12-12` remains recorded at 478/480; the active Pacific quota date `2026-12-13` ended this correction at **442/480** (38 attempts unused).
- This correction added one free-tier agent request for case_52 because its saved rationale contained an incorrect metric and lacked the audit limitation. It added two free-tier judge requests, one each for changed cases case_52 and case_457. The case_52 agent's first refreshed rationale was still insufficient, so code generated the final explanation from the computed plan and audit source; no second agent call occurred.
- Final totals from all saved traces: 500 valid model outputs, 500 genuine LLM judgments, zero code-only/no-model/unjudged cases, and zero stale verdicts. The two targeted rejudges passed. No paid requests were used; both model token costs remain zero.
