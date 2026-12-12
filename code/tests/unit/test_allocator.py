from decimal import Decimal

import pytest

from fairshare.allocator import Candidate, allocate, meets_limit


def candidate(ad, scope, spend, outcomes, secondary=5, **kwargs):
    return Candidate(
        ad_id=ad,
        scope_id=scope,
        spend_usd=spend,
        qualifying_outcomes=outcomes,
        secondary_value=secondary,
        secondary_operator="<=",
        secondary_limit=10,
        **kwargs,
    )


@pytest.mark.parametrize(
    ("value", "operator", "limit", "expected"),
    [(10, "<=", 10, True), (10, "<", 10, False), (11, ">", 10, True), (9, ">=", 10, False), (None, "<=", 10, None)],
)
def test_secondary_operator_boundary(value, operator, limit, expected):
    assert meets_limit(value, operator, limit) is expected


def test_cost_efficiency_fills_caps_then_spills_across_ads_and_scopes():
    candidates = [
        candidate("ad_120", "scope_70", 72, 16, ad_cap_usd=25),
        candidate("ad_120", "scope_113", 82, 17),
        candidate("ad_117", "scope_70", 64, 9),
        candidate("ad_118", "scope_113", 56, 11),
        candidate("ad_121", "scope_113", 57, 18, secondary=18.18),
        candidate("ad_117", "scope_113", 82, 14, secondary=None, secondary_status="pending"),
    ]
    result = allocate(
        objective="cost_per_outcome",
        budget_usd=162,
        candidates=candidates,
        scope_caps_usd={"scope_70": 105, "scope_113": 87},
    )
    actual = {(item.ad_id, item.scope_id): item.allocation_usd for item in result.allocations}
    assert actual == {
        ("ad_117", "scope_70"): Decimal("50.00"),
        ("ad_120", "scope_70"): Decimal("25.00"),
        ("ad_120", "scope_113"): Decimal("87.00"),
    }
    assert result.unallocated_budget_usd == Decimal("0.00")


def test_current_zero_ad_cap_skips_that_option_but_spills_to_next():
    result = allocate(
        objective="cost_per_outcome",
        budget_usd=70,
        candidates=[
            candidate("ad_1", "scope_1", 10, 5, ad_cap_usd=0),
            candidate("ad_2", "scope_1", 20, 4),
        ],
        scope_caps_usd={"scope_1": 100},
    )
    assert [(item.ad_id, item.allocation_usd) for item in result.allocations] == [
        ("ad_2", Decimal("70.00"))
    ]


def test_unknown_unit_conversion_does_not_create_a_zero_dollar_cap():
    result = allocate(
        objective="cost_per_outcome",
        budget_usd=30,
        candidates=[candidate("ad_1", "scope_1", 20, 5, capacity_units=1)],
        scope_caps_usd={"scope_1": 30},
    )
    assert result.allocations[0].allocation_usd == Decimal("30.00")
    assert result.warnings[0]["type"] == "unconverted_remaining_capacity"
    assert result.warnings[0]["remaining_capacity_units"] == 1


def test_known_capacity_conversion_limits_spend():
    result = allocate(
        objective="cost_per_outcome",
        budget_usd=30,
        candidates=[candidate("ad_1", "scope_1", 20, 5, capacity_units=1, capacity_spend_usd=4)],
        scope_caps_usd={"scope_1": 30},
    )
    assert result.allocations[0].allocation_usd == Decimal("4.00")
    assert result.unallocated_budget_usd == Decimal("26.00")


def test_net_value_ranks_by_contribution_per_dollar():
    result = allocate(
        objective="net_value",
        budget_usd=100,
        candidates=[
            candidate("ad_lower", "scope_1", 100, 5, unit_value_usd=30, incentive_cost_usd=2),
            candidate("ad_higher", "scope_1", 100, 4, ad_cap_usd=50, unit_value_usd=40, incentive_cost_usd=0),
        ],
        scope_caps_usd={"scope_1": 100},
    )
    assert [(item.ad_id, item.allocation_usd) for item in result.allocations] == [
        ("ad_higher", Decimal("50.00")),
        ("ad_lower", Decimal("50.00")),
    ]


def test_complete_blocks_honor_max_blocks_and_leave_remainder():
    result = allocate(
        objective="max_confirmed_outcomes",
        budget_usd=50,
        candidates=[candidate("ad_1", "scope_1", 22, 10, block_usd=22, max_blocks=1)],
        scope_caps_usd={"scope_1": 80},
    )
    assert result.allocations[0].allocation_usd == Decimal("22.00")
    assert result.unallocated_budget_usd == Decimal("28.00")


def test_invalid_secondary_operator_fails_closed():
    with pytest.raises(ValueError):
        meets_limit(5, "=", 5)


def test_projected_primary_metric_requires_request_authorization():
    pending_projection = candidate("ad_1", "scope_1", 20, 5, primary_status="projected")
    allowed_projection = candidate("ad_2", "scope_1", 20, 5, primary_status="projected", projection_authorized=True)
    result = allocate(
        objective="cost_per_outcome",
        budget_usd=30,
        candidates=[pending_projection, allowed_projection],
        scope_caps_usd={"scope_1": 100},
    )
    assert [item.ad_id for item in result.allocations] == ["ad_2"]
