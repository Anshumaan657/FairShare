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
