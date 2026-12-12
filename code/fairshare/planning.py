"""Deterministic evidence-to-allocation decision construction."""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

from .allocator import Candidate, allocate, meets_limit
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

    allocation = allocate(
        objective=request["objective"], budget_usd=request["budget_usd"], candidates=candidates,
        scope_caps_usd={scope_id: scope.get("max_spend_usd") for scope_id, scope in scopes.items()
                        if int(scope.get("eligible") or 0) == 1},
    )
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
    selected_metrics = metrics_rows
    for warning in allocation.warnings:
        warnings.append(warning["detail"])
    if warnings:
        refs_json.extend({"source_id": str(item.get("source_id") or request["case_id"]),
                          "detail": item.get("detail", str(item))} for item in allocation.warnings)
        refs_json.extend({"source_id": request["case_id"], "detail": f"Decision warning: {warning}"}
                         for warning in sorted(set(warnings)))

    rationale = getattr(agent_result, "rationale", "") if agent_result else ""
    if not rationale:
        funded = len(allocations)
        rationale = (f"Funded {funded} evidence-supported placement(s) under the {request['objective']} objective and "
                     f"{request['secondary_metric']} limit. ${allocation.unallocated_budget_usd} remains unallocated "
                     "where current performance or applicable caps do not support additional spend.")
    if warnings:
        rationale = f"{rationale} Decision warnings: {' '.join(sorted(set(warnings)))}"
    creative = list(getattr(agent_result, "creative_recommendations", ())) if agent_result else []
    comparisons = list(getattr(agent_result, "comparisons", ())) if agent_result else []
    return {
        "case_id": request["case_id"], "allocations_json": allocations,
        "unallocated_budget_usd": f"{allocation.unallocated_budget_usd:.2f}",
        "decision_metrics_json": selected_metrics,
        "creative_recommendations_json": creative, "comparisons_json": comparisons,
        "evidence_refs_json": refs_json, "rationale": rationale[:1200],
        "_warnings": sorted(set(warnings)),
    }
