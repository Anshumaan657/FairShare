from fairshare.allocator import Candidate
from fairshare.planning import _primary_metric_claim_conflicts


def _candidate(ad_id, *, scope_id="scope_1", spend="100", outcomes=20, unit_value=None):
    return Candidate(
        ad_id=ad_id,
        scope_id=scope_id,
        spend_usd=spend,
        qualifying_outcomes=outcomes,
        secondary_value="5",
        secondary_operator="<=",
        secondary_limit="10",
        unit_value_usd=unit_value,
    )


def test_detects_named_winner_and_loser_claims_that_disagree_with_net_ranking():
    candidates = [_candidate("ad_33", unit_value="6"), _candidate("ad_34", unit_value="9.4")]
    assert _primary_metric_claim_conflicts("Ad 33 supports the stronger net contribution.", candidates, "net_value")
    assert _primary_metric_claim_conflicts("Ad 34 has lower contribution.", candidates, "net_value")
    assert _primary_metric_claim_conflicts("Ad 34 has negative net contribution.", candidates, "net_value")
    assert _primary_metric_claim_conflicts("Ad_33 is selected.", candidates, "net_value",
                                           [{"ad_variant_id": "ad_34"}])


def test_keeps_consistent_primary_claim_and_ignores_secondary_metric_claim():
    candidates = [_candidate("ad_33", unit_value="6"), _candidate("ad_34", unit_value="9.4")]
    assert not _primary_metric_claim_conflicts("Ad 34 has the stronger net contribution.", candidates, "net_value")
    assert not _primary_metric_claim_conflicts("Ad 34 has a lower return rate.", candidates, "net_value")


def test_respects_lower_is_better_for_cost_objective():
    candidates = [_candidate("ad_1", outcomes=10), _candidate("ad_2", outcomes=20)]
    assert not _primary_metric_claim_conflicts("Ad_2 has lower cost per outcome.", candidates, "cost_per_outcome")
    assert _primary_metric_claim_conflicts("Ad_1 has lower cost per outcome.", candidates, "cost_per_outcome")
