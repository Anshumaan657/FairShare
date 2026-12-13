# Model usage and cost

## Quota window and completed run

- The prior quota window was Pacific quota date `2026-12-12`; its recorded usage was `478/480` before midnight Pacific.
- The full checkpoint-resumed run used Pacific quota date `2026-12-13` after the `13:30 IST` reset. The runner used 438 requests for all 500 agent outputs and 500 judgments; one additional request rejudged `case_209` after the offline consistency fix. Final local quota count: `439/480`.
- The first-25 progress checkpoint reported 25 new cases, 27 agent attempts, 9 judge requests, and 36 requests used in the new window. The runner continued because no stop rule fired.
- Across the complete saved trace, there were 648 agent attempts, 111 judge requests, and 759 total attempts. Provider retries: 0. One judge parse retry occurred before the reset on the prior quota date; there were no judge parse failures after reset. All judgments used batches of up to five, except targeted one-case rejudging.
- The final run completed all 500 cases: 500 valid model outputs, 500 genuine LLM judgments, 0 code-only verdicts, 0 no-model cases, 0 unjudged cases, and 0 stale verdicts. The review evaluation reused saved verdicts, so its forward projection reports zero additional judge calls; the 111 actual judge requests are reported above.

Requests in evaluated run: 500
Model calls: 758
Request attempts (including retries): 759
Provider retries: 0; judge parse retry requests: 1; combined retry actions: 1
LLM judge attempts (including retries): 111
Judge requests (including retries and single-case fallbacks): 111
Judge case submissions: 528; distinct completed verdicts: 500; maximum group size: 5
Judge parse failures: 1 across 1 distinct batches; parse retry requests: 1; single-case fallback calls: 0
Input tokens: 4248538
Output tokens: 295434
Total tokens: 4543972
Average tokens per request: 9087.94
Estimated total cost (USD): 0.000000
Estimated cost per request (USD): 0.000000
Valid model output cases: 500
LLM judged cases: 500; code-only deterministic cases: 0
Offline response replays: 500; stale prior verdicts: 0
No-model cases (0): none observed
Unjudged case IDs (0): none

## Projection to 500 requests

Measured agent calls/case: 1.29; projected agent requests including retries: 648
Measured judge calls/judged case: 0.22; projected judge calls: 0
Projected agent tokens: 3171253; projected judge tokens: 0
Projected combined tokens: 3171253
Projection assumes the measured pilot mix; no model call or verdict is inferred for an unrun case.

## Models

- gemini-free/gemini-3.5-flash-lite: 758 calls, 4248538 input tokens, 295434 output tokens, estimated $0.000000.
