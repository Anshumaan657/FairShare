"""Validation for model-extracted request/evidence terms."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any


MONEY_KINDS = {"price_usd", "fee_usd", "unit_value_usd", "incentive_cost_usd", "block_price_usd", "test_price_usd"}
INTEGER_KINDS = {"minimum_outcomes", "max_blocks", "capacity_units", "arm_units", "delivery_days", "reporting_days"}
DATE_KINDS = {"effective_date", "deadline", "test_date"}
TEXT_KINDS = {"creative_restriction", "eligibility_restriction", "test_constraint"}
ALLOWED_KINDS = MONEY_KINDS | INTEGER_KINDS | DATE_KINDS | TEXT_KINDS


def validate_question_terms(
    terms: Any,
    *,
    sources: dict[str, str],
    known_ad_ids: set[str],
    known_scope_ids: set[str],
    as_of: str,
    decision_deadline: str,
) -> dict[str, list[dict[str, Any]]]:
    """Accept only typed claims whose cited text exists in the available evidence."""
    if not isinstance(terms, list):
        return {"valid": [], "rejected": [{"reason": "terms must be a list"}]}
    try:
        as_of_date = date.fromisoformat(as_of)
        deadline_date = date.fromisoformat(decision_deadline)
    except ValueError:
        return {"valid": [], "rejected": [{"reason": "request dates are invalid"}]}

    valid: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, term in enumerate(terms):
        issues: list[str] = []
        if not isinstance(term, dict):
            rejected.append({"index": index, "reason": "term must be an object"})
            continue
        kind = term.get("kind")
        source_id = term.get("source_id")
        source_text = term.get("source_text")
        if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
            issues.append("unsupported term kind")
        if not isinstance(source_id, str) or source_id not in sources:
            issues.append("source_id is not available for this case")
        if not isinstance(source_text, str) or not source_text.strip():
            issues.append("source_text is required")
        elif isinstance(source_id, str) and source_id in sources and source_text not in sources[source_id]:
            issues.append("source_text is not an exact substring of the cited source")

        normalized: dict[str, Any] = {key: term.get(key) for key in ("kind", "source_id", "source_text", "ad_id", "scope_id", "unit", "value", "effect") if key in term}
        if kind in MONEY_KINDS:
            try:
                value = Decimal(str(term.get("value")))
                if not value.is_finite() or value < 0:
                    raise InvalidOperation
                if term.get("unit", "USD") != "USD":
                    issues.append("money term must use USD")
                normalized["value"] = str(value)
                normalized["unit"] = "USD"
            except (InvalidOperation, TypeError, ValueError):
                issues.append("money value must be a non-negative finite number")
        elif kind in INTEGER_KINDS:
            value = term.get("value")
            if isinstance(value, bool):
                issues.append("count value must be an integer")
            else:
                try:
                    number = Decimal(str(value))
                    if not number.is_finite() or number < 0 or number != number.to_integral_value():
                        raise InvalidOperation
                    normalized["value"] = int(number)
                    normalized["unit"] = term.get("unit", "units")
                except (InvalidOperation, TypeError, ValueError):
                    issues.append("count value must be a non-negative integer")
        elif kind in DATE_KINDS:
            try:
                parsed = date.fromisoformat(str(term.get("value")))
                if kind == "deadline" and parsed > deadline_date:
                    issues.append("deadline exceeds the request deadline")
                normalized["value"] = parsed.isoformat()
                normalized["unit"] = "date"
            except (ValueError, TypeError):
                issues.append("date must use ISO-8601 YYYY-MM-DD")
            if kind == "test_date" and isinstance(term.get("value"), str):
                try:
                    parsed = date.fromisoformat(term["value"])
                    if parsed < as_of_date:
                        issues.append("test date precedes the decision cutoff")
                except ValueError:
                    pass
        elif kind in TEXT_KINDS:
            value = term.get("value")
            if not isinstance(value, str) or not value.strip():
                issues.append("text term value is required")
            effect = term.get("effect", "note")
            if kind in {"eligibility_restriction", "creative_restriction"}:
                if not isinstance(effect, str) or effect not in {"exclude", "note"}:
                    issues.append("restriction effect must be exclude or note")
                normalized["effect"] = effect
        ad_id = term.get("ad_id")
        if ad_id is not None and (not isinstance(ad_id, str) or ad_id not in known_ad_ids):
            issues.append("ad_id is not present in this case evidence")
        scope_id = term.get("scope_id")
        if scope_id is not None and (not isinstance(scope_id, str) or scope_id not in known_scope_ids):
            issues.append("scope_id is not present in this case evidence")
        if issues:
            rejected.append({"index": index, "source_id": source_id, "source_text": source_text, "reason": "; ".join(issues)})
        else:
            valid.append(normalized)
    return {"valid": valid, "rejected": rejected}
