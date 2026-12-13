from fairshare.allocator import Candidate
from fairshare.planning import (_assignment_audit_limitations, _explicit_allocation_claim_conflicts,
                               _is_explicit_render_clearance, _primary_metric_claim_conflicts,
                               create_plan, select_applicable_limit)


def _rationale_candidate(ad_id, scope_id):
    return Candidate(ad_id=ad_id, scope_id=scope_id, spend_usd=100, qualifying_outcomes=10,
                     secondary_value=5, secondary_operator="<=", secondary_limit=10)


def test_rationale_consistency_catches_direct_funding_recommendation():
    candidates = [_rationale_candidate("ad_58", "scope_1240"),
                  _rationale_candidate("ad_61", "scope_1240")]
    allocations = [{"ad_variant_id": "ad_58", "scope": {"scope_id": "scope_1240"}, "allocation_usd": 50}]
    assert _explicit_allocation_claim_conflicts("Fund ad_61 in scope_1240.", candidates, allocations)


def test_rationale_consistency_catches_comparative_endorsement_of_unfunded_option():
    candidates = [_rationale_candidate("ad_67", "scope_1344"),
                  _rationale_candidate("ad_68", "scope_1344")]
    allocations = [{"ad_variant_id": "ad_67", "scope": {"scope_id": "scope_1344"}, "allocation_usd": 50}]
    rationale = "Between ad_67 and ad_68, ad_68 features the required placement and meets its secondary limit."
    assert _explicit_allocation_claim_conflicts(rationale, candidates, allocations)


def test_rationale_consistency_respects_scope_and_rejects_negated_or_test_claims():
    candidates = [_rationale_candidate("ad_17", "scope_1"),
                  _rationale_candidate("ad_17", "scope_2")]
    allocations = [{"ad_variant_id": "ad_17", "scope": {"scope_id": "scope_1"}, "allocation_usd": 50}]
    assert _explicit_allocation_claim_conflicts("Fund ad_17 on scope_2.", candidates, allocations)
    assert not _explicit_allocation_claim_conflicts("Do not fund ad_17 on scope_2.", candidates, allocations)
    assert not _explicit_allocation_claim_conflicts("Recommend a creative test for ad_17 on scope_2.", candidates, allocations)


def test_multi_ad_net_value_claims_use_total_objective_ranking_not_per_unit_value():
    candidates = [
        Candidate(ad_id="ad_09", scope_id="scope_1", spend_usd=100, qualifying_outcomes=28,
                  secondary_value=4, secondary_operator="<=", secondary_limit=8, unit_value_usd=22),
        Candidate(ad_id="ad_11", scope_id="scope_1", spend_usd=100, qualifying_outcomes=22,
                  secondary_value=4, secondary_operator="<=", secondary_limit=8, unit_value_usd=25),
    ]
    allocations = [{"ad_variant_id": "ad_09", "scope": {"scope_id": "scope_1"}, "allocation_usd": 50}]
    rationale = "Ad_11 yields $25 per qualifying unit compared to $22 for ad_09. Both meet the limit."
    assert _primary_metric_claim_conflicts(rationale, candidates, "net_value", allocations)


def test_net_value_per_unit_rationale_must_include_total_contribution_context():
    candidates = [
        Candidate(ad_id="ad_50", scope_id="scope_1", spend_usd=100, qualifying_outcomes=20,
                  secondary_value=4, secondary_operator="<=", secondary_limit=8, unit_value_usd=22),
        Candidate(ad_id="ad_51", scope_id="scope_1", spend_usd=100, qualifying_outcomes=16,
                  secondary_value=5, secondary_operator="<=", secondary_limit=8, unit_value_usd=25),
    ]
    allocations = [{"ad_variant_id": "ad_50", "scope": {"scope_id": "scope_1"}, "allocation_usd": 50}]
    assert _primary_metric_claim_conflicts(
        "Signed contributions are $22 per unit for ad_50 and $25 for ad_51; ad_50 led historically.",
        candidates, "net_value", allocations)
    assert not _primary_metric_claim_conflicts(
        "Fund ad_50: total estimated net contribution is $340.00.", candidates, "net_value", allocations)


def test_multi_ad_objective_comparison_catches_claim_that_opposes_cost_ranking():
    candidates = [
        Candidate(ad_id="ad_204", scope_id="scope_1", spend_usd=362.20, qualifying_outcomes=34,
                  secondary_value=0, secondary_operator="<=", secondary_limit=2),
        Candidate(ad_id="ad_205", scope_id="scope_1", spend_usd=362.20, qualifying_outcomes=46,
                  secondary_value=0, secondary_operator="<=", secondary_limit=2),
    ]
    allocations = [{"ad_variant_id": "ad_205", "scope": {"scope_id": "scope_1"}, "allocation_usd": 140}]
    rationale = "Ad_204 has 34 outcomes, outperforming ad_205 with 46 outcomes."
    assert _primary_metric_claim_conflicts(rationale, candidates, "cost_per_outcome", allocations)


def test_efficiency_comparison_respects_secondary_eligibility():
    candidates = [
        Candidate(ad_id="ad_54", scope_id="scope_425", spend_usd=425.46, qualifying_outcomes=150,
                  secondary_value=77.5, secondary_operator=">=", secondary_limit=80),
        Candidate(ad_id="ad_55", scope_id="scope_425", spend_usd=425.46, qualifying_outcomes=114,
                  secondary_value=82.5, secondary_operator=">=", secondary_limit=80),
    ]
    allocations = [{"ad_variant_id": "ad_55", "scope": {"scope_id": "scope_425"}, "allocation_usd": 130}]
    assert _primary_metric_claim_conflicts(
        "Scope_425 uses ad_54 more efficiently than ad_55, satisfying the campaign criteria.",
        candidates, "cost_per_outcome", allocations)
    assert not _primary_metric_claim_conflicts(
        "Ad_55 is more efficient than ad_54 and passes the campaign criteria.",
        candidates, "cost_per_outcome", allocations)


def test_positive_primary_claim_for_unfunded_option_in_funded_scope_is_inconsistent():
    candidates = [
        Candidate(ad_id="ad_41", scope_id="scope_1", spend_usd=100, qualifying_outcomes=108,
                  secondary_value=7, secondary_operator="<=", secondary_limit=10),
        Candidate(ad_id="ad_42", scope_id="scope_1", spend_usd=71, qualifying_outcomes=156,
                  secondary_value=7, secondary_operator="<=", secondary_limit=10),
    ]
    allocations = [{"ad_variant_id": "ad_41", "scope": {"scope_id": "scope_1"}, "allocation_usd": 150}]
    assert _primary_metric_claim_conflicts(
        "Ad 42 supports more retained orders.", candidates, "max_confirmed_outcomes", allocations)


def test_should_lead_recommendation_for_unfunded_ad_conflicts_with_allocation():
    candidates = [_rationale_candidate("ad_123", "scope_1"), _rationale_candidate("ad_124", "scope_1")]
    allocations = [{"ad_variant_id": "ad_123", "scope": {"scope_id": "scope_1"}, "allocation_usd": 50}]
    assert _explicit_allocation_claim_conflicts("Therefore, ad_124 should lead.", candidates, allocations)


def test_selection_claim_conflicts_when_every_candidate_is_excluded_and_budget_is_unallocated():
    rationale = "The secondary rate passes; Ad 71 is selected."
    assert _explicit_allocation_claim_conflicts(rationale, [], [])
    assert _primary_metric_claim_conflicts(rationale, [], "cost_per_outcome", [])
    assert not _explicit_allocation_claim_conflicts("Ad 71 is not selected.", [], [])


def test_explicit_allowed_render_is_a_clearance_condition():
    term = {"kind": "creative_restriction", "effect": "note", "source_id": "limit_a",
            "ad_id": "ad_a", "scope_id": "scope_a",
            "source_text": "The only cleared render of this image is the upper 76% with caption unchanged."}
    assert _is_explicit_render_clearance(term)
    assert not _is_explicit_render_clearance({**term, "source_text": "Artwork showing another address is excluded."})
    assert not _is_explicit_render_clearance({**term, "scope_id": None})


def test_assignment_audit_with_repeat_participants_and_unsigned_key_blocks_lift_claim():
    evidence = {"ab_tests": [{
        "comparison_id": "experiment_x", "delivery_id": "delivery_x",
        "assignment_method": "Repeat shoppers appear in the supplemental list. No cross-list receipt or shopper key has been signed off.",
        "changed_element": "The caption adds a new opening line.",
    }]}
    findings = _assignment_audit_limitations(evidence)
    assert len(findings) == 1
    assert findings[0]["comparison_id"] == "experiment_x"
    assert findings[0]["changed_element"] == "caption line"
    assert "mutually exclusive" in findings[0]["clean_test"]
    assert _assignment_audit_limitations({"ab_tests": [{
        "comparison_id": "clean_experiment", "assignment_method": "Participants were randomized to exclusive arms with a verified join key.",
        "changed_element": "The caption adds a new opening line.",
    }]}) == []


def test_limit_selector_applies_cutoff_and_reason_status_not_minimum():
    rows = [
        {"limit_id": "old", "effective_on": "2026-06-01", "reported_on": "2026-06-01",
         "max_spend_usd": 20, "remaining_capacity": None, "reason": "Superseded by updated limit."},
        {"limit_id": "current", "effective_on": "2026-06-03", "reported_on": "2026-06-03",
         "max_spend_usd": 80, "remaining_capacity": None, "reason": "Current signed cap."},
        {"limit_id": "future", "effective_on": "2026-06-07", "reported_on": "2026-06-04",
         "max_spend_usd": 0, "remaining_capacity": 0, "reason": "Next window cap."},
    ]
    for row in rows:
        row["reported_by_cutoff"] = row["reported_on"] <= "2026-06-05"
        row["effective_by_cutoff"] = row["effective_on"] <= "2026-06-05"
    selected, warnings = select_applicable_limit(rows, as_of="2026-06-05")
    assert selected["limit_id"] == "current"
    assert selected["max_spend_usd"] == 80
    assert warnings == []


def test_conflicting_latest_limit_revisions_are_flagged_and_not_applied():
    rows = [
        {"limit_id": "a", "effective_on": "2026-06-01", "reported_on": "2026-06-01", "max_spend_usd": 20, "remaining_capacity": None, "reason": "Signed cap."},
        {"limit_id": "b", "effective_on": "2026-06-01", "reported_on": "2026-06-01", "max_spend_usd": 80, "remaining_capacity": None, "reason": "Revised signed cap."},
    ]
    selected, warnings = select_applicable_limit(rows, as_of="2026-06-05")
    assert selected is None
    assert warnings and "Conflicting" in warnings[0]


def test_unpriced_remaining_capacity_is_flagged_without_zeroing_placement():
    evidence = {
        "request": {"case_id": "case_x", "campaign_id": "campaign_x", "question": "Fund if evidence passes.",
                    "as_of": "2026-06-05", "decision_deadline": "2026-06-10", "budget_usd": "50",
                    "objective": "cost_per_outcome", "success_event": "purchase", "outcome_value_usd": "",
                    "incentive_cost_usd": "", "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8"},
        "brief": None,
        "scopes": [{"scope_id": "scope_x", "eligible": 1, "max_spend_usd": 100}],
        "deliveries": [{"delivery_id": "delivery_x", "scope_id": "scope_x", "ad_id": "ad_x", "delivery_date": "2026-06-01", "spend_usd": 10}],
        "outcome_reports": [{"report_id": "out_x", "delivery_id": "delivery_x", "event": "purchase", "stage": "outcome", "count": 2, "reported_on": "2026-06-03", "settles_on": None, "measurement_definition": "one purchase"}],
        "secondary_reports": [{"report_id": "secondary_x", "delivery_id": "delivery_x", "metric": "return_rate", "numerator": 1, "denominator": 50, "window_days": 1, "reported_on": "2026-06-03", "settles_on": None}],
        "ad_limits": [{"limit_id": "limit_x", "ad_id": "ad_x", "scope_id": "scope_x", "max_spend_usd": None, "remaining_capacity": 2, "effective_on": "2026-06-01", "reported_on": "2026-06-01", "available_as_of": True, "reported_by_cutoff": True, "effective_by_cutoff": True, "reason": "Two units remain; no price is supplied."}],
        "ads": [{"ad_id": "ad_x"}], "ab_tests": [], "video_segments": [],
    }
    result = create_plan(evidence, [], None)
    assert result["allocations_json"] == [{"ad_variant_id": "ad_x", "scope": {"scope_id": "scope_x"}, "allocation_usd": 50.0}]
    assert any("no validated price conversion" in warning for warning in result["_warnings"])
    assert any("no validated price conversion" in ref["detail"] for ref in result["evidence_refs_json"])


def test_create_plan_replaces_selection_claim_when_exclusions_leave_no_funded_candidates():
    from types import SimpleNamespace

    evidence = {
        "request": {"case_id": "case_x", "campaign_id": "campaign_x", "question": "Fund if evidence passes.",
                    "as_of": "2026-06-05", "decision_deadline": "2026-06-10", "budget_usd": "50",
                    "objective": "cost_per_outcome", "success_event": "purchase", "outcome_value_usd": "",
                    "incentive_cost_usd": "", "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8"},
        "brief": None, "scopes": [{"scope_id": "scope_x", "eligible": 1, "max_spend_usd": 100}],
        "deliveries": [{"delivery_id": "delivery_x", "scope_id": "scope_x", "ad_id": "ad_1", "delivery_date": "2026-06-01", "spend_usd": 10}],
        "outcome_reports": [{"report_id": "out_x", "delivery_id": "delivery_x", "event": "purchase", "stage": "outcome", "count": 2, "reported_on": "2026-06-03", "settles_on": None, "measurement_definition": "one purchase"}],
        "secondary_reports": [{"report_id": "secondary_x", "delivery_id": "delivery_x", "metric": "return_rate", "numerator": 1, "denominator": 50, "window_days": 1, "reported_on": "2026-06-03", "settles_on": None}],
        "ad_limits": [], "ads": [{"ad_id": "ad_1"}], "ab_tests": [], "video_segments": [],
    }
    term = {"kind": "eligibility_restriction", "value": "excluded", "effect": "exclude",
            "source_id": "case_x", "source_text": "Do not fund ad_1 in scope_x.",
            "ad_id": "ad_1", "scope_id": "scope_x"}
    agent = SimpleNamespace(rationale="Ad_1 is selected.", rejected_terms=(), rejected_creative=(),
                             rejected_comparisons=(), evidence_source_ids=(), creative_recommendations=(), comparisons=())
    result = create_plan(evidence, [term], agent)
    assert result["allocations_json"] == []
    assert result["unallocated_budget_usd"] == "50.00"
    assert "selected" not in result["rationale"].lower()
    assert "$50.00 unallocated" in result["rationale"]
    assert any(item.get("kind") == "rationale_consistency" for item in result["comparisons_json"])


def test_explicit_reason_unit_price_converts_remaining_capacity_to_a_dollar_ceiling():
    from copy import deepcopy

    evidence = {
        "request": {"case_id": "case_x", "campaign_id": "campaign_x", "question": "Fund if evidence passes.",
                    "as_of": "2026-06-05", "decision_deadline": "2026-06-10", "budget_usd": "50",
                    "objective": "cost_per_outcome", "success_event": "purchase", "outcome_value_usd": "",
                    "incentive_cost_usd": "", "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8"},
        "brief": None,
        "scopes": [{"scope_id": "scope_x", "eligible": 1, "max_spend_usd": 100}],
        "deliveries": [{"delivery_id": "delivery_x", "scope_id": "scope_x", "ad_id": "ad_x", "delivery_date": "2026-06-01", "spend_usd": 10}],
        "outcome_reports": [{"report_id": "out_x", "delivery_id": "delivery_x", "event": "purchase", "stage": "outcome", "count": 2, "reported_on": "2026-06-03", "settles_on": None, "measurement_definition": "one purchase"}],
        "secondary_reports": [{"report_id": "secondary_x", "delivery_id": "delivery_x", "metric": "return_rate", "numerator": 1, "denominator": 50, "window_days": 1, "reported_on": "2026-06-03", "settles_on": None}],
        "ad_limits": [{"limit_id": "limit_x", "ad_id": "ad_x", "scope_id": "scope_x", "max_spend_usd": None, "remaining_capacity": 2, "effective_on": "2026-06-01", "reported_on": "2026-06-01", "available_as_of": True, "reported_by_cutoff": True, "effective_by_cutoff": True, "reason": "Two units remain at $5 per unit."}],
        "ads": [{"ad_id": "ad_x"}], "ab_tests": [], "video_segments": [],
    }
    term = {"kind": "price_usd", "value": "5", "unit": "USD", "source_id": "limit_x",
            "source_text": "$5 per unit", "ad_id": "ad_x", "scope_id": "scope_x"}
    result = create_plan(deepcopy(evidence), [term], None)
    assert result["allocations_json"][0]["allocation_usd"] == 10.0
    assert result["unallocated_budget_usd"] == "40.00"
    assert not any("remaining_capacity" in warning for warning in result["_warnings"])


def test_zero_remaining_units_bind_spend_at_zero_without_inventing_a_price():
    from copy import deepcopy

    evidence = {
        "request": {"case_id": "case_x", "campaign_id": "campaign_x", "question": "Fund if evidence passes.",
                    "as_of": "2026-06-05", "decision_deadline": "2026-06-10", "budget_usd": "50",
                    "objective": "cost_per_outcome", "success_event": "purchase", "outcome_value_usd": "",
                    "incentive_cost_usd": "", "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8"},
        "brief": None,
        "scopes": [{"scope_id": "scope_x", "eligible": 1, "max_spend_usd": 100}],
        "deliveries": [{"delivery_id": "delivery_x", "scope_id": "scope_x", "ad_id": "ad_x", "delivery_date": "2026-06-01", "spend_usd": 10}],
        "outcome_reports": [{"report_id": "out_x", "delivery_id": "delivery_x", "event": "purchase", "stage": "outcome", "count": 2, "reported_on": "2026-06-03", "settles_on": None, "measurement_definition": "one purchase"}],
        "secondary_reports": [{"report_id": "secondary_x", "delivery_id": "delivery_x", "metric": "return_rate", "numerator": 1, "denominator": 50, "window_days": 1, "reported_on": "2026-06-03", "settles_on": None}],
        "ad_limits": [{"limit_id": "limit_x", "ad_id": "ad_x", "scope_id": "scope_x", "max_spend_usd": None, "remaining_capacity": 0, "effective_on": "2026-06-01", "reported_on": "2026-06-01", "available_as_of": True, "reported_by_cutoff": True, "effective_by_cutoff": True, "reason": "Inventory exhausted."}],
        "ads": [{"ad_id": "ad_x"}], "ab_tests": [], "video_segments": [],
    }
    result = create_plan(deepcopy(evidence), [], None)
    assert result["allocations_json"] == []
    assert result["unallocated_budget_usd"] == "50.00"
    assert any("zero units" in warning and "$0" in warning for warning in result["_warnings"])


def test_linked_exclusion_term_removes_only_its_placement_and_cites_the_source():
    evidence = {
        "request": {"case_id": "case_x", "campaign_id": "campaign_x", "question": "Do not fund ad_x in scope_x.",
                    "as_of": "2026-06-05", "decision_deadline": "2026-06-10", "budget_usd": "50",
                    "objective": "cost_per_outcome", "success_event": "purchase", "outcome_value_usd": "",
                    "incentive_cost_usd": "", "secondary_metric": "return_rate", "secondary_operator": "<=", "secondary_limit_pct": "8"},
        "brief": None,
        "scopes": [{"scope_id": "scope_x", "eligible": 1, "max_spend_usd": 100}],
        "deliveries": [{"delivery_id": "delivery_x", "scope_id": "scope_x", "ad_id": "ad_x", "delivery_date": "2026-06-01", "spend_usd": 10}],
        "outcome_reports": [{"report_id": "out_x", "delivery_id": "delivery_x", "event": "purchase", "stage": "outcome", "count": 2, "reported_on": "2026-06-03", "settles_on": None, "measurement_definition": "one purchase"}],
        "secondary_reports": [{"report_id": "secondary_x", "delivery_id": "delivery_x", "metric": "return_rate", "numerator": 1, "denominator": 50, "window_days": 1, "reported_on": "2026-06-03", "settles_on": None}],
        "ad_limits": [], "ads": [{"ad_id": "ad_x"}], "ab_tests": [], "video_segments": [],
    }
    term = {"kind": "eligibility_restriction", "value": "exclude", "effect": "exclude",
            "source_id": "case_x", "source_text": "Do not fund ad_x in scope_x.",
            "ad_id": "ad_x", "scope_id": "scope_x"}
    result = create_plan(evidence, [term], None)
    assert result["allocations_json"] == []
    assert result["unallocated_budget_usd"] == "50.00"
    assert any("Excluded ad_x@scope_x" in warning for warning in result["_warnings"])
