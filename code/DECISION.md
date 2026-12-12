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
