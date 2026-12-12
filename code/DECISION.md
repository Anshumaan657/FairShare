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
