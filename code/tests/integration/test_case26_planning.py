from pathlib import Path

from fairshare.planning import create_plan
from fairshare.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[3]


def test_case26_full_plan_preserves_separate_ad_and_scope_caps():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_26", samples=True)
    result = create_plan(evidence, [], None)
    allocated = {(row["ad_variant_id"], row["scope"]["scope_id"]): row["allocation_usd"] for row in result["allocations_json"]}
    assert allocated == {
        ("ad_120", "scope_70"): 25.0,
        ("ad_120", "scope_113"): 87.0,
        ("ad_117", "scope_70"): 50.0,
    }
    assert result["unallocated_budget_usd"] == "0.00"
    assert result["_warnings"] == []
