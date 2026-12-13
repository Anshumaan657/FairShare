from collections import defaultdict
from pathlib import Path

from fairshare.planning import create_plan, select_applicable_limit
from fairshare.store import EvidenceStore
from fairshare.terms import validate_question_terms
from fairshare.planning import _evaluate_test_slots
from decimal import Decimal
from types import SimpleNamespace
import re
import pytest


ROOT = Path(__file__).resolve().parents[3]


def _validated_terms(evidence, raw_terms):
    request = evidence["request"]
    grouped = defaultdict(list)
    for row in evidence.get("ad_limits", []):
        grouped[(row["ad_id"], row["scope_id"])].append(row)
    selected = {row["limit_id"]: row for rows in grouped.values()
                if (row := select_applicable_limit(rows, as_of=request["as_of"])[0]) is not None}
    sources = {request["case_id"]: request["question"]}
    sources.update({key: row["reason"] for key, row in selected.items()})
    result = validate_question_terms(
        raw_terms, sources=sources,
        known_ad_ids={row["ad_id"] for row in evidence.get("ads", [])} | {row["ad_id"] for row in evidence.get("deliveries", [])},
        known_scope_ids={row["scope_id"] for row in evidence.get("scopes", [])},
        as_of=request["as_of"], decision_deadline=request["decision_deadline"],
        known_scope_markets={row["scope_id"]: "|".join(str(row.get(key)) for key in ("region", "city", "country") if row.get(key)) for row in evidence.get("scopes", [])},
        request_source_id=request["case_id"], applicable_limit_ids=set(selected),
        applicable_limit_links={key: (row["ad_id"], row["scope_id"]) for key, row in selected.items()},
    )
    assert result["rejected"] == []
    return result["valid"]


def test_case_52_permitted_render_narrows_linked_artwork_exclusion():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_52")
    grouped = defaultdict(list)
    for row in evidence["ad_limits"]:
        grouped[(row["ad_id"], row["scope_id"])].append(row)
    raw_terms = []
    for rows in grouped.values():
        limit, _ = select_applicable_limit(rows, as_of=evidence["request"]["as_of"])
        if not limit:
            continue
        sentences = re.split(r"(?<=[.!?])\s+", limit["reason"])
        clearance = next((text for text in sentences if re.search(r"\bonly\b.{0,80}\bcleared\s+render\b", text, re.I)), None)
        exclusion = next((text for text in sentences if re.search(r"\bexcluded\b", text, re.I)), None)
        if clearance and exclusion:
            raw_terms.extend([
                {"kind": "creative_restriction", "value": "top 76% height only", "source_id": limit["limit_id"],
                 "source_text": clearance, "ad_id": limit["ad_id"], "scope_id": limit["scope_id"], "effect": "note"},
                {"kind": "eligibility_restriction", "value": "exclude other-address artwork", "source_id": limit["limit_id"],
                 "source_text": exclusion, "ad_id": limit["ad_id"], "scope_id": limit["scope_id"], "effect": "exclude"},
            ])

    plan = create_plan(evidence, _validated_terms(evidence, raw_terms), None)
    assert [(item["ad_variant_id"], item["scope"]["scope_id"], item["allocation_usd"])
            for item in plan["allocations_json"]] == [("ad_71", "scope_191", 150.0)]
    assert plan["unallocated_budget_usd"] == "0.00"
    conditions = [item for item in plan["comparisons_json"] if item["kind"] == "creative_clearance_condition"]
    ad71_condition = next(item for item in conditions if item["ad_id"] == "ad_71")
    assert ad71_condition["render"] == "top 76% height only"
    assert "caption and CTA unchanged" in ad71_condition["condition"]
    assert ad71_condition["narrowed_restrictions"]
    assert "new caption line's effect can't be isolated" in plan["rationale"]
    assert "For a clean comparison" in plan["rationale"]
    assert "caption and CTA unchanged" in plan["rationale"]
    audit = next(item for item in plan["comparisons_json"] if item["kind"] == "assignment_audit_guard")
    assert audit["comparison_id"] == "ab-test_52"
    assert audit["source_ids"] == ["ab-test_52"]


def test_pending_treatment_secondary_metric_holds_edit_and_keeps_supported_control():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_222")
    plan = create_plan(evidence, [], None)
    guard = next(item for item in plan["comparisons_json"] if item["kind"] == "pending_metric_guard")
    assert guard["decision"] == "hold_treatment_edit"
    assert guard["blocked_treatments"][0]["ad_id"] == "ad_159"
    assert guard["blocked_treatments"][0]["settles_on"] == "2026-12-23"
    assert all(item["ad_variant_id"] != "ad_159" for item in plan["allocations_json"])
    assert "Do not apply" in plan["rationale"]


def test_full_budget_alternative_uses_signed_contribution_and_incentive_for_net_rank():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_282")
    terms = [{"kind": "single_reservation_only", "value": True, "source_id": "case_282",
              "source_text": "Use at most one and leave the budget unallocated if neither offers positive net value."}]
    for row in evidence["ad_limits"]:
        if row["limit_id"] not in {"ad-limit_746", "ad-limit_748"}:
            continue
        value = "6.00" if row["ad_id"] == "ad_33" else "9.40"
        terms.append({"kind": "unit_value_usd", "value": value, "unit": "USD", "source_id": row["limit_id"],
                      "source_text": f"Contribution is ${value} per qualifying order", "ad_id": row["ad_id"],
                      "scope_id": row["scope_id"]})
    plan = create_plan(evidence, _validated_terms(evidence, terms), None)
    assert [(row["ad_variant_id"], row["allocation_usd"]) for row in plan["allocations_json"]] == [("ad_34", 150.0)]
    assert plan["unallocated_budget_usd"] == "0.00"
    decision = next(row for row in plan["comparisons_json"] if row["kind"] == "single_reservation_decision")
    assert decision["projected_outcomes"] == 25
    assert "$68.75" in plan["rationale"]


def test_case_282_replaces_contradictory_model_rationale_with_computed_explanation():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_282")
    terms = [{"kind": "single_reservation_only", "value": True, "source_id": "case_282",
              "source_text": "Use at most one and leave the budget unallocated if neither offers positive net value."}]
    for row in evidence["ad_limits"]:
        if row["limit_id"] not in {"ad-limit_746", "ad-limit_748"}:
            continue
        value = "6.00" if row["ad_id"] == "ad_33" else "9.40"
        terms.append({"kind": "unit_value_usd", "value": value, "unit": "USD", "source_id": row["limit_id"],
                      "source_text": f"Contribution is ${value} per qualifying order", "ad_id": row["ad_id"],
                      "scope_id": row["scope_id"]})
    validated = _validated_terms(evidence, terms)
    model_result = SimpleNamespace(
        rationale=("Ad 34 has an eligible return rate of 7.25% but lower contribution. "
                   "Ad 33 supports the stronger net contribution."),
        rejected_terms=(), rejected_creative=(), rejected_comparisons=(), evidence_source_ids=(),
        creative_recommendations=(), comparisons=(),
    )
    plan = create_plan(evidence, validated, model_result)
    assert [(row["ad_variant_id"], row["allocation_usd"]) for row in plan["allocations_json"]] == [("ad_34", 150.0)]
    assert "ad_34" in plan["rationale"] and "$68.75" in plan["rationale"]
    assert "stronger net contribution" not in plan["rationale"]
    assert "Decision warnings" not in plan["rationale"]
    audit = next(row for row in plan["comparisons_json"] if row["kind"] == "rationale_consistency")
    assert audit["status"] == "corrected"
    assert any("computed candidate ranking" in row["detail"] for row in plan["evidence_refs_json"])


def test_case_209_efficiency_rationale_cannot_override_secondary_limit():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_209")
    model_result = SimpleNamespace(
        rationale="Scope_425 delivers attended qualified token spend demos via ad_54 more efficiently than ad_55, satisfying the campaign criteria.",
        rejected_terms=(), rejected_creative=(), rejected_comparisons=(), evidence_source_ids=(),
        creative_recommendations=(), comparisons=(),
    )
    plan = create_plan(evidence, [], model_result)
    assert [(row["ad_variant_id"], row["scope"]["scope_id"]) for row in plan["allocations_json"]] == [("ad_55", "scope_425")]
    assert "ad_54" not in plan["rationale"]
    audit = next(row for row in plan["comparisons_json"] if row["kind"] == "rationale_consistency")
    assert audit["status"] == "corrected"


def test_signed_indivisible_reservation_funds_one_block_and_leaves_remainder():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_586")
    terms = _validated_terms(evidence, [{"kind": "single_reservation_only", "value": True, "source_id": "case_586",
                                         "source_text": "Book at most one complete block at its signed amount."}])
    plan = create_plan(evidence, terms, None)
    assert [(row["ad_variant_id"], row["scope"]["scope_id"], row["allocation_usd"])
            for row in plan["allocations_json"]] == [("ad_75", "scope_638", 139.0)]
    assert plan["unallocated_budget_usd"] == "16.00"
    assert next(row for row in plan["comparisons_json"] if row["kind"] == "single_reservation_decision")["projected_outcomes"] == 29


@pytest.mark.parametrize(("case_id", "media", "fee", "expected_leftover"), [
    ("case_233", "32", "0", "44.00"),
    ("case_374", "20", "16", "37.00"),
    ("case_490", "28", "0", "41.00"),
])
def test_slot_minimum_spend_plus_setup_fee_is_checked_after_rollout(case_id, media, fee, expected_leftover):
    evidence = EvidenceStore(ROOT).get_case_evidence(case_id)
    question = evidence["request"]["question"]
    if case_id == "case_233":
        quote = "at least $32 of media per arm"
    elif case_id == "case_374":
        quote = "at least $20 of media per arm plus a one-time $16 setup fee"
    else:
        quote = "at least $28 of media per arm"
    raw = {"kind": "test_budget_requirement", "value": {"media_per_arm_usd": media, "setup_fee_usd": fee},
           "source_id": case_id, "source_text": quote}
    terms = _validated_terms(evidence, [raw])
    plan = create_plan(evidence, terms, None)
    assert plan["unallocated_budget_usd"] == expected_leftover
    budget_check = next(item for item in plan["comparisons_json"] if item["kind"] == "test_budget_feasibility")
    minimum = Decimal(media) * 2 + Decimal(fee)
    assert budget_check["minimum_required_usd"] == f"{minimum:.2f}"
    assert budget_check["feasible"] is (minimum <= Decimal(expected_leftover))


def test_current_slot_pair_uses_updated_quote_and_full_settlement_window():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_433")
    limit = next(row for row in evidence["ad_limits"] if row["limit_id"] == "ad-limit_698")
    quote = limit["reason"]
    common = {"kind": "test_slot_option", "source_id": limit["limit_id"]}
    options = [
        {**common, "source_text": quote,
         "value": {"label": "Standard", "ad_id": limit["ad_id"], "scope_id": limit["scope_id"], "price_usd": "28", "minimum_per_arm": 24, "capacity_per_arm": 30,
                   "delivery_per_arm_per_day": 12, "start_date": "2026-02-22", "review_days": 2}},
        {**common, "source_text": quote,
         "value": {"label": "Accelerated", "ad_id": limit["ad_id"], "scope_id": limit["scope_id"], "price_usd": "22", "minimum_per_arm": 16, "capacity_per_arm": 17,
                   "delivery_per_arm_per_day": 16, "start_date": "2026-02-22", "review_days": 2}},
    ]
    validated = _validated_terms(evidence, options)
    rows, _, chosen = _evaluate_test_slots(validated, evidence["request"],
                                            {row["scope_id"]: row for row in evidence["scopes"]}, Decimal("140"))
    assert chosen["label"] == "Accelerated"
    assert chosen["settled_date"] == "2026-02-25"
    assert all(row["source_ids"] == [limit["limit_id"]] for row in rows)


def test_case_433_unlinked_positive_targeting_cannot_zero_eligible_rollout():
    evidence = EvidenceStore(ROOT).get_case_evidence("case_433")
    brief = evidence["brief"]
    quote = "Get platform engineers, API architects and engineering leads in the US and Canada to download Postman’s guide to managing API sprawl."
    raw_exclusion = [{"kind": "eligibility_restriction", "effect": "exclude",
                      "value": "exclude non-US and non-eligible scopes", "source_id": brief["source_id"],
                      "source_text": quote}]
    rejected = validate_question_terms(
        raw_exclusion,
        sources={brief["source_id"]: brief["text"], evidence["request"]["case_id"]: evidence["request"]["question"]},
        known_ad_ids={row["ad_id"] for row in evidence["ads"]} | {row["ad_id"] for row in evidence["deliveries"]},
        known_scope_ids={row["scope_id"] for row in evidence["scopes"]},
        known_scope_markets={row["scope_id"]: "|".join(str(row.get(key)) for key in ("region", "city", "country") if row.get(key))
                             for row in evidence["scopes"]},
        as_of=evidence["request"]["as_of"], decision_deadline=evidence["request"]["decision_deadline"],
        request_source_id=evidence["request"]["case_id"],
    )
    assert rejected["valid"] == []
    assert any("blanket exclusions" in row["reason"] for row in rejected["rejected"])

    limit = next(row for row in evidence["ad_limits"] if row["limit_id"] == "ad-limit_698")
    options = [
        {"kind": "test_slot_option", "source_id": limit["limit_id"], "source_text": limit["reason"],
         "value": {"label": "Standard", "ad_id": limit["ad_id"], "scope_id": limit["scope_id"],
                   "price_usd": "28", "minimum_per_arm": 24, "capacity_per_arm": 30,
                   "delivery_per_arm_per_day": 12, "start_date": "2026-02-22", "review_days": 2}},
        {"kind": "test_slot_option", "source_id": limit["limit_id"], "source_text": limit["reason"],
         "value": {"label": "Accelerated", "ad_id": limit["ad_id"], "scope_id": limit["scope_id"],
                   "price_usd": "22", "minimum_per_arm": 16, "capacity_per_arm": 17,
                   "delivery_per_arm_per_day": 16, "start_date": "2026-02-22", "review_days": 2}},
    ]
    plan = create_plan(evidence, _validated_terms(evidence, options), None)
    assert [(row["ad_variant_id"], row["scope"]["scope_id"], row["allocation_usd"])
            for row in plan["allocations_json"]] == [("ad_24", "scope_253", 110.0)]
    assert plan["unallocated_budget_usd"] == "30.00"
    assert next(row for row in plan["comparisons_json"] if row["kind"] == "test_slot_feasibility"
                and row["selected"])["label"] == "Accelerated"


def test_per_arm_minimum_without_a_validated_term_is_flagged_not_assumed_free(tmp_path):
    from fairshare.evaluator import _deterministic_check
    from fairshare.tracing import TraceWriter
    evidence = EvidenceStore(ROOT).get_case_evidence("case_490")
    plan = create_plan(evidence, [], None)
    budget_check = next(item for item in plan["comparisons_json"] if item["kind"] == "test_budget_feasibility")
    assert budget_check["feasible"] is False
    assert "no source-validated" in budget_check["reason"].lower()
    TraceWriter(tmp_path, evidence["request"]["case_id"]).append(
        "precomputed_evidence", source_ids=[evidence["request"]["case_id"]])
    verdict = _deterministic_check(evidence["request"], evidence, plan, traces=tmp_path)
    assert verdict["reasoning"] is False
    assert any("test_budget_requirement" in issue for issue in verdict["issues"])
