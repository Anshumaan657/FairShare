"""Deterministic evidence-to-allocation decision construction."""

from __future__ import annotations

import re
from datetime import date, timedelta
from math import ceil
from collections import defaultdict
from decimal import Decimal
from typing import Any

from .allocator import Allocation, AllocationResult, Candidate, allocate, meets_limit, money
from .metrics import aggregate_metrics


NONCURRENT_REASON = re.compile(r"\b(superseded|replaced|rescinded|cancelled|canceled|expired|future window|next window|not current|no longer applies)\b", re.I)
UNTIL_DATE = re.compile(r"\b(?:until|through|expires? on)\s+(\d{4}-\d{2}-\d{2})\b", re.I)


def select_applicable_limit(rows: list[dict[str, Any]], *, as_of: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Resolve temporal limit revisions using dates and reason evidence."""
    available = []
    warnings = []
    for row in rows:
        if not row.get("reported_by_cutoff", row.get("reported_on", "") <= as_of):
            continue
        if not row.get("effective_by_cutoff", row.get("effective_on", "") <= as_of):
            continue
        reason = str(row.get("reason") or "")
        if NONCURRENT_REASON.search(reason):
            continue
        expiry = UNTIL_DATE.search(reason)
        if expiry and expiry.group(1) < as_of:
            continue
        available.append(row)
    if not available:
        return None, warnings
    available.sort(key=lambda row: (row.get("effective_on", ""), row.get("reported_on", ""), row.get("limit_id", "")))
    latest = available[-1]
    peers = [row for row in available if (row.get("effective_on"), row.get("reported_on")) == (latest.get("effective_on"), latest.get("reported_on"))]
    signatures = {(row.get("max_spend_usd"), row.get("remaining_capacity")) for row in peers}
    if len(signatures) > 1:
        warnings.append("Conflicting ad-limit revisions share the latest effective and reported dates; no ambiguous cap was applied.")
        return None, warnings
    return latest, warnings


def _term_for(terms: list[dict[str, Any]], *, kind: str, source_id: str, ad_id: str, scope_id: str) -> dict[str, Any] | None:
    matches = [term for term in terms if term.get("kind") == kind and term.get("source_id") == source_id
               and term.get("ad_id") in (None, ad_id) and term.get("scope_id") in (None, scope_id)]
    return matches[0] if len(matches) == 1 else None


def _allocate_fixed_options(options: list[dict[str, Any]], request: dict[str, Any],
                            scopes: dict[str, dict[str, Any]], limits: dict[tuple[str, str], list[dict[str, Any]]],
                            terms: list[dict[str, Any]]) -> tuple[AllocationResult, list[dict[str, Any]], list[str], str | None]:
    """Choose one validated fixed bundle after checking the complete option's constraints."""
    budget = money(request["budget_usd"])
    candidates = []
    warnings: list[str] = []
    for term in options:
        option = term["value"]
        label = option["label"]
        by_pair: dict[tuple[str, str], dict[str, Any]] = {}
        scope_spend: dict[str, Decimal] = defaultdict(Decimal)
        total_spend = Decimal("0.00")
        total_outcomes = total_num = total_den = 0
        issue = None
        for placement in option["allocations"]:
            ad_id, scope_id = placement["ad_id"], placement["scope_id"]
            scope = scopes.get(scope_id)
            if not scope or int(scope.get("eligible") or 0) != 1:
                issue = f"{label}: placement {ad_id}@{scope_id} is not eligible."
                break
            spend = money(placement["spend_usd"])
            if spend is None or spend <= 0:
                issue = f"{label}: placement {ad_id}@{scope_id} has invalid spend."
                break
            selected, limit_warnings = select_applicable_limit(limits.get((ad_id, scope_id), []), as_of=request["as_of"])
            warnings.extend(f"{ad_id}@{scope_id}: {detail}" for detail in limit_warnings)
            ad_cap = Decimal(str(selected["max_spend_usd"])) if selected and selected.get("max_spend_usd") is not None else None
            capacity = selected.get("remaining_capacity") if selected else None
            if selected and capacity == 0:
                ad_cap = Decimal("0") if ad_cap is None else min(ad_cap, Decimal("0"))
            elif selected and capacity is not None and int(capacity) > 0:
                price = (_term_for(terms, kind="unit_value_usd", source_id=selected["limit_id"], ad_id=ad_id, scope_id=scope_id)
                         or _term_for(terms, kind="price_usd", source_id=selected["limit_id"], ad_id=ad_id, scope_id=scope_id))
                if price and re.search(r"\b(per\s+(unit|order|download|lead)|each\s+(unit|order|download|lead))\b", str(selected.get("reason") or ""), re.I):
                    converted = Decimal(str(capacity)) * Decimal(str(price["value"]))
                    ad_cap = converted if ad_cap is None else min(ad_cap, converted)
                else:
                    warnings.append(f"{ad_id}@{scope_id}: remaining_capacity={capacity} has no validated dollar conversion; no additional ceiling inferred.")
            if ad_cap is not None and spend > ad_cap:
                issue = f"{label}: {ad_id}@{scope_id} spend ${spend} exceeds its applicable ad limit ${ad_cap}."
                break
            by_pair.setdefault((ad_id, scope_id), {"spend": Decimal("0.00"), "outcomes": 0, "num": 0, "den": 0,
                                                    "limit_id": selected.get("limit_id") if selected else None})
            pair = by_pair[(ad_id, scope_id)]
            pair["spend"] += spend
            pair["outcomes"] += int(placement["primary_outcomes"])
            pair["num"] += int(placement["secondary_numerator"])
            pair["den"] += int(placement["secondary_denominator"])
            scope_spend[scope_id] += spend
            total_spend += spend
            total_outcomes += int(placement["primary_outcomes"])
            total_num += int(placement["secondary_numerator"])
            total_den += int(placement["secondary_denominator"])
        if issue is None and total_spend > budget:
            issue = f"{label}: total spend ${total_spend} exceeds the request budget ${budget}."
        if issue is None:
            for scope_id, spend in scope_spend.items():
                cap = scopes[scope_id].get("max_spend_usd")
                if cap is not None and spend > Decimal(str(cap)):
                    issue = f"{label}: spend ${spend} exceeds scope {scope_id} cap ${cap}."
                    break
        secondary_value = Decimal(total_num) * Decimal(100) / Decimal(total_den) if total_den else None
        secondary_pass = meets_limit(secondary_value, request["secondary_operator"], request["secondary_limit_pct"]) if issue is None else False
        if issue is None and secondary_pass is not True:
            issue = f"{label}: combined projected {request['secondary_metric']} does not meet the {request['secondary_limit_pct']}% limit."
        if issue:
            warnings.append(f"Rejected fixed booking option from {term['source_id']}: {issue}")
            continue
        if request["objective"] == "max_confirmed_outcomes":
            rank = (-total_outcomes, total_spend, label)
        elif request["objective"] == "cost_per_outcome":
            if total_outcomes <= 0:
                warnings.append(f"Rejected fixed booking option from {term['source_id']}: {label} has no projected outcomes.")
                continue
            rank = (total_spend / Decimal(total_outcomes), -total_outcomes, label)
        elif request["objective"] == "net_value":
            value_term = _term_for(terms, kind="unit_value_usd", source_id=request["case_id"], ad_id="", scope_id="")
            unit_value = request.get("outcome_value_usd") or (value_term["value"] if value_term else None)
            if unit_value is None or total_spend <= 0:
                warnings.append(f"Rejected fixed booking option from {term['source_id']}: {label} lacks a supported unit value for net ranking.")
                continue
            incentive = Decimal(str(request.get("incentive_cost_usd") or 0))
            contribution_per_dollar = (Decimal(total_outcomes) * (Decimal(str(unit_value)) - incentive) - total_spend) / total_spend
            if contribution_per_dollar <= 0:
                warnings.append(f"Rejected fixed booking option from {term['source_id']}: {label} has no positive projected net value.")
                continue
            rank = (-contribution_per_dollar, -total_outcomes, label)
        else:
            raise ValueError(f"Unsupported objective for fixed booking options: {request['objective']}")
        candidates.append((rank, label, term, by_pair, secondary_value, secondary_pass))

    if not candidates:
        return AllocationResult((), budget, ()), [], warnings, None
    _, label, term, by_pair, combined_secondary, secondary_pass = min(candidates, key=lambda item: item[0])
    allocations = []
    metrics = []
    source_id = term["source_id"]
    for (ad_id, scope_id), values in sorted(by_pair.items()):
        ids = tuple(item for item in (source_id, values["limit_id"]) if item)
        allocations.append(Allocation(ad_id, scope_id, values["spend"], values["limit_id"], ids))
        denominator = values["den"]
        local_secondary = Decimal(values["num"]) * Decimal(100) / Decimal(denominator) if denominator else None
        metrics.append({
            "ad_variant_id": ad_id, "scope": {"scope_id": scope_id}, "spend_usd": float(values["spend"]),
            "qualifying_outcomes": values["outcomes"], "projection_label": label,
            "projection_source_id": source_id,
            "primary": {"name": request["objective"], "status": "projected", "unit": "count", "value": values["outcomes"]},
            "secondary": {"name": request["secondary_metric"], "status": "projected", "unit": "percent",
                          "value": float(local_secondary) if local_secondary is not None else None,
                          "numerator": values["num"], "denominator": denominator,
                          "combined_option_value": float(combined_secondary), "meets_limit": secondary_pass,
                          "operator": request["secondary_operator"], "limit": request["secondary_limit_pct"]},
            "evidence_ids": list(ids),
        })
    spend = sum((item.allocation_usd for item in allocations), Decimal("0.00"))
    return AllocationResult(tuple(allocations), budget - spend), metrics, warnings, label


def _evaluate_test_slots(terms: list[dict[str, Any]], request: dict[str, Any],
                         scopes: dict[str, dict[str, Any]], remaining_budget: Decimal) -> tuple[list[dict[str, Any]], list[str], dict[str, Any] | None]:
    options = [term for term in terms if term.get("kind") == "test_slot_option"]
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    feasible: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    deadline = date.fromisoformat(request["decision_deadline"])
    for term in options:
        value = term["value"]
        minimum = int(value["minimum_per_arm"])
        capacity = int(value["capacity_per_arm"])
        rate = int(value["delivery_per_arm_per_day"])
        delivery_days = ceil(minimum / rate) if rate else None
        settled = date.fromisoformat(value["start_date"]) + timedelta(days=(delivery_days or 0) + int(value["review_days"])) if delivery_days else None
        price = Decimal(str(value["price_usd"]))
        scope = scopes.get(value["scope_id"])
        checks = {
            "capacity": capacity >= minimum,
            "scope_eligible": bool(scope and int(scope.get("eligible") or 0) == 1),
            "settles_by_deadline": bool(settled and settled <= deadline),
            "fits_remaining_budget": price <= remaining_budget,
        }
        is_feasible = all(checks.values())
        row = {
            "kind": "test_slot_feasibility", "label": value["label"],
            "ad_id": value["ad_id"], "scope_id": value["scope_id"],
            "price_usd": f"{price:.2f}", "sample_per_arm": minimum,
            "capacity_per_arm": capacity, "delivery_days": delivery_days,
            "settled_date": settled.isoformat() if settled else None,
            "deadline": deadline.isoformat(), "source_ids": [term["source_id"]],
            "checks": checks, "feasible": is_feasible,
        }
        rows.append(row)
        if is_feasible:
            feasible.append(((-minimum, price, value["label"]), row))
    chosen = min(feasible, key=lambda item: item[0])[1] if feasible else None
    if options and chosen is None:
        warnings.append("No quoted test slot is feasible under arm capacity, settlement deadline, eligibility, and remaining budget.")
    if chosen:
        chosen["selected"] = True
        for row in rows:
            row.setdefault("selected", False)
    elif rows:
        for row in rows:
            row["selected"] = False
    requested = bool(re.search(r"\b(?:test slot|slot quote|approved slot|test inventory|trial slot)\b", str(request.get("question", "")), re.I))
    if requested and not options:
        warnings.append("The request asks for test-slot feasibility, but no current source-validated priced slot option was extracted; no test is scheduled.")
        rows.append({"kind": "test_slot_feasibility", "feasible": False, "selected": False,
                     "reason": "No source-validated slot terms were available."})
    return rows, warnings, chosen


def create_plan(evidence: dict[str, Any], valid_terms: list[dict[str, Any]], agent_result: Any | None) -> dict[str, Any]:
    request = evidence["request"]
    scopes = {row["scope_id"]: row for row in evidence["scopes"]}
    deliveries_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in evidence["deliveries"]:
        scope = scopes.get(row["scope_id"])
        if scope and int(scope.get("eligible") or 0) == 1:
            deliveries_by_pair[(row["ad_id"], row["scope_id"])].append(row)

    candidates: list[Candidate] = []
    metrics_rows: list[dict[str, Any]] = []
    refs: dict[str, str] = {request["case_id"]: "Request question, goal, and decision cutoff."}
    warnings: list[str] = []
    excluded_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for term in valid_terms:
        if term.get("kind") not in {"eligibility_restriction", "creative_restriction"} or term.get("effect") != "exclude":
            continue
        matches = [pair for pair in deliveries_by_pair
                   if (term.get("ad_id") is None or pair[0] == term["ad_id"])
                   and (term.get("scope_id") is None or pair[1] == term["scope_id"])]
        if not matches:
            warnings.append(f"Restriction from {term.get('source_id')} could not be linked to an evidenced placement; it was not applied.")
        for pair in matches:
            excluded_pairs[pair].append(term)
    all_limits: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for limit in evidence["ad_limits"]:
        all_limits[(limit["ad_id"], limit["scope_id"])].append(limit)

    for (ad_id, scope_id), deliveries in sorted(deliveries_by_pair.items()):
        ids = {item["delivery_id"] for item in deliveries}
        outcomes = [row for row in evidence["outcome_reports"] if row["delivery_id"] in ids]
        secondary = [row for row in evidence["secondary_reports"] if row["delivery_id"] in ids]
        unit_value_term = _term_for(valid_terms, kind="unit_value_usd", source_id=request["case_id"], ad_id=ad_id, scope_id=scope_id)
        incentive_term = _term_for(valid_terms, kind="incentive_cost_usd", source_id=request["case_id"], ad_id=ad_id, scope_id=scope_id)
        outcome_value = request.get("outcome_value_usd") or (unit_value_term["value"] if unit_value_term else None)
        incentive_cost = request.get("incentive_cost_usd") or (incentive_term["value"] if incentive_term else 0)
        aggregate = aggregate_metrics(
            deliveries, outcomes, secondary,
            success_event=request["success_event"], secondary_metric=request["secondary_metric"],
            secondary_operator=request["secondary_operator"], secondary_limit=request["secondary_limit_pct"],
            objective=request["objective"], as_of=request["as_of"],
            outcome_value_usd=outcome_value,
            incentive_cost_usd=incentive_cost,
        )
        metric = aggregate.to_json(ad_id, scope_id)
        if request["objective"] == "max_confirmed_outcomes":
            metric["primary"]["name"] = "max_confirmed_outcomes"
            metric["primary"]["unit"] = "count"
        metrics_rows.append(metric)
        refs.update({source: f"Performance evidence used for {ad_id} in {scope_id}." for source in aggregate.evidence_ids})
        for warning in aggregate.warnings:
            warnings.append(f"{ad_id}@{scope_id}: {warning}")

        limit, limit_warnings = select_applicable_limit(all_limits[(ad_id, scope_id)], as_of=request["as_of"])
        warnings.extend(f"{ad_id}@{scope_id}: {warning}" for warning in limit_warnings)
        ad_cap = limit.get("max_spend_usd") if limit else None
        limit_id = limit.get("limit_id") if limit else None
        capacity = limit.get("remaining_capacity") if limit else None
        capacity_spend = None
        if limit and limit_id:
            refs[limit_id] = str(limit.get("reason") or "Applicable ad-specific limit record.")
            price_term = _term_for(valid_terms, kind="unit_value_usd", source_id=limit_id, ad_id=ad_id, scope_id=scope_id)
            price_term = price_term or _term_for(valid_terms, kind="price_usd", source_id=limit_id, ad_id=ad_id, scope_id=scope_id)
            reason = str(limit.get("reason") or "")
            if capacity == 0:
                capacity_spend = Decimal("0.00")
                warnings.append(f"{ad_id}@{scope_id}: remaining_capacity is zero units; the evidenced inventory cap binds spend at $0.")
            elif capacity is not None and price_term and re.search(r"\b(per\s+(unit|order|download|lead)|each\s+(unit|order|download|lead))\b", reason, re.I):
                capacity_spend = Decimal(str(capacity)) * Decimal(str(price_term["value"]))
                refs[limit_id] = reason
            elif capacity is not None:
                warnings.append(f"{ad_id}@{scope_id}: remaining_capacity={capacity} has no validated price conversion; no dollar ceiling inferred.")

        terms = valid_terms
        block_term = (_term_for(terms, kind="block_price_usd", source_id=limit_id, ad_id=ad_id, scope_id=scope_id) if limit_id else None)
        block_term = block_term or _term_for(terms, kind="block_price_usd", source_id=request["case_id"], ad_id=ad_id, scope_id=scope_id)
        max_blocks_term = (_term_for(terms, kind="max_blocks", source_id=limit_id, ad_id=ad_id, scope_id=scope_id) if limit_id else None)
        max_blocks_term = max_blocks_term or _term_for(terms, kind="max_blocks", source_id=request["case_id"], ad_id=ad_id, scope_id=scope_id)
        primary_status = aggregate.primary.status
        if (ad_id, scope_id) in excluded_pairs:
            for term in excluded_pairs[(ad_id, scope_id)]:
                warnings.append(f"Excluded {ad_id}@{scope_id} by validated {term['kind']} from {term['source_id']}.")
            continue
        candidates.append(Candidate(
            ad_id=ad_id, scope_id=scope_id, spend_usd=aggregate.spend_usd,
            qualifying_outcomes=aggregate.qualifying_outcomes, secondary_value=aggregate.secondary.value,
            secondary_operator=request["secondary_operator"], secondary_limit=request["secondary_limit_pct"],
            secondary_status=aggregate.secondary.status, primary_status=primary_status,
            eligible=True, primary_supported=aggregate.primary.value is not None,
            evidence_ids=aggregate.evidence_ids + ((limit_id,) if limit_id else ()),
            ad_limit_id=limit_id, ad_cap_usd=ad_cap, capacity_units=capacity,
            capacity_spend_usd=capacity_spend,
            block_usd=block_term["value"] if block_term else None,
            max_blocks=max_blocks_term["value"] if max_blocks_term else None,
            unit_value_usd=outcome_value,
            incentive_cost_usd=incentive_cost,
        ))

    fixed_options = [term for term in valid_terms if term.get("kind") == "fixed_booking_option"]
    fixed_required = (bool(re.search(r"\bfixed\b", str(request.get("question", "")), re.I))
                     and bool(re.search(r"\b(?:cannot|can't|may not)\s+be\s+prorat", str(request.get("question", "")), re.I)))
    selected_fixed_option = None
    if fixed_options:
        allocation, projected_metrics, fixed_warnings, selected_fixed_option = _allocate_fixed_options(
            fixed_options, request, scopes, all_limits, valid_terms,
        )
        warnings.extend(fixed_warnings)
        selected_metrics = projected_metrics
    elif fixed_required:
        allocation = AllocationResult((), money(request["budget_usd"]), ())
        selected_metrics = []
        warnings.append("Request has fixed non-proratable alternatives, but none were source-validated; no allocation was made.")
    else:
        allocation = allocate(
            objective=request["objective"], budget_usd=request["budget_usd"], candidates=candidates,
            scope_caps_usd={scope_id: scope.get("max_spend_usd") for scope_id, scope in scopes.items()
                            if int(scope.get("eligible") or 0) == 1},
        )
        selected_metrics = metrics_rows
    test_slots, test_warnings, selected_test = _evaluate_test_slots(valid_terms, request, scopes,
                                                                     allocation.unallocated_budget_usd)
    warnings.extend(test_warnings)
    for scope_id, scope in scopes.items():
        if int(scope.get("eligible") or 0) == 1:
            refs[scope_id] = f"Eligible scope with shared cap ${scope.get('max_spend_usd')}."
    for ad in evidence["ads"]:
        refs[ad["ad_id"]] = "Served creative copy and catalog metadata."
    for term in valid_terms:
        refs[term["source_id"]] = f"Validated question/evidence term {term['kind']}={term['value']} {term.get('unit', '')}; source text: {term['source_text']}"
    if agent_result:
        for group, rejected in (("term", agent_result.rejected_terms),
                                ("creative recommendation", agent_result.rejected_creative),
                                ("comparison", agent_result.rejected_comparisons)):
            for item in rejected:
                detail = str(item.get("reason", "failed validation"))[:300]
                warnings.append(f"Rejected model {group}: {detail}")
        for source_id in agent_result.evidence_source_ids:
            refs.setdefault(source_id, "Cited by the model as support for its explanation.")
        for item in list(agent_result.creative_recommendations) + list(agent_result.comparisons):
            detail = item.get("proposed_change") or item.get("finding") or item.get("decision_rule") or "Model recommendation cites this source."
            for source_id in item.get("source_ids", []):
                refs.setdefault(source_id, f"Supports: {str(detail)[:300]}")
    refs_json = [{"source_id": key, "detail": detail} for key, detail in sorted(refs.items())]
    allocations = allocation.to_json()
    for warning in allocation.warnings:
        warnings.append(warning["detail"])
    if warnings:
        refs_json.extend({"source_id": str(item.get("source_id") or request["case_id"]),
                          "detail": item.get("detail", str(item))} for item in allocation.warnings)
        refs_json.extend({"source_id": request["case_id"], "detail": f"Decision warning: {warning}"}
                         for warning in sorted(set(warnings)))

    rationale = getattr(agent_result, "rationale", "") if agent_result else ""
    if fixed_options or fixed_required:
        if selected_fixed_option:
            projected = sum(item["qualifying_outcomes"] for item in selected_metrics)
            rationale = (f"Selected the complete fixed booking option '{selected_fixed_option}' with {projected} projected qualifying outcomes. "
                         f"Its combined projected {request['secondary_metric']} passes the stated limit; ${allocation.unallocated_budget_usd} remains unallocated.")
        else:
            rationale = (f"No fixed booking option passed the evidence-based budget, applicable caps, and combined {request['secondary_metric']} limit. "
                         f"The full ${allocation.unallocated_budget_usd} remains unallocated.")
    if not rationale:
        funded = len(allocations)
        rationale = (f"Funded {funded} evidence-supported placement(s) under the {request['objective']} objective and "
                     f"{request['secondary_metric']} limit. ${allocation.unallocated_budget_usd} remains unallocated "
                     "where current performance or applicable caps do not support additional spend.")
    if warnings:
        rationale = f"{rationale} Decision warnings: {' '.join(sorted(set(warnings)))}"
    creative = list(getattr(agent_result, "creative_recommendations", ())) if agent_result else []
    comparisons = list(getattr(agent_result, "comparisons", ())) if agent_result else []
    comparisons.extend(test_slots)
    if selected_test:
        infeasible = [item for item in test_slots if item.get("kind") == "test_slot_feasibility" and not item.get("feasible")]
        rejection_reasons = []
        for item in infeasible:
            failed = [key.replace("_", " ") for key, passed in item.get("checks", {}).items() if not passed]
            rejection_reasons.append(f"{item.get('label', 'Other slot')} fails {'/'.join(failed)}.")
        rationale = (f"Rollout allocations total ${money(request['budget_usd']) - allocation.unallocated_budget_usd:.2f}; "
                     f"${allocation.unallocated_budget_usd:.2f} remains unallocated for rollout. The largest feasible test is "
                     f"{selected_test['label']} with {selected_test['sample_per_arm']} users per arm, costing ${selected_test['price_usd']} separately; "
                     f"it settles {selected_test['settled_date']} by the {selected_test['deadline']} deadline. " + " ".join(rejection_reasons))
    elif test_warnings:
        rationale = (f"No source-validated test slot can be scheduled. ${allocation.unallocated_budget_usd:.2f} remains unallocated for rollout; "
                     "a current quoted inventory option with arm capacity, timing, and price is needed before scheduling a test.")
    return {
        "case_id": request["case_id"], "allocations_json": allocations,
        "unallocated_budget_usd": f"{allocation.unallocated_budget_usd:.2f}",
        "decision_metrics_json": selected_metrics,
        "creative_recommendations_json": creative, "comparisons_json": comparisons,
        "evidence_refs_json": refs_json, "rationale": rationale[:1200],
        "_warnings": sorted(set(warnings)),
    }
