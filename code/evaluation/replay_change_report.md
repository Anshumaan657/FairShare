# Checkpoint replay changes

All completed checkpoints were replayed offline from genuine saved model responses. Replay made no provider calls.

## Allocation or rationale changes

| Case | Allocation change | Rationale change | Final status |
| --- | --- | --- | --- |
| `case_296` | No change from the corrected plan: ad_124 / scope_1402 receives $155.00. | Yes; now states estimated net contribution of $520.00 and 4.17% returns against the 8% limit. | Prior verdict marked stale and freshly judged; pass. |
| `case_52` | No allocation; $150.00 stays unallocated. | Yes; rationale now explains that the evidence does not support funding. | Prior verdict marked stale and freshly judged; pass. |
| `case_209` | No change: ad_55 / scope_425 receives $130.00. | Yes; after the general efficiency-language fix, rationale reflects $3.73 cost per outcome and the passing 82.5% booked-demo share. | Prior verdict marked stale and freshly judged from saved agent evidence; pass. |

The first complete replay also changed evidence-reference metadata only for `case_222`, `case_458`, `case_472`, `case_54`, and `case_59`; their allocations and rationales did not change. Their genuine verdicts remain valid. Earlier verdicts remain in the traces, and each stale event was followed by a fresh genuine judgment.

Final replay after the efficiency-language fix found only `case_209` changed. The final evaluator reports 500 current judgments, no stale verdicts, and no deterministic issue cases.

## Replay after the allowed-render clearance fix

All 500 saved model outputs were replayed offline; both replays used zero provider calls and skipped no cases. Relative to the original pre-fix plans, the only allocation change was `case_52`: no spend / $150 unallocated became ad_71 in scope_191 for $150 / $0 unallocated. The active ad and scope limits are both $150; the settled cost is $7.34 per verified receipt and the 9.17% invalid-code rate is within the 10% limit. The required top-76% image render and unchanged caption/CTA are recorded as a source-linked creative condition. `case_457` only gained an equivalent source-linked render condition; its $150 ad_167 allocation and rationale did not change. No other allocations changed.

The original saved case_52 rationale misstated ad_167's invalid-code rate as 12.5% (the current report is 8.33%) and omitted the assignment-audit limitation. One new frozen-prompt agent call also failed to explain that limitation and did not use the primary cost ranking. The general audit guard therefore generated the final rationale from computed metrics and source audit evidence: the new caption line's effect cannot be isolated, a clean randomized comparison with a verified shared receipt/shopper key is proposed, and the required render/caption/CTA condition is stated. No further agent call was made.

Only changed cases were rejudged: `case_52` and `case_457`. Both latest genuine LLM verdicts pass evidence, reasoning, and decision checks. The complete saved-judge evaluation has 500 judged cases, zero failed cases, zero stale verdicts, and zero unjudged cases.
