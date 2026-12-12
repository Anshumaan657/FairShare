from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from fairshare.allocator import Candidate, allocate
from fairshare.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[3]


def test_case_26_fills_ad_and_scope_caps_then_spills_to_next_passing_option():
    store = EvidenceStore(ROOT)
    evidence = store.get_case_evidence("case_26", samples=True)
    request = evidence["request"]
    scopes = {scope["scope_id"]: scope for scope in evidence["scopes"]}
    deliveries_by_pair = defaultdict(list)
    for delivery in evidence["deliveries"]:
        if scopes[delivery["scope_id"]]["eligible"] == 1:
            deliveries_by_pair[(delivery["ad_id"], delivery["scope_id"])].append(delivery)

    candidates = []
    for (ad_id, scope_id), deliveries in deliveries_by_pair.items():
        outcome_count = sum(
            report["count"] or 0
            for report in evidence["outcome_reports"]
            if report["delivery_id"] in {delivery["delivery_id"] for delivery in deliveries}
            and report["event"] == request["success_event"]
            and report["stage"] == "outcome"
            and report["count"] is not None
        )
        delivery_ids = {delivery["delivery_id"] for delivery in deliveries}
        secondary = [
            report for report in evidence["secondary_reports"]
            if report["delivery_id"] in delivery_ids and report["metric"] == request["secondary_metric"]
        ]
        if not secondary or any(report["numerator"] is None for report in secondary):
            sec_value, sec_status = None, "pending"
        else:
            denominator = sum(report["denominator"] for report in secondary)
            numerator = sum(report["numerator"] for report in secondary)
            sec_value = 100 * numerator / denominator if denominator else None
            sec_status = "confirmed" if denominator else "unavailable"
        history_spend = sum(delivery["spend_usd"] for delivery in deliveries)
        limits = [
            row for row in evidence["ad_limits"]
            if row["ad_id"] == ad_id and row["scope_id"] == scope_id and row["available_as_of"]
        ]
        selected = max(limits, key=lambda row: (row["effective_on"], row["reported_on"], row["limit_id"])) if limits else None
        candidates.append(Candidate(
            ad_id=ad_id,
            scope_id=scope_id,
            spend_usd=history_spend,
            qualifying_outcomes=outcome_count,
            secondary_value=sec_value,
            secondary_operator=request["secondary_operator"],
            secondary_limit=request["secondary_limit_pct"],
            secondary_status=sec_status,
            ad_limit_id=selected["limit_id"] if selected else None,
            ad_cap_usd=selected["max_spend_usd"] if selected else None,
            capacity_units=selected["remaining_capacity"] if selected else None,
        ))

    result = allocate(
        objective=request["objective"],
        budget_usd=request["budget_usd"],
        candidates=candidates,
        scope_caps_usd={scope_id: scope["max_spend_usd"] for scope_id, scope in scopes.items() if scope["eligible"] == 1},
    )
    actual = {(item.ad_id, item.scope_id): item.allocation_usd for item in result.allocations}
    assert actual == {
        ("ad_120", "scope_70"): Decimal("25.00"),
        ("ad_120", "scope_113"): Decimal("87.00"),
        ("ad_117", "scope_70"): Decimal("50.00"),
    }
    assert result.unallocated_budget_usd == Decimal("0.00")
