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
