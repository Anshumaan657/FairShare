# FairShare Architecture Decisions

This log is append-only. Add a dated entry before making the associated architecture, library, schema, or API change. Do not rewrite prior entries; record reversals as new decisions.

## 2026-12-12T19:08:45+05:30 — Read-only data layer and provider boundary

- **Status:** Accepted
- **Context:** The challenge inputs are CSV, Markdown, local media, and multiple SQLite databases. Evidence must be filtered at each request's `as_of`; tests must avoid paid model calls; the final run needs resumability and auditable evidence.
- **Decision:** Use Python's standard-library `sqlite3` with read-only database connections and parameterized queries. Keep deterministic data/evaluation logic separate from an injected `ModelProvider` interface; tests use a fake provider. Store derived per-case checkpoints and traces outside version control.
- **Alternatives rejected and why:** A heavy ORM or agent framework adds setup and dependency surface without improving the fixed local data contract; direct vendor SDK calls in business logic would make mocked tests and model-provider substitution harder.
- **Consequences:** No runtime dependency is required for core query/allocation code. Model-dependent features remain behind a replaceable provider adapter and cannot run until configured. SQLite, output schemas, and provider calls need independent validation.

## 2026-12-12T19:09:55+05:30 — EvidenceStore API and temporal limit handling

- **Status:** Accepted
- **Context:** The agent needs repeatable case-scoped evidence from several SQLite files, with request-specific reporting cutoffs. Ad-limit rows include revisions and natural-language reasons, and local creative paths must remain confined to `dataset/media/`.
- **Decision:** Add a read-only `EvidenceStore` API for request, brief, eligible scopes, deliveries/reports, A/B evidence, ad-limit candidates, and creative metadata. Keep raw records and source IDs intact. Filter historical reports by `reported_on <= as_of`; surface pending rows explicitly. Ad-limit resolution will first exclude rows reported after or effective after `as_of`, then interpret reason/revision language and select the applicable current revision per `(scope_id, ad_id)` rather than taking a minimum across history. If revision status is ambiguous, return an unresolved-limit flag for conservative planning. Resolve every asset path under the media root before opening it.
- **Alternatives rejected and why:** Joining every table in one large query obscures source lineage and makes missing/pending rows hard to represent. Treating all ad-limit rows as simultaneous caps contradicts the revision language and can incorrectly zero a placement.
- **Consequences:** Evidence is auditable and can be unit-tested against synthetic SQLite fixtures. Temporal filtering and reason interpretation are separate testable steps. The model may propose extracted constraints, but code validates date fields, record IDs, scope/ad identities, amount/count units, and media paths.

## 2026-12-12T19:16:46+05:30 — Ranked cap-fill allocation and sample scoring

- **Status:** Accepted
- **Context:** The sample plans allocate across ads and scopes, with independent ad-local and shared scope caps. Requests use three objectives and may provide signed block rules, minimum evidence requirements, or net-value terms. The 37 worked outputs are references, not labels to encode.
- **Decision:** Represent each admissible ad/scope option with observed primary/secondary metrics, a ranking score, independent cap sources, and any request-specific block/capacity conversion. Rank passing options by objective, allocate to each until its ad cap, shared scope cap, budget, or validated unit capacity binds, then continue to the next passing option. Use `Decimal` for USD and stable deterministic tie-breaks. Build the sample scorer in the same change; load `sample_output.csv` at runtime and compare allocation keys/amounts, leftover budget, and metric values/statuses. Emit a mismatch ledger with per-field reasons and numeric tolerance matching the published rounding.
- **Alternatives rejected and why:** Taking the minimum of all historical ad-limit rows treats revisions as simultaneous. Allocating without spill leaves supported budget unused. Hard-coded expected choices would overfit samples and fail unseen requests.
- **Consequences:** Allocation behavior remains reproducible and independently testable. A sample mismatch means either the policy is incomplete or a discrepancy needs explicit review; the scorer reports it and never patches the generated plan.

## 2026-12-12T19:22:55+05:30 — Snapshot selection and pooled metric status

- **Status:** Accepted
- **Context:** Outcome and secondary databases contain multiple dated snapshots for a delivery, with nullable counts and explicit settlement dates. Summing snapshots would double count; mixing pending and confirmed cohorts would misstate both optimization and protection metrics.
- **Decision:** For each delivery/event or delivery/secondary-metric, select the latest report published by `as_of`. Aggregate only compatible settled rows by summing spend, qualifying counts, and secondary numerator/denominator before calculating ratios. Any pending/missing row makes the pooled result pending/unavailable rather than silently dropping the cohort. Conflicting measurement definitions or secondary windows invalidate pooling. A measured zero remains zero; a zero denominator is unavailable.
- **Alternatives rejected and why:** Summing every snapshot double-counts repeated publications. Averaging per-delivery rates or dropping pending deliveries creates biased rates and costs.
- **Consequences:** Metric aggregation is pure and testable independently from ranking and model explanations; the evaluator can reconstruct its input arithmetic from cited report IDs.

## 2026-12-12T19:28:43+05:30 — Bounded model/tool loop and source-validated terms

- **Status:** Accepted
- **Context:** The agent must use models for question parsing, selective creative inspection, and explanation, while deterministic Python retains control of metrics, eligibility, caps, and allocation. Inputs and creative text can contain prompt injection; the run needs auditable traces and a hard cost/turn bound.
- **Decision:** Use a provider interface with a configurable OpenAI-compatible transport, a six-model-turn maximum per case (tool selection included), an allowlisted read-only tool registry, bounded tool output, and per-case JSONL traces containing calls, sources, usage, errors, and estimated cost but never credentials or media bytes. Require extracted terms to include exact source text and source ID; code validates the source substring, term type/unit/date, referenced ad/scope IDs, and request bounds before a term can affect allocation. Model output may describe creative/comparison decisions but cannot directly set calculated metrics or bypass deterministic constraints.
- **Alternatives rejected and why:** An unbounded autonomous loop risks cost and deadline overruns. Free-form model recommendations without source validation are not auditable. Direct filesystem/SQL tools would expose unsafe capabilities.
- **Consequences:** Model calls are replaceable and fully mockable in tests. Paid calls remain disabled until explicitly approved. Any invalid term or exhausted loop is visible and cannot silently change allocation.

## 2026-12-12T19:43:18+05:30 — Resumable runner and per-case evaluator

- **Status:** Accepted
- **Context:** The deliverable requires 500 output rows, resumability after partial failures, an auditable sample scorer, a verdict for each scored request, and a whole-agent evaluator that inspects retrieved evidence and decision constraints. Model execution must remain bounded and explicitly gated.
- **Decision:** Add a CLI runner that processes each request independently, persists atomic checkpoints keyed by input/evidence/model configuration, and writes validated CSV rows incrementally. Keep metric aggregation, cap revision selection, eligibility, allocation, and output validation deterministic; use the bounded provider for question-specific evidence terms, creative inspection, and rationale. Add deterministic decision checks and an optional bounded LLM judge that emits one verdict per request; score the 37 worked plans on placements, amounts, leftover, and metrics.
- **Alternatives rejected and why:** A single all-or-nothing batch loses completed work after interruption. Model-authored allocation breaks cap enforcement. An LLM-only evaluator cannot reliably verify arithmetic and hard limits.
- **Consequences:** The pipeline can resume from a known case checkpoint and preserve every case result; paid model execution is opt-in and traceable. The judge adds cost only when explicitly enabled.

## 2026-12-12T20:09:44+05:30 — Local ignored provider configuration

- **Status:** Accepted
- **Context:** The execution environment has no provider variables set. The user must be able to configure a provider for the paid pilot without sending credentials in chat or committing them.
- **Decision:** Keep process environment variables as the primary configuration and support an optional repository-root `.env` file parsed as literal key/value lines for only the documented `FAIRSHARE_*` keys. Existing process variables take precedence; parsing never evaluates shell syntax or logs values. Keep `.env` ignored and track only `.env.example` with empty placeholders.
- **Alternatives rejected and why:** Asking the user to paste a key into chat would expose a secret. Requiring an installed dotenv package adds dependency/setup risk under the deadline.
- **Consequences:** The provider can be configured locally for the pilot and full run while credentials remain out of source control and traces.

## 2026-12-12T20:12:07+05:30 — Keep provider credentials out of media subprocesses

- **Status:** Accepted
- **Context:** Creative inspection invokes ffmpeg on local media after the provider key is loaded into the runner process. Inheriting the complete process environment would expose that key to a parser handling untrusted media.
- **Decision:** Invoke ffmpeg with only a small allowlist of runtime variables (`PATH`, locale, and temporary-directory settings); never pass provider or arbitrary caller environment variables to the child process.
- **Alternatives rejected and why:** Default environment inheritance unnecessarily shares credentials with a complex media parser. Scrubbing a handful of named secret variables is fragile because providers may use different key names.
- **Consequences:** ffmpeg can read local assets without access to model credentials; the environment boundary is covered by a unit test.

## 2026-12-12T20:13:45+05:30 — Validated submission packaging

- **Status:** Accepted
- **Context:** The challenge expects a code ZIP containing reproducible code, full-run traces, and evaluation reports, while excluding the corpus, caches, checkpoints, local secrets, and generated CSV/zips.
- **Decision:** Add a standard-library packaging command that takes the full-run trace directory explicitly, validates 500 output rows plus 500 evaluator verdicts and usage reporting, and archives only code deliverables with generated traces under `traces/`. Exclude local config, caches, checkpoints, build artifacts, and nested archives.
- **Alternatives rejected and why:** A broad recursive archive can leak `.env`, temporary artifacts, or dataset files. Manual ZIP selection is easy to get wrong under the deadline.
- **Consequences:** Packaging fails visibly when required run artifacts are missing and produces a code ZIP with the repository's prescribed internal paths.

## 2026-12-12T20:18:51+05:30 — Typed effect for model-extracted restrictions

- **Status:** Accepted
- **Context:** Request and creative text can state question-specific placement or creative restrictions. Exact source citations alone do not let deterministic planning know whether a cited string excludes an ad or is descriptive.
- **Decision:** Preserve a validated `effect` on extracted restriction terms with only `exclude` or `note`. The model links exclusions to evidenced ad/scope IDs; deterministic planning applies only linked exclusions and surfaces unlinked restrictions as warnings. All effects remain grounded in exact source text and source IDs.
- **Alternatives rejected and why:** Inferring exclusion from free-form text in Python is brittle. Letting model prose directly suppress or allocate placements bypasses a validated interface.
- **Consequences:** Question-specific exclusions can affect eligibility while descriptive restrictions remain visible; ambiguous unlinked terms cannot silently zero a placement.

## 2026-12-12T20:22:21+05:30 — Evaluator subset mode for bounded pilots

- **Status:** Accepted
- **Context:** The first approved model run is a ten-case pilot and must be evaluated with the same evidence/reasoning/decision workflow and optional LLM judge before the separately gated 500-case run.
- **Decision:** Allow the evaluator CLI and API to select explicit scored case IDs and write pilot reports to a separate directory. Preserve the complete scored request set as the default and the required full-run report path for final evaluation.
- **Alternatives rejected and why:** Running the 500-case evaluator against a ten-row pilot creates hundreds of misleading missing-output failures and conflates pilot usage with full-run usage. Hand-written pilot checks duplicate evaluator logic.
- **Consequences:** Pilot metrics and LLM judge can be measured on ten varied requests without overwriting the final report or starting the full run.

## 2026-12-12T20:29:00+05:30 — Surface rejected model recommendations

- **Status:** Accepted
- **Context:** Source-invalid question terms, creative suggestions, or comparisons are rejected by validation and traced, but the CSV plan previously omitted those rejections, making the user-facing reason for a conservative plan hard to see.
- **Decision:** Preserve rejected term/creative/comparison summaries on `AgentResult` and surface bounded rejection reasons in the plan's decision warnings and citations. Keep rejected objects out of the actionable output arrays.
- **Alternatives rejected and why:** Silently dropping invalid model output hides uncertainty. Emitting rejected claims as recommendations would weaken citation guarantees.
- **Consequences:** The plan remains conservative while its report shows which model claims failed source/shape validation.

## 2026-12-12T20:35:25+05:30 — Zero remaining units are a binding cap

- **Status:** Accepted
- **Context:** Dollar conversion is unknown for some `remaining_capacity` records. The rule must avoid inventing a dollar ceiling while still respecting an explicitly exhausted inventory limit.
- **Decision:** If the selected applicable record says `remaining_capacity = 0`, set its spend ceiling to $0 because no positive unit capacity remains. For positive unit counts, require a cited price/conversion; otherwise warn and do not infer a dollar cap.
- **Alternatives rejected and why:** Treating every unknown capacity as $0 would suppress supported spend; ignoring an explicit zero would allocate against exhausted inventory.
- **Consequences:** The zero case is the only unit count that binds without a price conversion, and both zero and positive unknown capacities remain visible in evidence warnings.

## 2026-12-12T22:XX:XX+05:30 — Gemini free-tier provider, quota safety, and compatibility

- **Status:** Proposed
- **Context:** The user set a strict $0 budget, requires no billing or paid-model calls, selected `gemini-3.5-flash-lite` through Google's OpenAI-compatible endpoint, and requires live model availability checks, image/tool/JSON compatibility, signature preservation, quota throttling and recovery, per-case usage, and a feasibility estimate. The user's key is local in ignored root `.env` and must never enter logs, traces, or commits.
- **Decision:** Use the exact endpoint `https://generativelanguage.googleapis.com/v1beta/openai/`, model `gemini-3.5-flash-lite`, and zero input/output token cost. Enforce an explicit verified-free model allowlist and the exact Gemini host/path; do not add billing or automatic paid fallback. Preserve complete raw assistant messages and `extra_content.google.thought_signature` verbatim in conversation history. Add optional RPM/TPM/RPD settings from environment with no guessed quota defaults; count model calls, retry attempts, and judge calls in persistent local usage state. Retry transient 429s with bounded exponential backoff/Retry-After, while daily-quota exhaustion checkpoints and stops the batch. Give each case its precomputed source evidence at the first prompt and retain local creative-inspection cache. Record per-case no-model reasons and a measured-token projection for 500 agent plus judge runs.
- **Alternatives rejected and why:** A native Gemini SDK rewrite adds more migration surface than needed for the existing OpenAI-compatible transport. Hardcoding quota values would misrepresent project-specific dynamic limits. Falling back automatically to a different model could cross quota/signature/model behavior boundaries and conceal an exhausted model. Billing-enabled paths violate the explicit $0 limit.
- **Consequences:** The model transport remains replaceable and testable; actual live model IDs must come from the key's list endpoint and selected model docs. Unknown RPM/TPM/RPD values remain visibly unknown until configured from AI Studio. Local cache/checkpoint/usage state contains no provider key.

## 2026-12-12T22:12:04+05:30 — Correct timestamp on Gemini provider decision

- **Status:** Accepted
- **Context:** The preceding entry was appended with a timestamp placeholder because the clock output had not yet been read. DECISION.md is append-only, so the original text is retained for audit.
- **Decision:** Record the actual session timestamp here and treat the preceding Gemini free-tier decision as made at this timestamp.
- **Alternatives rejected and why:** Editing or removing the prior entry would violate the append-only decision record.
- **Consequences:** The original entry remains visibly marked with its placeholder; this correction supplies the real timestamp without rewriting history.

## 2026-12-12T22:20:00+05:30 — Confirm Gemini free-tier compatibility and quota controls

- **Status:** Accepted
- **Context:** The live Google docs identify `gemini-3.5-flash-lite` as stable, with image/video/audio/PDF inputs, function calling, and free-tier input/output. Google's OpenAI-compatible docs confirm the endpoint and chat completions; its rate-limit docs say RPM/TPM/RPD vary by project and RPD resets at midnight Pacific. The API key's `/models` endpoint returned 70 models, including the selected model.
- **Decision:** Configure this single model only, with zero token rates and no fallback. Keep exact quota values as optional environment settings. Use certifi CA roots with normal TLS verification; preserve raw assistant messages for tool round-trips; bound local request throttling and 429 retries; write pilot usage and resume state without credentials.
- **Alternatives rejected and why:** Guessing quota defaults would falsely imply project limits. A dynamic fallback list risks selecting a model with different free-tier access or billing. Disabling certificate checks to bypass a local CA issue would remove transport authentication.
- **Consequences:** Documentation and configuration distinguish verified model capability from project-specific quota and availability. The remaining exact RPM/TPM/RPD values are unknown until read from the AI Studio dashboard.

## 2026-12-12T22:18:07+05:30 — Correct compatibility decision timestamp

- **Status:** Accepted
- **Context:** The prior entry's timestamp was entered as a rounded estimate before checking the session clock. This decision record is append-only.
- **Decision:** Use this exact session timestamp for the compatibility decision immediately above.
- **Alternatives rejected and why:** Rewriting the previous entry would violate the append-only record.
- **Consequences:** Both entries remain in the record; this entry records the verified timestamp.

## 2026-12-12T22:25:30+05:30 — Live Gemini compatibility smoke path

- **Status:** Accepted
- **Context:** Unit tests can verify request construction and raw-message retention, but only a live free-tier request can validate this key's image/tool/JSON path and signature round-trip.
- **Decision:** Add an explicit standalone smoke command that sends one local image to the verified free model, offers one harmless test function, preserves the returned assistant message into a second turn, and parses the real JSON response. Store request/response/token records without headers or credentials in an ignored trace directory.
- **Alternatives rejected and why:** Treating mocked compatibility tests as proof of live endpoint behavior would overstate validation. Logging the authorization header or encoded image would expose secrets or inflate traces unnecessarily.
- **Consequences:** A two-request $0 test checks live capability and reports actual tokens before the case pilots; it remains separate from agent-run projection.

## 2026-12-12T22:27:59+05:30 — Accept a single fenced JSON response

- **Status:** Accepted
- **Context:** The live free-tier smoke returned a valid JSON object wrapped in one Markdown JSON fence; strict parsing rejected the otherwise usable response.
- **Decision:** Normalize only one whole-response ```json or ``` fence before JSON decoding. Continue rejecting surrounding prose, multiple objects, non-object output, and model-authored allocation fields.
- **Alternatives rejected and why:** Loose substring extraction could accept hidden prose or multiple conflicting objects. Requiring bare JSON failed on a common formatting variation observed live.
- **Consequences:** The response remains bounded and schema-checked, while ordinary fenced JSON can pass the existing typed validation.

## 2026-12-12T22:31:57+05:30 — Select pilot cases from request evidence needs

- **Status:** Accepted
- **Context:** Pilot coverage must include four requests with explicit test-slot requirements and varied objectives, without hardcoded case IDs. Usage must count agent and judge work per case and project a 500-case total from measurements.
- **Decision:** Select cases by question-text indicators for test slots and evidence-intensive creative/comparison judgement, spread objectives and campaigns when available, and persist the selected IDs as a generated local artifact. Keep two- and ten-case stages independently runnable; report real per-case requests/tokens/retries and model-usage projections.
- **Alternatives rejected and why:** Fixed case IDs would overfit a test set and become stale if the corpus changes. Selecting only the first ten requests would not guarantee slot and objective coverage. Estimating from configured prices alone would not measure actual quota use.
- **Consequences:** The pilot case list is reproducible from current requests, includes at least four validated slot-language cases, and creates no model output or verdict until a real call completes.

## 2026-12-12T22:38:25+05:30 — Respect explicitly fixed booking alternatives

- **Status:** Accepted
- **Context:** The first live pilot exposed a request with fixed, non-proratable booking bundles and projected outcomes. Historical efficiency allocation mixed those alternatives and could violate the request's combined projected secondary limit.
- **Decision:** Let the model extract each explicit fixed booking option as a source-quoted structured term. Python validates exact source, known ad/scope and market, cited dollar/count values, current caps, budget, and combined secondary numerator/denominator; it then ranks and selects a whole passing option under the stated objective. Record projected metrics distinctly and have the evaluator recompute the option from validated trace terms.
- **Alternatives rejected and why:** Regex parsing of arbitrary option prose is fragile. Directly accepting model allocations would bypass cap and secondary-limit enforcement. Reusing historical metrics would ignore fixed projected counts.
- **Consequences:** The new path is generic for clearly stated fixed options, preserves deterministic enforcement, and leaves ambiguous/unvalidated options unfunded with a warning.

## 2026-12-12T22:52:47+05:30 — Fail closed on unvalidated fixed alternatives

- **Status:** Accepted
- **Context:** The live retry extracted fixed options but cited a campaign brief instead of the request, so the source validator rejected all three; the planner then fell back to historical allocation and violated the user's fixed-choice instruction.
- **Decision:** Require fixed request alternatives to cite the request ID and exact request text. If the request explicitly says alternatives are fixed and non-proratable but no option validates, suppress historical fallback and leave the budget unallocated with a visible reason.
- **Alternatives rejected and why:** Falling back to historical candidates can manufacture a prorated mix the request forbids. Trusting option terms cited from a different source can detach option values from the request under evaluation.
- **Consequences:** Uncertain fixed-option extraction is conservative and reviewable; valid whole-option plans still use deterministic cap and combined-secondary checks.

## 2026-12-12T23:00:44+05:30 — Validate and compute test-slot feasibility

- **Status:** Accepted
- **Context:** The measured two-case Gemini pilot passed the fixed booking check but the judge found a request that required selecting the largest feasible A/B inventory slot by a settlement deadline. Existing extracted terms and output did not model slot arm capacity, delivery time, review time, or separate test expense.
- **Decision:** Add a structured `test_slot_option` extracted only from exact request or currently applicable ad-limit reason text, with record IDs, ad/scope linkage, quoted numeric and date evidence, USD price, arm minimum/capacity/rate, start date, and review days. Python will validate the cited source and recompute sample capacity, full delivery and review dates, request deadline, and remaining total budget after rollout. Among feasible options choose the largest sample, then smallest cost; report each option's checks in `comparisons_json`. Test expense is reported separately and does not reduce rollout leftover. If no option validates, say the test could not be verified and do not fabricate a selection.
- **Alternatives rejected and why:** Free-form model claims cannot prove inventory/date arithmetic. Treating test expense as rollout spend breaks the existing output contract. Guessing missing slot terms creates unsupported recommendations.
- **Consequences:** The evaluator can recompute slot feasibility from traced source-validated terms; requests with unavailable inventory detail remain explicit and conservative.

## 2026-12-12T23:14:19+05:30 — Repair rejected slot citations within the turn budget

- **Status:** Accepted
- **Context:** The model sometimes quoted an option sentence but omitted shared start/review terms, or used an ellipsis that failed exact-source validation. Simply dropping the option left a required test unplanned even though current source evidence was present. The agent already has a strict six-turn ceiling.
- **Decision:** Permit one repair turn for rejected `test_slot_option` terms, including validator reasons and current applicable ad-limit source text. Require exact contiguous quotes without omissions; validate shared timing values against the full cited record. Preserve the existing turn/tool bounds and trace the repair attempt. Deterministic code still calculates feasibility and final explanation.
- **Alternatives rejected and why:** Treating an invalid quote as valid weakens evidence guarantees. Inferring slot details from prose in Python would create a brittle parser. Unbounded retries could exceed the free quota and turn limit.
- **Consequences:** A source-backed option can be repaired once without relaxing validation; unresolved or repeated failures remain unplanned and visible.

## 2026-12-12T23:22:38+05:30 — Persist pilot case-level usage

- **Status:** Accepted
- **Context:** The pilot CLI printed per-case agent/judge request attempts, retries, and tokens, but only persisted run-level usage and evaluation reports. Case-level numbers must remain reviewable after the command exits.
- **Decision:** Persist the pilot's computed case-usage rows as JSON and a compact Markdown table in that run's ignored artifact directory, next to outputs, checkpoints, and evaluation reports. Derive all counts from the saved case traces; do not fabricate usage for missing calls.
- **Alternatives rejected and why:** Relying on terminal scrollback loses measurements and weakens reproducibility. Recounting traces manually duplicates logic and risks inconsistent totals.
- **Consequences:** Each completed pilot has a durable case-level usage record; raw traces remain the source of truth and contain no API key.

## 2026-12-12T23:33:36+05:30 — Throttle retries, batch judges, and enforce run freeze

- **Status:** Accepted
- **Context:** The user supplied the live project limits (15 RPM, 250,000 TPM, 500 RPD, 81 currently used), a $0 billing constraint, a 480-request daily stop with reset/resume at 13:30 IST, five-case judging batches, and a final prompt/model freeze requirement. Local attempt accounting showed a higher count than the dashboard snapshot, so execution must trust the more conservative local counter.
- **Decision:** Set local RPM/TPM/RPD to 10/180,000/480 and count each retry as a separate attempt. Keep full evidence in the initial prompt and avoid redundant evidence-tool calls; invoke extra turns only for missing detail or media. Judge groups of five in one request, require exactly one typed verdict per requested case ID, trace the batch once, and disclose batch/token attribution in usage reports. Add a generic one-complete-reservation constraint and source-derived test-budget feasibility; pending secondary evidence cannot support applying a treatment edit. Persist a freeze manifest for model and prompt fingerprint before any full run.
- **Alternatives rejected and why:** Counting retries only after completion can overshoot Google's RPD. A single group verdict obscures per-case accountability. Repeating already supplied evidence consumes quota. Trusting free-form rationale over settled metric status can recommend an unsafe edit. Starting a full run before validating a prompt/model fingerprint risks inconsistent results.
- **Consequences:** Pilot measurement includes judge batching and conservative request counts. Full-run ordering, checkpoints, daily stop, and reset schedule are documented and will remain gated until the user confirms after reviewing the new pilot.

## 2026-12-12T23:49:12+05:30 — Apply supplied Gemini quota and batch-verdict accounting

- **Status:** Accepted
- **Context:** The user confirmed 15 RPM, 250,000 TPM, and 500 RPD for `gemini-3.5-flash-lite`, with 81 requests used in the dashboard and no billing. The persisted local attempt count is 84, so the run must conservatively honor that higher starting count. The user requires at most five independent case verdicts per judge request and a 480-attempt stop.
- **Decision:** Set `.env` and `.env.example` local throttle values to 10 RPM / 180,000 TPM / 480 RPD. Count every network attempt, including retries, before sending. Submit judge payloads in batches of at most five; validate exactly one typed verdict per requested case ID and report any missing/duplicate/unknown result as an error. Store one batch trace with its complete case ID set and link each per-case verdict to it. Attribute shared judge request/token use evenly in per-case views, while using undivided run-level trace totals for projections. Freeze both agent and judge prompts together with the selected model identity; reject full-run startup if the manifest is absent or does not match. Full-run input order is based on request complexity and each case remains independently checkpointed.
- **Alternatives rejected and why:** Using the dashboard's lower snapshot despite higher local attempts could exceed the stated daily cap. A single verdict for a batch would prevent per-case review. Duplicating full batch token totals on every case would inflate usage. A model-only freeze would allow prompt drift mid-run.
- **Consequences:** The ten-case pilot can measure the exact judge-call reduction and case-level attribution. Full execution remains gated by successful pilot review and explicit user confirmation.

## 2026-12-13T00:01:00+05:30 — Repair invalid decision-critical evidence terms once

- **Status:** Accepted
- **Context:** The bounded agent already had one citation-repair turn for test-slot options. Invalid exact quotes or units on single-reservation, signed block-price, unit-contribution, incentive, or minimum-test-budget terms can otherwise silently prevent a supported decision, while unbounded retries threaten the free quota.
- **Decision:** Permit the existing single repair turn when any decision-critical typed term fails code validation. Include validator feedback, the exact request question, and only current applicable ad-limit reasons. Require a complete response that preserves accepted terms, quotes exact source text, and omits unsupported terms. Keep the six-turn ceiling and do not retry a second time.
- **Alternatives rejected and why:** Accepting unvalidated terms weakens spend safety. Repairing every creative/comparison field would waste requests on non-binding claims. Repeated correction loops could overspend the quota and obscure unresolved evidence.
- **Consequences:** A necessary term correction can use one additional free-tier call; unresolved terms remain rejected and are surfaced to the evaluator.

## 2026-12-13T00:08:56+05:30 — Require signed per-outcome value for net-value reservations

- **Status:** Accepted
- **Context:** In the first quota pilot, the agent extracted complete block prices and correctly described case 282's positive net value, but omitted the signed per-order contribution terms. The deterministic allocator therefore left the full budget unallocated. The generic term repair did not trigger because the term was missing rather than malformed.
- **Decision:** For net-value requests without a structured outcome value, detect current applicable ad-limit reasons that explicitly state contribution per qualifying outcome and require one validated `unit_value_usd` per such limit before allocation. If absent, allow the single existing repair turn with those current source records. Clarify that `fixed_booking_option` terms require source-stated complete allocations/counts; full-budget reservation comparisons should use signed block and contribution terms, with projected counts calculated in Python.
- **Alternatives rejected and why:** Inferring per-order contribution from historical aggregate revenue would not be supported by the signed terms. Treating a model rationale as a substitute for a typed value cannot safely rank options. Adding a case-specific fallback would violate the no-hardcoded-case rule.
- **Consequences:** The planner remains fail-closed on missing value terms, while the agent receives one bounded chance to cite them before leaving supported spend unallocated.

## 2026-12-13T00:17:05+05:30 — Require and evaluate per-arm minimum test budgets

- **Status:** Accepted
- **Context:** The second pilot omitted case 490's explicit $28 media minimum per arm, so the output did not compare the $56 test minimum with the $41 rollout remainder. Other slot tests with similar question language extracted this term correctly; the evaluator did not yet detect the omission.
- **Decision:** Add a generic request-language cue for per-arm minimum/setup requirements. When such a cue exists, require a source-validated `test_budget_requirement`; if it is missing, use one bounded repair turn and emit an explicit infeasibility/completeness failure rather than inventing a price. Have the evaluator check extraction and recompute the budget comparison from the validated term.
- **Alternatives rejected and why:** Treating absence as “no test cost” can make an unsupported test appear feasible. Parsing numeric prices into the allocator would bypass the required model extraction and exact source citation. Case-specific logic would hardcode the known sample.
- **Consequences:** Case 490 will be checked using its exact request text, while other cases only activate this requirement when their wording provides a per-arm minimum or setup fee.


## 2026-12-13T00:28:24+05:30 — Validate model explanations against computed rankings
- **Status:** Accepted.
- **Context:** The quota-batched pilot allocated case 282 to ad 34 using the computed net-contribution ranking, while the model rationale called ad 33 stronger and described ad 34 as lower contribution. The batched LLM judge missed that contradiction, and rejected model terms were leaking into the customer-facing rationale.
- **Decision:** Keep model-authored rationale when it is consistent, but check ad-specific comparisons of the primary metric against the same eligible candidates and allocator ranking. When a conflict is detected, replace the conflicting rationale with a concise explanation derived from the selected candidate, spend, primary metric, and secondary-limit result; record the correction in comparisons/evidence references for audit. Keep validation warnings in evidence references, not the customer-facing rationale. Add deterministic regression coverage and rerun the varied pilot plus independent judge.
- **Alternatives rejected and why:** Trusting only the LLM judge already failed on this example. Replacing all model explanations would remove useful model interpretation even when it is sound. Asking for a second model call on every case would add quota use and latency for no benefit where the first explanation is correct.
- **Consequences:** Explanations remain model-authored when factual checks pass; detected primary-metric contradictions fail closed to a Python explanation tied to computed metrics. This is a bounded guard for explicit ad-specific primary-metric comparisons, not a general natural-language proof system.


## 2026-12-13T00:37:21+05:30 — Require explicit placement-linked exclusion evidence
- **Status:** Accepted.
- **Context:** A pilot model turned positive targeting guidance (“US and Canada”) into an unlinked exclusion that removed the eligible US placement in case 433. The model was instructed not to create unlinked blanket exclusions, but term validation allowed one.
- **Decision:** A restriction with `effect=exclude` must cite a known ad or scope and quote source text with an explicit prohibition, ineligibility, or non-serviceability cue. Unlinked or merely descriptive/positive targeting text remains a rejected model term and cannot alter allocation. Preserve the reason in evidence references and add unit/integration regressions.
- **Alternatives rejected and why:** Trusting the model's `exclude` label can zero eligible placements from broad target descriptions. Treating every mention of a market as an exclusion would misread desired audiences as prohibitions.
- **Consequences:** Only source-supported exclusions can constrain spend; ordinary brief targeting guidance remains explanatory. The rule adds no campaign-specific labels and leaves ambiguous claims unallocated only when other evidence fails.


## 2026-12-13T00:38:12+05:30 — Extend rationale checks to numeric sign and selection claims
- **Status:** Accepted.
- **Context:** A fresh model response described a positive computed net contribution as negative and named the losing ad as selected. The first consistency guard only handled comparative adjectives and did not catch sign or selection claims.
- **Decision:** Validate ad-specific positive/negative primary-metric claims and named selected/funded claims against the planner's eligible ranking and actual allocations. Rebuild a conflicted explanation from computed values; preserve the audit event and keep raw contradictory text only in the ignored trace.
- **Alternatives rejected and why:** A second judge call is not a reliable safety boundary; the existing judge missed this same inconsistency. Adding ad IDs to case-specific code would not generalize to other campaigns.
- **Consequences:** The guard covers explicit sign, comparative, and funded/selected assertions with known ad IDs; ambiguous prose remains subject to the independent LLM judge and evaluator checks.

## 2026-12-13T07:24:00+05:30 — Resume judge batches from saved per-case verdicts

- **Status:** Accepted
- **Context:** The approved 500-case execution must run in multiple quota windows. The evaluator currently starts judge batches again from batch 0001 on every invocation and judges every requested case, which would overwrite earlier batch traces and repeat successful judge calls when the full report is resumed after the 25-case checkpoint or daily quota reset.
- **Decision:** Before the first full-run model call, load only structurally valid `status=judged` verdicts from the existing per-case `judge_batch_link` trace event. Skip those cases in later judge batches, retry errors and unjudged cases, and continue batch numbering after the highest existing `judge-batch-NNNN.jsonl`. Keep deterministic checks/report generation for every requested case on each evaluation pass. Add mocked integration tests for saved-verdict reuse and monotonically increasing batch IDs.
- **Alternatives rejected and why:** Rerunning all judges would repeat successful paid/quota attempts; keeping only the first-25 report would leave the full run unevaluated; reusing only batch files without per-case links would make verdict recovery ambiguous. Editing or inventing verdicts is prohibited.
- **Consequences:** Evaluation can resume over multiple calls and quota days without repeating a successful verdict or overwriting its source batch trace. Existing errors remain eligible for retry; provider-level retry counts remain part of the shared usage trace.

## 2026-12-13T08:56:30+05:30 — Recover judge JSON parse failures without repeating agent runs

- **Status:** Accepted
- **Context:** A real five-case judge batch returned a response that could not be parsed as JSON. The five plans and their agent calls are complete, while the user authorized exactly one retry of that same batch followed by one judge request per case if parsing fails again. Future parse failures may continue until three distinct batches encounter the same failure pattern.
- **Decision:** Keep `JUDGE_BATCH_SYSTEM_PROMPT` and the frozen model unchanged. Classify parse failures separately from provider/quota errors. Retry an unparseable batch once with identical case IDs and prompt; if it remains unparseable and contains multiple cases, issue one independent single-case judge call per member. Do not issue a third attempt for a one-case batch. Link each final genuine verdict to its trace, preserve failed-call traces, and resume only cases without a valid saved verdict. Usage reporting must count all network attempts and batch/singleton calls without double-counting parse errors.
- **Alternatives rejected and why:** Editing the judge prompt would require explaining rerun scope and risks altering the frozen experiment. Fabricating or deriving judge verdicts from deterministic checks is prohibited. Re-running agent calls would waste quota and violate checkpoint guarantees.
- **Consequences:** The failed batch can be recovered without touching its five successful agent checkpoints. The controller can count distinct batches with parse failures and halt after three; each extra retry or singleton request is visible in quota state and traces.

## 2026-12-13T09:20:07+05:30 — Reconcile rationale recommendations with computed allocations

- **Status:** Accepted
- **Context:** An offline scan found completed plans whose rationale explicitly directed funding or comparatively preferred a placement that was not funded by the computed allocator. Existing validation missed imperative `Fund ad_X` language and non-primary comparisons about creative fit or secondary limits. The general repair must not encode case IDs, change the frozen model/prompt, or alter allocator decisions.
- **Decision:** Add a general placement-level rationale consistency check. Resolve ad and scope mentions against the computed funded placements; detect explicit funding/selection recommendations for an unfunded placement and explicit comparative endorsement of an unfunded option in an ad-to-ad comparison. When contradictory, replace the rationale with wording generated from the computed allocation and metrics. Preserve model rationale when it describes an unfunded option as rejected, ineligible, a test, or a non-selected comparison without endorsing it. Add unit tests for direct, comparative, negated, and multi-scope claims. Rejudge only the offline-scanned affected cases with genuine model calls, preserving all earlier verdict trace events.
- **Alternatives rejected and why:** Case-specific rewrites would hardcode answers and fail unseen cases. Re-running or changing prompts would introduce avoidable variance. Editing output rows by hand would break reproducibility; deterministic code must regenerate them.
- **Consequences:** A corrected computed rationale may be shorter than the model text and will prioritize the validated allocation. The original model text and verdicts remain in existing append-only traces and the ignored pre-rerun archive.

## 2026-12-13T09:22:33+05:30 — Amend scan count before rerun

- **Status:** Applied
- **Context:** The first offline pass used a narrower sentence heuristic and found nine cases. The implemented general detector also identifies `case_64`, whose rationale endorses an unfunded ad through a comparative creative-fit statement. No cases have been rerun yet.
- **Decision:** Use the implemented placement-level detector as the authoritative full checkpoint scan. It finds 10 affected cases among 120 completed checkpoints, within the user's rerun threshold. Preserve all ten original checkpoint rows and every preexisting judge-link event in the ignored archive before proceeding.
- **Alternatives rejected and why:** Proceeding with the nine-case list would leave one detected contradiction uncorrected. Changing the threshold or omitting the tenth case would violate the user's instruction.
- **Consequences:** Rerun and rejudge only case_64, case_157, case_171, case_242, case_304, case_326, case_407, case_452, case_516, and case_581. Expected observed volume is 13 agent turns plus two grouped judge requests, before provider retries.

## 2026-12-13T09:24:00+05:30 — Allow explicit rejudging without discarding prior verdict traces

- **Status:** Accepted
- **Context:** Ten regenerated plans need fresh, genuine independent judge verdicts, but each case already has an earlier verdict event that must remain auditable. Normal resume correctly reuses valid verdicts and therefore needs a narrow explicit rejudge control.
- **Decision:** Add a generic `rejudge_case_ids` option to the evaluator API and CLI. It bypasses saved verdict reuse only for named IDs included in the requested evaluation set; all new judge requests and links append to existing traces, preserving prior verdicts. Keep default resume behavior unchanged and validate ID-set consistency before calls.
- **Alternatives rejected and why:** Removing old trace events would violate append-only provenance. Rejudging every case would waste quota. Calling private judge functions outside the supported evaluator would make reporting and output linking less reliable.
- **Consequences:** The targeted rerun can update the latest genuine verdict per affected case while retaining each original verdict event and trace batch.

## 2026-12-13T09:43:52+05:30 — Validate multi-ad primary-metric claims against computed ranking

- **Status:** Accepted
- **Context:** Reviewing every completed judge verdict found five additional low-scoring plans where rationale compared multiple ads and recommended or praised a non-selected option. The first rationale guard was incomplete because the primary-metric validator skipped sentences mentioning more than one ad and did not link net-value per-unit comparisons to the ranked placement.
- **Decision:** Extend the general checker to inspect ad-specific claims within multi-ad sentences, including explicit signed contribution/per-unit comparisons and outcome or cost superiority. Compare the claimed favorable ad with the deterministic objective ranking for its scope. Expand direct action detection to generic phrases such as an ad that "should lead." Keep negation, rejected alternatives, test recommendations, and unrelated descriptions from triggering correction. Add regression tests for each claim shape.
- **Alternatives rejected and why:** Replacing every multi-ad rationale would discard valid evidence comparisons. Case-specific rules would hardcode answers. No prompt or model change is needed.
- **Consequences:** The detector can replace rationale with an allocation-based explanation when a multi-ad statement contradicts objective ranking. A complete offline scan of all successful checkpoints will determine additional affected IDs before any further reruns.

## 2026-12-13T10:05:00+05:30 — Require total contribution context for net-value rationale

- **Status:** Accepted
- **Context:** A low judge verdict can misread a correct total-net-value allocation when rationale cites only signed dollars per qualifying unit. Unit value alone does not determine the objective; historical qualifying volume and spend also matter. Case review showed a total-value sentence is clearer and reduces judge ambiguity.
- **Decision:** For `net_value` plans, when rationale discusses per-unit value without stating a total/overall/estimated net contribution or net value, replace it with computed allocation wording that states total estimated net contribution. This is a general quality rule and does not depend on case IDs. Preserve explicit evidence comparisons when they also state the total objective metric.
- **Alternatives rejected and why:** Rewriting only known false-verdict cases would be case-specific. Treating per-unit contribution as the objective would contradict the brief's total contribution objective.
- **Consequences:** The rationale scan may find additional completed cases requiring regeneration; count and projected requests must be reported before any further rerun.

## 2026-12-13T10:52:00+05:30 — Replay saved responses and label code-only verdicts

- **Status:** Accepted
- **Context:** Re-running a completed case can produce a different final answer and repeat successful agent requests. Raw, genuine model responses and precomputed evidence are already checkpointed in the case trace. Some monetary term kinds carry semantic units such as `qualifying_unit` or `block`, while their exact source quote uses `$`; rejecting those terms can suppress a supported allocation. Also, a no-allocation rationale may still claim that an ad was selected, especially when every candidate was excluded and the candidate list is empty. The final run may exhaust free-tier quota before all cases can receive an LLM judge verdict, while every case still needs a truthful evaluation record and a complete output CSV.
- **Decision:** Add deterministic replay of the latest saved final model response and saved evidence for completed cases, using the same source/type validation and planner without calling the provider again; record the source trace and replay status. For USD money kinds, normalize a semantic unit to USD only when the exact cited source explicitly uses `$` or `USD`, and reject explicit conflicting currencies. Detect direct funding/selection claims even when no placement is funded or eligible, and replace those claims with a computed no-allocation explanation. Rejudge only changed plans, keeping previous verdicts as stale trace history. Make final reports and the packager accept one independent verdict per case as either an actual LLM verdict or a clearly labeled deterministic code-only verdict, with LLM and code-only counts separate. Keep no-model cases separately identified.
- **Alternatives rejected and why:** Re-running every affected agent repeats successful model calls and may still yield different extracted terms; hand-editing rows or filling judge verdicts would fabricate results. Requiring an LLM verdict for all 500 cases makes a quota-limited but otherwise valid submission impossible. Silently marking a code-only result as judged would misrepresent evaluation evidence.
- **Consequences:** Replays are auditable and consume no provider quota. A raw model response is never promoted without normal exact-source and type validation. Deterministic verdicts show only the evaluator's code checks and never claim an LLM judgment. Trial packaging can validate the current partial artifacts separately from final packaging.
- **Date:** 2026-12-13 11:22 IST
- **Title:** Reconcile replay verdicts and resume by unresolved evidence terms
- **Status:** Accepted
- **Context:** Offline replay can temporarily change a plan before a general rationale-direction correction restores its original allocation and rationale. Treating every changed checkpoint field as a stale verdict would unnecessarily discard genuine judgments. Separately, unresolved request terms such as test-arm budgets must be processed before lower-risk cases. No-model fallback traces also cannot contain model tool-call results by design.
- **Decision:** Compare allocation and rationale against the archived judged plan when determining whether a verdict is stale. If both match, restore only the genuine copied verdict with an explicit trace event; never synthesize a verdict. Rank unfinished cases with unresolved question-specific terms first using request text and validated trace terms. For no-model deterministic rows, validate cited local evidence without requiring a model retrieval event; keep missing model-extracted terms visible in deterministic findings and report the run as no-model.
- **Alternatives rejected and why:** Marking any metadata or evidence-reference change stale is overbroad. Keeping an interim stale marker after a subsequent general fix makes accurate saved-verdict reuse impossible. Hardcoded case ordering would not generalize. Treating fallback output as model evidence would misstate how it was produced.
- **Consequences:** Five previously judged cases were restored from archived genuine verdicts because their allocation and rationale match the original plans; only case_296 and case_52 remain stale and need fresh judgments. All 14 fallback test-budget omissions overlap completed model outputs, and each has the validated term in its model trace. The resume sorter still discovers equivalent unfinished cases from the request text.

## 2026-12-13T11:29:15+05:30 — Assemble complete output from valid model rows and fallback rows

- **Status:** Accepted
- **Context:** The deadline may arrive before every request can receive model output and an LLM verdict. The existing package gate now allows clearly labeled deterministic verdicts, but a reproducible, provenance-aware assembler is needed to produce all 500 rows without hand-editing the submission CSV or mislabeling fallback cases.
- **Decision:** Add a CLI that selects rows with a valid latest model final from the model output, fills all remaining request IDs from a separately generated deterministic fallback, copies the real no-model fallback trace events for those cases, and writes `output.csv` through the existing schema/atomic writer. Emit per-case provenance that separates model output, deterministic fallback, genuine LLM verdict, and unjudged state. Never invent or copy an LLM verdict onto a fallback row.
- **Alternatives rejected and why:** Manual CSV edits are unauditable. Treating a fallback plan as model-run or judged would fabricate provenance. Rejecting partial model runs at packaging would discard useful model results and prevent an honest full-coverage submission.
- **Consequences:** The final output may contain unjudged code-only deterministic rows; the evaluation report must disclose these counts and IDs. A full 500-row trial can be assembled offline before the deadline, with successful model rows taking precedence.

## 2026-12-13T11:43:48+05:30 — Ship the quota-aware full-run controller

- **Status:** Accepted
- **Context:** The prior quota-aware batch controller lived under ignored runtime state and would not be included in the code archive. The submission needs a repeatable, import-safe command for checkpoint resume, grouped independent judgments, first-25 reporting, dynamic term priority, and configured stop rules.
- **Decision:** Promote the tested controller to `code/resume_full_run.py`, resolve the repository path from the script location, and run it only from its main entry point. Keep its frozen manifest check, no-duplicate checkpoint resume, up-to-five judge batches, term-first ordering, 25-new-case progress event, and existing quota/retry/failure boundaries.
- **Alternatives rejected and why:** Keeping the execution controller only in `.cache` makes the submitted package incomplete. Import-time execution can start provider calls unexpectedly. A separate one-off command sequence does not preserve batch recovery or stop checks.
- **Consequences:** `python3 code/resume_full_run.py` is the documented command after quota reset. The first-25 progress event is emitted after its batch judge completes; the loop then continues automatically unless a stop rule fires.

## 2026-12-13T11:58:52+05:30 — Label sample-score provenance

- **Status:** Accepted
- **Context:** A 37/37 sample comparison can be produced from either an actual model run or a deterministic no-model baseline. The score alone must not imply that the model ran or was judged.
- **Decision:** Add an explicit `--sample-source` choice to the sample scorer and write that label in the mismatch report. Use `no-model-baseline` for the checked baseline and `model-run` only when the scored sample CSV actually came from model execution.
- **Alternatives rejected and why:** Leaving provenance out makes a deterministic baseline look like a model-quality result. Inferring it from the output CSV alone is unreliable because the schema does not encode execution mode.
- **Consequences:** The current 37/37 report explicitly identifies the deterministic no-model baseline; full scored-run provenance remains in per-case traces and usage/evaluation reports.

## 2026-12-13T14:19:09+05:30 — Catch efficiency claims that contradict secondary eligibility

- **Status:** Accepted
- **Context:** The full-run LLM judge flagged case_209: the rationale said ad_54 was more efficient and satisfied the campaign criteria, although its 77.5% audited share failed the 80% floor and the allocator funded ad_55. The existing rationale checker recognized explicit cost terms but not efficiency wording, so it missed this contradiction.
- **Decision:** Treat efficiency and efficiently as cost-per-outcome comparison language in the general rationale consistency check. Add a unit regression for the comparative wording and an integration regression using the real case evidence; replay all completed checkpoints and rejudge any changed plan from saved evidence.
- **Alternatives rejected and why:** Leave the single judge finding as advisory despite customer-facing contradictory copy; or add a case_209-specific phrase/case rule, which would not address the general language gap.
- **Consequences:** If an efficiency claim endorses an unfunded placement over the eligible funded option, the final rationale is rebuilt from the computed plan. Other allocation behavior and prompts remain unchanged.

## 2026-12-13T15:06:00+05:30 — Preserve explicitly cleared creative renders

- **Status:** Accepted
- **Context:** A saved case trace contained both a validated current ad-limit note for the only permitted image render and a separate explicit exclusion for artwork displaying another store address. The allocator applied the exclusion to the whole ad/scope and ignored the same-record render clearance, eliminating all candidates. The trace's model rationale also misstated one candidate's invalid-code rate and did not explain that the experiment audit could not isolate the new caption line.
- **Decision:** When a current ad-limit record supplies a specific cleared render and the same linked record contains a creative exclusion, treat the exclusion as narrowed by that render clearance rather than excluding the placement. Preserve the render, caption, and CTA constraints as a source-linked creative condition in the plan. Keep unrelated exclusions without a matching allowed-render condition in force.
- **Alternatives rejected and why:** Applying every exclusion to the entire ad ignores the explicitly cleared render. Ignoring all exclusions whenever any creative note exists is too broad and can weaken unrelated restrictions. Adding an ad/case ID exception is not general.
- **Consequences:** A placement with a valid permitted-render condition remains eligible subject to its other metric, ad, scope, and budget checks; its condition is visible in the output comparison record and evidence references. Add synthetic unit tests and a case_52 integration regression, then replay all checkpoints and judge only changed cases.

## 2026-12-13T15:12:00+05:30 — Surface unverified cross-list experiment attribution

- **Status:** Accepted
- **Context:** The saved case_52 rationale did not address the assignment audit. Offline replay and one frozen-prompt agent call both failed to explain that repeat shoppers appeared across supplemental and assigned lists without a signed cross-list receipt/shopper key; the fresh model also did not rank the selected ad by the requested primary objective.
- **Decision:** Add a general guard over A/B assignment audit records: when the audit documents repeat participants and an unverified/unapproved cross-list identity key, label the observed comparison as non-isolating, cite the audit, and generate a computed-allocation rationale that proposes randomized mutually exclusive arms with a verified join key and fixed covariates. Include any active cleared-render condition in the same explanation.
- **Alternatives rejected and why:** Reusing model prose can misstate secondary metrics and omit audit weaknesses. Treating every A/B comparison as causal ignores its recorded assignment limitations. A case-specific rationale override would not generalize.
- **Consequences:** Any matching audit condition is visible in comparisons and rationale; allocation remains computed from supported primary metrics, eligible placements, and caps. Add synthetic unit and case_52 integration checks, then replay all completed cases and rejudge only actual output changes.
