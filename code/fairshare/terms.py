"""Validation for model-extracted request/evidence terms."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import re
from typing import Any


MONEY_KINDS = {"price_usd", "fee_usd", "unit_value_usd", "incentive_cost_usd", "block_price_usd", "test_price_usd"}
INTEGER_KINDS = {"minimum_outcomes", "max_blocks", "capacity_units", "arm_units", "delivery_days", "reporting_days"}
DATE_KINDS = {"effective_date", "deadline", "test_date"}
TEXT_KINDS = {"creative_restriction", "eligibility_restriction", "test_constraint"}
FIXED_OPTION_KIND = "fixed_booking_option"
TEST_SLOT_KIND = "test_slot_option"
TEST_BUDGET_KIND = "test_budget_requirement"
SINGLE_RESERVATION_KIND = "single_reservation_only"
ALLOWED_KINDS = MONEY_KINDS | INTEGER_KINDS | DATE_KINDS | TEXT_KINDS | {FIXED_OPTION_KIND, TEST_SLOT_KIND, TEST_BUDGET_KIND, SINGLE_RESERVATION_KIND}
TEST_BUDGET_CUE = re.compile(
    r"\b(?:at\s+least|minimum(?:\s+of)?)\b.{0,100}\bper\s+arm\b|"
    r"\b(?:per\s+arm|each\s+arm)\b.{0,100}\$\s*\d|"
    r"\b(?:one[- ]time|setup)\s+(?:setup\s+)?fee\b",
    re.IGNORECASE | re.DOTALL,
)
EXPLICIT_EXCLUSION_CUE = re.compile(
    r"\b(?:do\s+not|don't|must\s+not|cannot|can't|not\s+(?:eligible|approved|serviceable|supported|permitted|allowed|funded)|"
    r"ineligible|prohibited|exclude(?:d)?|no\s+funding|outside\s+(?:the\s+)?(?:serviceable|eligible|approved|target|coverage)\s+"
    r"(?:area|region|market|scope)s?)\b",
    re.IGNORECASE,
)


def requires_test_budget_requirement(question: str) -> bool:
    """Whether the request text states a per-arm minimum or test setup fee."""
    return bool(TEST_BUDGET_CUE.search(str(question or "")))


def _number_is_cited(source_text: str, value: Any) -> bool:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return False
    if not number.is_finite():
        return False
    token = re.escape(format(number.normalize(), "f"))
    if re.search(rf"(?<!\d){token}(?:\.0+)?(?!\d)", source_text):
        return True
    small_numbers = {0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
                     6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven",
                     12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
                     17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty"}
    word = small_numbers.get(int(number), "") if number == number.to_integral_value() else ""
    return bool(word and word in source_text.lower())


def _market_is_cited(market_value: str, source_text: str) -> bool:
    aliases = [item.strip().lower() for item in re.split(r"[|,]", market_value) if item.strip()]
    return not aliases or any(alias in source_text.lower() for alias in aliases)


def validate_question_terms(
    terms: Any,
    *,
    sources: dict[str, str],
    known_ad_ids: set[str],
    known_scope_ids: set[str],
    as_of: str,
    decision_deadline: str,
    known_scope_markets: dict[str, str] | None = None,
    request_source_id: str | None = None,
    applicable_limit_ids: set[str] | None = None,
    applicable_limit_links: dict[str, tuple[str, str]] | None = None,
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
                unit = str(term.get("unit", "USD")).strip()
                if unit.upper() != "USD":
                    # Some model responses use the denominator (for example,
                    # "qualifying_unit" or "block") in this field. Normalize
                    # it to USD only when the exact cited text proves both the
                    # dollar currency and this amount. Explicit other currencies
                    # remain invalid even if a dollar sign appears elsewhere.
                    currency_code = re.fullmatch(r"[A-Za-z]{3}", unit)
                    has_usd_marker = bool(re.search(r"\$|\bUSD\b", str(source_text or ""), re.I))
                    amount_is_cited = _number_is_cited(str(source_text or ""), value)
                    if currency_code or not has_usd_marker or not amount_is_cited:
                        issues.append("money term must use USD or cite a matching dollar-denominated amount")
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
                scope_id = term.get("scope_id")
                if ad_id is not None and (not isinstance(ad_id, str) or ad_id not in known_ad_ids):
                    issues.append("restriction ad_id must identify a known ad")
                if scope_id is not None and (not isinstance(scope_id, str) or scope_id not in known_scope_ids):
                    issues.append("restriction scope_id must identify a known scope")
                if effect == "exclude":
                    if ad_id is None and scope_id is None:
                        issues.append("an exclusion must link to a specific ad or scope; blanket exclusions are not allowed")
                    if not isinstance(source_text, str) or not EXPLICIT_EXCLUSION_CUE.search(source_text):
                        issues.append("exclusion requires explicit prohibitive or ineligibility language in its exact source quote")
                    if isinstance(source_id, str) and source_id in (applicable_limit_links or {}):
                        expected_link = (applicable_limit_links or {})[source_id]
                        if (ad_id, scope_id) != expected_link:
                            issues.append("an ad-limit exclusion must link to the ad and scope of its cited limit record")
        elif kind == FIXED_OPTION_KIND:
            question = sources.get(str(source_id), "")
            value = term.get("value")
            if source_id not in sources or not isinstance(value, dict):
                issues.append("fixed booking option must be a structured object from available evidence")
            if request_source_id is not None and source_id != request_source_id:
                issues.append("fixed booking option must cite the request source ID")
            if source_id not in sources or not re.search(r"\bfixed\b", question, re.I) or not re.search(r"\b(?:cannot|can't|may not)\s+be\s+prorat", question, re.I):
                issues.append("request does not explicitly define fixed non-proratable booking alternatives")
            if isinstance(value, dict):
                label = value.get("label")
                allocations = value.get("allocations")
                if not isinstance(label, str) or not label.strip() or (isinstance(source_text, str) and label not in source_text):
                    issues.append("option label must be supported by its exact source text")
                if not isinstance(allocations, list) or not 1 <= len(allocations) <= 8:
                    issues.append("fixed option must contain one through eight placements")
                    allocations = []
                clean_allocations = []
                for placement in allocations:
                    if not isinstance(placement, dict):
                        issues.append("fixed option placement must be an object")
                        continue
                    ad = placement.get("ad_id")
                    scope = placement.get("scope_id")
                    market = (known_scope_markets or {}).get(str(scope), "")
                    allocation_source = placement.get("allocation_source_text")
                    secondary_source = placement.get("secondary_source_text")
                    request_source = sources.get(str(source_id), "")
                    if not isinstance(allocation_source, str) or allocation_source not in request_source:
                        issues.append("allocation_source_text must be an exact substring of the request")
                    if not isinstance(secondary_source, str) or secondary_source not in request_source:
                        issues.append("secondary_source_text must be an exact substring of the request")
                    if not isinstance(ad, str) or ad not in known_ad_ids or ad not in str(allocation_source or ""):
                        issues.append("fixed option ad ID must be known and cited in allocation source text")
                    if not isinstance(scope, str) or scope not in known_scope_ids or not market or not _market_is_cited(market, str(allocation_source or "")) or not _market_is_cited(market, str(secondary_source or "")):
                        issues.append("fixed option scope market must be cited in allocation and secondary source text")
                    try:
                        spend = Decimal(str(placement.get("spend_usd")))
                        if not spend.is_finite() or spend <= 0:
                            raise InvalidOperation
                    except (InvalidOperation, TypeError, ValueError):
                        spend = Decimal("-1")
                        issues.append("fixed option spend must be positive finite USD")
                    counts = {}
                    for key in ("primary_outcomes", "secondary_numerator", "secondary_denominator"):
                        raw = placement.get(key)
                        try:
                            count = Decimal(str(raw))
                            if isinstance(raw, bool) or not count.is_finite() or count < 0 or count != count.to_integral_value():
                                raise InvalidOperation
                            counts[key] = int(count)
                        except (InvalidOperation, TypeError, ValueError):
                            counts[key] = -1
                            issues.append(f"{key} must be a non-negative integer")
                    if counts.get("secondary_denominator", 0) <= 0:
                        issues.append("fixed option requires a positive secondary denominator")
                    if not _number_is_cited(str(allocation_source or ""), spend) or not _number_is_cited(str(allocation_source or ""), counts.get("primary_outcomes", -1)):
                        issues.append("fixed option spend/outcome values are not present in allocation source text")
                    if not _number_is_cited(str(secondary_source or ""), counts.get("secondary_numerator", -1)) or not _number_is_cited(str(secondary_source or ""), counts.get("secondary_denominator", -1)):
                        issues.append("fixed option secondary counts are not present in secondary source text")
                    clean_allocations.append({"ad_id": ad, "scope_id": scope,
                                              "spend_usd": str(spend), **counts,
                                              "allocation_source_text": allocation_source,
                                              "secondary_source_text": secondary_source})
                normalized["value"] = {"label": label, "allocations": clean_allocations}
        elif kind == TEST_SLOT_KIND:
            value = term.get("value")
            if not isinstance(value, dict):
                issues.append("test slot option must be a structured object")
            else:
                fields = ("label", "ad_id", "scope_id", "price_usd", "minimum_per_arm",
                          "capacity_per_arm", "delivery_per_arm_per_day", "start_date", "review_days")
                clean = {key: value.get(key) for key in fields}
                if not isinstance(clean["label"], str) or not clean["label"].strip() or clean["label"] not in str(source_text or ""):
                    issues.append("test slot label must appear in quoted source text")
                if source_id == request_source_id:
                    source_kind = "request"
                elif applicable_limit_ids is not None and source_id in applicable_limit_ids:
                    source_kind = "current_ad_limit"
                else:
                    source_kind = "invalid"
                    issues.append("test slot must cite the request or a currently applicable ad-limit record")
                ad = clean["ad_id"]
                scope = clean["scope_id"]
                if ad not in known_ad_ids or (source_kind == "request" and ad not in str(source_text or "")):
                    issues.append("test slot ad ID must be known and appear in quoted source text")
                if scope not in known_scope_ids:
                    issues.append("test slot scope ID is not present in this case")
                elif source_kind == "current_ad_limit" and (applicable_limit_links or {}).get(str(source_id)) != (ad, scope):
                    issues.append("test slot ad/scope must match its cited current ad-limit record")
                else:
                    market = (known_scope_markets or {}).get(str(scope), "")
                    if market and not _market_is_cited(market, str(source_text or "")):
                        issues.append("test slot market must appear in quoted source text")
                numeric_fields = ("price_usd", "minimum_per_arm", "capacity_per_arm",
                                  "delivery_per_arm_per_day", "review_days")
                cited_record = sources.get(str(source_id), "")
                for field in numeric_fields:
                    raw = clean[field]
                    try:
                        number = Decimal(str(raw))
                        if isinstance(raw, bool) or not number.is_finite() or number < 0:
                            raise InvalidOperation
                        is_money = field == "price_usd"
                        if is_money and number <= 0:
                            raise InvalidOperation
                        if not is_money and number != number.to_integral_value():
                            raise InvalidOperation
                        clean[field] = str(number) if is_money else int(number)
                        support_text = cited_record if field == "review_days" else str(source_text or "")
                        if not _number_is_cited(support_text, number):
                            issues.append(f"test slot {field} is not supported by quoted source text")
                    except (InvalidOperation, TypeError, ValueError):
                        issues.append(f"test slot {field} has an invalid value")
                try:
                    start = date.fromisoformat(str(clean["start_date"]))
                    if start < as_of_date:
                        issues.append("test slot start date precedes the decision cutoff")
                    month_name = start.strftime("%B")
                    if not re.search(rf"\b{month_name}\s+{start.day}(?:st|nd|rd|th)?\b", cited_record, re.I):
                        if not re.search(rf"\b{start.isoformat()}\b", cited_record):
                            issues.append("test slot start date is not supported by quoted source text")
                    clean["start_date"] = start.isoformat()
                except (TypeError, ValueError):
                    issues.append("test slot start_date must be ISO YYYY-MM-DD")
                if not clean.get("minimum_per_arm") or not clean.get("capacity_per_arm") or not clean.get("delivery_per_arm_per_day"):
                    issues.append("test slot minimum, capacity, and delivery rate must be positive")
                if clean.get("capacity_per_arm", 0) < clean.get("minimum_per_arm", 0):
                    # Keep this as a valid but infeasible option; Python reports the reason.
                    pass
                normalized["value"] = clean
        elif kind == TEST_BUDGET_KIND:
            value = term.get("value")
            if source_id != request_source_id or not isinstance(value, dict):
                issues.append("test budget requirement must be a structured request-sourced object")
            else:
                clean = {}
                for field in ("media_per_arm_usd", "setup_fee_usd"):
                    raw = value.get(field, 0)
                    try:
                        amount = Decimal(str(raw))
                        if not amount.is_finite() or amount < 0:
                            raise InvalidOperation
                        if amount > 0 and not _number_is_cited(str(source_text or ""), amount):
                            issues.append(f"test budget {field} is not supported by its exact source text")
                        clean[field] = str(amount)
                    except (InvalidOperation, TypeError, ValueError):
                        issues.append(f"test budget {field} must be non-negative finite USD")
                if not any(clean.values()):
                    issues.append("test budget requirement must set a positive media or setup amount")
                normalized["value"] = clean
        elif kind == SINGLE_RESERVATION_KIND:
            if source_id != request_source_id or term.get("value") is not True:
                issues.append("single-reservation requirement must be true and cite the request")
            question = sources.get(str(source_id), "")
            if not isinstance(source_text, str) or not re.search(r"\b(?:at most one|one complete|full-budget alternatives|full budget alternatives|choose one)\b", question, re.I):
                issues.append("request does not explicitly require one reservation alternative")
            normalized["value"] = True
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
