"""Deterministic evidence-to-allocation decision construction."""

from __future__ import annotations

import re
from datetime import date, timedelta
from math import ceil
from collections import defaultdict
from decimal import Decimal, ROUND_DOWN
from typing import Any

from .allocator import Allocation, AllocationResult, Candidate, _rank_key, allocate, meets_limit, money
from .metrics import aggregate_metrics
from .terms import requires_test_budget_requirement


NONCURRENT_REASON = re.compile(r"\b(superseded|replaced|rescinded|cancelled|canceled|expired|future window|next window|not current|no longer applies)\b", re.I)
UNTIL_DATE = re.compile(r"\b(?:until|through|expires? on)\s+(\d{4}-\d{2}-\d{2})\b", re.I)


def _ad_mentions(sentence: str, candidates: list[Candidate]) -> set[str]:
    mentions = set()
    for candidate in candidates:
        variants = {candidate.ad_id, candidate.ad_id.replace("_", " "), candidate.ad_id.replace("_", "-")}
        if any(re.search(rf"(?<![\w]){re.escape(variant)}(?![\w])", sentence, re.I) for variant in variants):
            mentions.add(candidate.ad_id)
    return mentions


def _normalize_ad_id(value: str) -> str:
    return re.sub(r"^ad[_ -]?(\d+)$", r"ad_\1", value, flags=re.I).lower()


def _explicit_allocation_claim_conflicts(rationale: str, candidates: list[Candidate],
                                        allocations: list[dict[str, Any]] | None) -> bool:
    """Catch direct or comparative recommendations that name an unfunded placement."""
    if not rationale:
        return False
    known_pairs = {(candidate.ad_id, candidate.scope_id) for candidate in candidates}
    funded_pairs = {
        (str(row.get("ad_variant_id")), str((row.get("scope") or {}).get("scope_id")))
        for row in (allocations or []) if Decimal(str(row.get("allocation_usd", 0))) > 0
    }
    ad_pattern = re.compile(r"\b(ad[_ -]?\d+)\b", re.I)
    scope_pattern = re.compile(r"\b(scope_\d+)\b", re.I)
    action_pattern = re.compile(
        r"\b(fund(?:s|ed|ing)?|allocat(?:e|es|ed|ing)|select(?:s|ed|ing)?|"
        r"choos(?:e|es|en|ing)|recommend(?:s|ed|ing)?|prioriti[sz](?:e|es|ed|ing)|"
        r"invest(?:s|ed|ing)?|scale(?:s|d|ing)?|deploy(?:s|ed|ing)?|renew(?:s|ed|ing)?|run(?:s|ning)?)\b", re.I)
    comparative_endorsement = re.compile(
        r"\b(features?|matches?|uses the required|requires? the .{0,20}creative|"
        r"approved .{0,20}creative|fits? the .{0,20}placement)\b", re.I)
    negation = re.compile(r"\b(?:not|never|no|avoid|exclude|reject|without|don't|doesn't)\b", re.I)

    if not allocations:
        # A direct funding/selection claim contradicts an all-unallocated plan,
        # even when every placement was excluded and there are no candidates.
        for sentence in re.split(r"(?<=[.!?])\s+", rationale):
            ads = list(ad_pattern.finditer(sentence))
            if not ads:
                continue
            if any(negation.search(sentence[max(0, ad.start() - 50):ad.start()]) for ad in ads):
                continue
            actions = list(action_pattern.finditer(sentence))
            if any(any(action.end() <= ad.start() for ad in ads)
                   and not negation.search(sentence[max(0, action.start() - 35):action.start()])
                   for action in actions):
                return True
            if re.search(r"\b(?:should|must|would|ought to)\s+(?:lead|win|be funded|be selected|receive spend)\b|"
                         r"\b(?:is|was|will be|has been)\s+(?:selected|funded|chosen|allocated|preferred)\b|"
                         r"\b(?:is|was|will be)\s+recommended for funding\b", sentence, re.I):
                if not negation.search(sentence):
                    return True
        return False
    if not candidates:
        return False

    def scoped_pair(ad_value: str, sentence: str, ad_start: int) -> tuple[str, str] | None:
        ad_id = _normalize_ad_id(ad_value)
        scopes = list(scope_pattern.finditer(sentence))
        scoped = [(abs(scope.start() - ad_start), scope.group(1)) for scope in scopes
                  if (ad_id, scope.group(1)) in known_pairs]
        if scoped:
            return ad_id, min(scoped)[1]
        options = [pair for pair in known_pairs if pair[0] == ad_id]
        return options[0] if len(options) == 1 else None

    for sentence in re.split(r"(?<=[.!?])\s+", rationale):
        ads = list(ad_pattern.finditer(sentence))
        if not ads:
            continue
        # A recommendation to run a test does not claim that the test ad should
        # receive rollout spend.
        is_test_recommendation = bool(re.search(r"\b(?:test|experiment|pilot)\b", sentence, re.I))
        for action in action_pattern.finditer(sentence):
            if is_test_recommendation and action.group(1).lower().startswith("recommend"):
                continue
            prefix = sentence[max(0, action.start() - 35):action.start()]
            if negation.search(prefix):
                continue
            target = next((ad for ad in ads if ad.start() >= action.end()), None)
            if target is None:
                continue
            pair = scoped_pair(target.group(1), sentence, target.start())
            if pair is not None and pair in known_pairs and pair not in funded_pairs:
                return True
        for index, ad in enumerate(ads):
            pair = scoped_pair(ad.group(1), sentence, ad.start())
            if pair is None or pair not in known_pairs or pair in funded_pairs:
                continue
            following = sentence[ad.end():ads[index + 1].start() if index + 1 < len(ads) else len(sentence)]
            reverse_action = re.search(
                r"\b(?:(?:is|was|will be|has been|should be)\s+)?(?:selected|funded|chosen|allocated|preferred)\b|"
                r"\b(?:should|must|would|ought to)\s+(?:lead|win|be funded|be selected|receive spend)\b|"
                r"\b(?:is|was|will be)\s+recommended for funding\b", following, re.I)
            if (not is_test_recommendation and not negation.search(following) and reverse_action):
                return True

        # Comparative text can explicitly prefer a secondary/creative benefit
        # even when that ad was not funded. Scope matching keeps the check local.
        if re.search(r"\bbetween\b", sentence, re.I) and len(ads) >= 2:
            for index, ad in enumerate(ads):
                pair = scoped_pair(ad.group(1), sentence, ad.start())
                if pair is None or pair not in known_pairs or pair in funded_pairs:
                    continue
                following = sentence[ad.end():ads[index + 1].start() if index + 1 < len(ads) else len(sentence)]
                if not comparative_endorsement.search(following) or not re.search(r"\b(?:creative|copy|placement|approval|requirement)\b", following, re.I):
                    continue
                if any((_normalize_ad_id(other.group(1)), pair[1]) in funded_pairs for other in ads if other is not ad):
                    return True
    return False


def _primary_metric_claim_conflicts(rationale: str, candidates: list[Candidate], objective: str,
                                   allocations: list[dict[str, Any]] | None = None) -> bool:
    """Catch explicit, ad-specific primary-metric comparisons that oppose allocator ranking."""
    if _explicit_allocation_claim_conflicts(rationale, candidates, allocations):
        return True
    objective_terms = {
        "net_value": re.compile(r"\b(net\s+value|net\s+contribution|contribution|per\s+(?:qualifying\s+)?unit)\b", re.I),
        "cost_per_outcome": re.compile(r"\b(cost\s+per\s+(?:outcome|conversion)|cost|efficient(?:ly|cy)|outperform(?:s|ed|ing)?)\b", re.I),
        "max_confirmed_outcomes": re.compile(r"\b(outcomes?|conversions?|downloads?|orders?)\b", re.I),
    }
    high_is_good = objective in {"net_value", "max_confirmed_outcomes"}
    favorable = (re.compile(r"\b(stronger|higher|greater|better|more|best|highest|most)\b", re.I)
                 if high_is_good else re.compile(r"\b(lower|less|better|best|lowest|least)\b", re.I))
    unfavorable = (re.compile(r"\b(weaker|lower|less|worse|smallest|least)\b", re.I)
                   if high_is_good else re.compile(r"\b(higher|more|worse|worst|highest|most)\b", re.I))
    if objective == "net_value":
        favorable = re.compile(r"\b(stronger|higher|greater|better|more|best|highest|most|led|leads|outperform(?:s|ed|ing)?)\b", re.I)
    elif objective == "cost_per_outcome":
        favorable = re.compile(r"\b(lower|less|better|best|lowest|least|led|leads|outperform(?:s|ed|ing)?)\b", re.I)
    metric = objective_terms.get(objective)
    if not metric:
        return False

    best_by_scope: dict[str, str] = {}
    best_rank_by_scope: dict[str, tuple[Any, ...]] = {}
    for candidate in candidates:
        rank = _rank_key(candidate, objective)
        if rank is not None and (candidate.scope_id not in best_rank_by_scope or rank < best_rank_by_scope[candidate.scope_id]):
            best_by_scope[candidate.scope_id] = candidate.ad_id
            best_rank_by_scope[candidate.scope_id] = rank

    for sentence in re.split(r"(?<=[.!?])\s+", rationale):
        mentions = list(re.finditer(r"\b(ad[_ -]?\d+)\b", sentence, re.I))
        candidate_mentions = []
        for mention in mentions:
            ad_id = _normalize_ad_id(mention.group(1))
            if (any(candidate.ad_id.lower() == ad_id for candidate in candidates)
                    and not (candidate_mentions and _normalize_ad_id(candidate_mentions[-1].group(1)) == ad_id
                             and mention.start() - candidate_mentions[-1].end() < 40)):
                candidate_mentions.append(mention)
        if not candidate_mentions:
            continue
        if (objective == "net_value" and re.search(r"\bper\s+(?:qualifying\s+)?unit\b", sentence, re.I)
                and not re.search(r"\b(?:total|overall|estimated)\s+net\s+(?:value|contribution)\b[^.!?]{0,80}\$", sentence, re.I)):
            return True
        if not metric.search(sentence):
            continue

        def conflicts_with_rank(ad_id: str, mention: re.Match[str], *, favorable_claim: bool) -> bool:
            scopes = {row.scope_id for row in candidates if row.ad_id.lower() == ad_id.lower()
                      and row.scope_id in best_by_scope}
            scope_mentions = list(re.finditer(r"\b(scope_\d+)\b", sentence, re.I))
            local_scopes = [(abs(scope.start() - mention.start()), scope.group(1)) for scope in scope_mentions
                            if any(row.ad_id.lower() == ad_id.lower() and row.scope_id == scope.group(1)
                                   for row in candidates)]
            if local_scopes:
                scopes = {min(local_scopes)[1]}
            if favorable_claim:
                return bool(scopes) and all(best_by_scope[scope_id].lower() != ad_id.lower() for scope_id in scopes)
            return bool(scopes) and any(best_by_scope[scope_id].lower() == ad_id.lower() for scope_id in scopes)

        if objective == "net_value":
            sign_words = re.search(r"\b(positive|negative)\b", sentence, re.I)
            if sign_words:
                for mention in candidate_mentions:
                    ad_id = _normalize_ad_id(mention.group(1))
                    expected_positive = next((row.net_contribution_per_dollar > 0
                                              for row in candidates if row.ad_id.lower() == ad_id.lower() and row.net_contribution_per_dollar is not None), None)
                    if expected_positive is not None and (sign_words.group(1).lower() == "positive") != expected_positive:
                        return True
        if len(candidate_mentions) == 1:
            mention = candidate_mentions[0]
            ad_id = _normalize_ad_id(mention.group(1))
            positive_claim = bool(favorable.search(sentence))
            negative_claim = bool(unfavorable.search(sentence))
            funded_pairs = {
                (str(row.get("ad_variant_id", "")).lower(), str((row.get("scope") or {}).get("scope_id", "")))
                for row in (allocations or []) if Decimal(str(row.get("allocation_usd", 0))) > 0
            }
            if positive_claim and not negative_claim and funded_pairs:
                candidate_scopes = {row.scope_id for row in candidates if row.ad_id.lower() == ad_id}
                if any((ad_id, scope_id) not in funded_pairs
                       and any(funded_scope == scope_id and funded_ad != ad_id
                               for funded_ad, funded_scope in funded_pairs)
                       for scope_id in candidate_scopes):
                    # Even when the praised ad is objectively best, endorsing it
                    # without funding it conflicts with a plan that funds another
                    # option in the same scope. Comparisons may be shown in the
                    # comparison field instead of leaving a mismatched rationale.
                    return True
            if positive_claim != negative_claim and conflicts_with_rank(ad_id, mention, favorable_claim=positive_claim):
                return True
            continue

        # Treat the subject of an explicit "A outperforms B" comparison as the
        # winner; clauses after B often continue describing A's result.
        explicit_winner = False
        for index, mention in enumerate(candidate_mentions[:-1]):
            following = sentence[mention.end():candidate_mentions[index + 1].start()]
            if re.search(r"\boutperform(?:s|ed|ing)?\b", following, re.I):
                explicit_winner = True
                if conflicts_with_rank(_normalize_ad_id(mention.group(1)), mention, favorable_claim=True):
                    return True
        if explicit_winner:
            continue

        for index, mention in enumerate(candidate_mentions[:-1]):
            following = sentence[mention.end():candidate_mentions[index + 1].start()]
            comparison = re.search(r"\b(?:higher|greater|better|more|lower|less|stronger|weaker|best|least|lowest|highest)\b", following, re.I)
            if comparison and re.search(r"\b(?:than|compared\s+to|versus|vs\.?|net|cost|contribution|outcome|conversion|order|download)\b", following, re.I):
                if conflicts_with_rank(_normalize_ad_id(mention.group(1)), mention, favorable_claim=True):
                    return True

        # The objective is total net value, not value per unit. When the rationale
        # compares signed per-unit dollars, check whether that emphasis names a
        # different winner than the computed total net-value ranking.
        if (objective == "net_value" and re.search(r"\bper\s+(?:qualifying\s+)?unit\b", sentence, re.I)
                and re.search(r"\b(?:compared\s+to|versus|vs\.?|while)\b", sentence, re.I)):
            amounts = list(re.finditer(r"\$\s*([0-9][0-9,]*(?:\.\d+)?)", sentence))
            if len(amounts) >= 2:
                def closest_amount(ad_start: int) -> Decimal | None:
                    nearby = sorted(amounts, key=lambda amount: abs(amount.start() - ad_start))
                    try:
                        return Decimal(nearby[0].group(1).replace(",", ""))
                    except Exception:
                        return None
                values = [(mention, closest_amount(mention.start())) for mention in candidate_mentions]
                for mention, own_amount in values:
                    others = [value for other, value in values if other is not mention and value is not None]
                    if own_amount is not None and others and own_amount > max(others):
                        if conflicts_with_rank(_normalize_ad_id(mention.group(1)), mention, favorable_claim=True):
                            return True
    return False


def _computed_primary_metric_rationale(request: dict[str, Any], allocations: list[dict[str, Any]],
                                       candidates: list[Candidate], leftover: Decimal) -> str:
    candidate_by_pair = {(row.ad_id, row.scope_id): row for row in candidates}
    statements = []
    for allocation in allocations:
        ad_id = allocation["ad_variant_id"]
        scope_id = allocation["scope"]["scope_id"]
        candidate = candidate_by_pair.get((ad_id, scope_id))
        spend = Decimal(str(allocation["allocation_usd"]))
        if candidate is None:
            statements.append(f"Fund {ad_id} in {scope_id} for ${spend:.2f} under the supported {request['objective']} ranking.")
            continue
        secondary = (f" Its {request['secondary_metric']} is {Decimal(str(candidate.secondary_value)):.2f}%, "
                     f"within the {request['secondary_limit_pct']}% limit."
                     if candidate.secondary_value is not None else "")
        if request["objective"] == "net_value" and candidate.net_contribution_per_dollar is not None:
            primary = f"estimated net contribution is ${(candidate.net_contribution_per_dollar * spend):.2f}"
        elif request["objective"] == "cost_per_outcome":
            rate = (money(candidate.block_usd) / Decimal(candidate.projected_outcomes)
                    if candidate.block_usd is not None and candidate.projected_outcomes
                    else candidate.cost_per_outcome)
            primary = f"estimated cost per outcome is ${rate:.2f}" if rate is not None else "ranks best on supported cost evidence"
        else:
            if candidate.block_usd is not None:
                outcomes = candidate.projected_outcomes
            else:
                history_spend = money(candidate.spend_usd)
                outcomes = (int((Decimal(candidate.qualifying_outcomes) * spend / history_spend).to_integral_value(rounding=ROUND_DOWN))
                            if candidate.qualifying_outcomes is not None and history_spend else None)
            primary = f"projects {outcomes} qualifying outcomes" if outcomes is not None else "ranks best on supported outcome evidence"
        statements.append(f"Fund {ad_id} in {scope_id} for ${spend:.2f}: {primary}.{secondary}")
    if not statements:
        return (f"No allocation is supported by the available evidence, objective, limits, and caps; "
                f"keep ${money(request['budget_usd']):.2f} unallocated.")
    if leftover > 0:
        statements.append(f"Keep ${leftover:.2f} unallocated where the evidenced limits do not support more spend.")
    return " ".join(statements)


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


def _single_reservation(terms: list[dict[str, Any]]) -> bool:
    return any(term.get("kind") == "single_reservation_only" and term.get("value") is True for term in terms)


def _is_explicit_render_clearance(term: dict[str, Any]) -> bool:
    """A linked note for the only cleared render narrows a same-record creative exclusion."""
    if (term.get("kind") != "creative_restriction" or term.get("effect") != "note"
            or not term.get("source_id") or not term.get("ad_id") or not term.get("scope_id")):
        return False
    source_text = str(term.get("source_text") or "")
    return bool(re.search(r"\bonly\b.{0,80}\b(?:cleared|approved|permitted)\s+render\b", source_text, re.I))


def _assignment_audit_limitations(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    """Find A/B comparisons whose audit flags repeat participants and an unsigned cross-list key."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence.get("ab_tests", []):
        comparison_id = row.get("comparison_id")
        if comparison_id:
            grouped[str(comparison_id)].append(row)
    limitations = []
    for comparison_id, rows in grouped.items():
        methods = [str(row.get("assignment_method") or "") for row in rows]
        repeat_participants = any(re.search(r"\brepeat\s+(?:shoppers|customers|participants|users)\b", text, re.I)
                                  for text in methods)
        unsigned_cross_list_key = any(
            re.search(r"\bno\b.{0,100}\b(?:cross[- ]list|shopper|receipt|customer)[-\w ]{0,60}\b(?:signed\s+off|approved|verified|matched)\b", text, re.I)
            for text in methods
        )
        if not (repeat_participants and unsigned_cross_list_key):
            continue
        changed_elements = [str(row.get("changed_element") or "") for row in rows]
        changed_caption = any(re.search(r"\bcaption\b.{0,100}\b(?:adds?|changes?|new)\b|\b(?:adds?|changes?)\b.{0,100}\bcaption\b", text, re.I)
                              for text in changed_elements)
        source_text = " ".join(dict.fromkeys(text.strip() for text in methods if text.strip()))
        limitations.append({
            "comparison_id": comparison_id,
            "changed_element": "caption line" if changed_caption else "changed creative element",
            "finding": "The assignment audit records repeat participants and no signed or verified cross-list receipt/shopper key; the effect of the changed element cannot be isolated.",
            "clean_test": "For a clean comparison, randomize eligible participants into mutually exclusive control and treatment arms, verify one shared receipt/shopper key across lists, and hold the other creative and placement variables fixed.",
            "source_ids": [comparison_id],
            "source_text": source_text[:1000],
        })
    return limitations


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
    budget_terms = [term for term in terms if term.get("kind") == "test_budget_requirement"]
    for term in budget_terms:
        value = term["value"]
        per_arm = Decimal(str(value["media_per_arm_usd"]))
        setup_fee = Decimal(str(value["setup_fee_usd"]))
        minimum = per_arm * 2 + setup_fee
        affordable = minimum <= remaining_budget
        row = {"kind": "test_budget_feasibility", "minimum_required_usd": f"{minimum:.2f}",
               "remaining_budget_usd": f"{remaining_budget:.2f}", "media_per_arm_usd": f"{per_arm:.2f}",
               "setup_fee_usd": f"{setup_fee:.2f}", "shortfall_usd": f"{max(Decimal('0'), minimum - remaining_budget):.2f}",
               "source_ids": [term["source_id"]], "feasible": affordable, "selected": False}
        rows.append(row)
        if not affordable:
            warnings.append(f"Minimum test requirement is ${minimum:.2f}, above the ${remaining_budget:.2f} rollout remainder; test is not funded.")
    if requires_test_budget_requirement(str(request.get("question", ""))) and not budget_terms:
        rows.append({"kind": "test_budget_feasibility", "feasible": False, "selected": False,
                     "reason": "The request states a per-arm minimum or setup fee, but no source-validated test budget term was extracted.",
                     "remaining_budget_usd": f"{remaining_budget:.2f}", "source_ids": [request["case_id"]]})
        warnings.append("The request states a test budget minimum, but no source-validated test_budget_requirement is available; test feasibility is unverified.")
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
    requested = bool(re.search(r"\b(?:test slot|slot quote|approved slot|test inventory|trial slot|recommend (?:an? )?(?:a/b )?test|design (?:an? )?(?:a/b )?test|assess (?:an? )?(?:a/b )?test)\b", str(request.get("question", "")), re.I))
    if requested and not options and not budget_terms:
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
    assignment_audit_flags = _assignment_audit_limitations(evidence)
    render_conditions = [term for term in valid_terms if _is_explicit_render_clearance(term)]
    render_condition_links = {
        (term.get("source_id"), term.get("ad_id"), term.get("scope_id"))
        for term in render_conditions
        if term.get("source_id") and term.get("ad_id") and term.get("scope_id")
    }
    excluded_pairs: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    narrowed_exclusions: list[dict[str, Any]] = []
    for term in valid_terms:
        if term.get("kind") not in {"eligibility_restriction", "creative_restriction"} or term.get("effect") != "exclude":
            continue
        matches = [pair for pair in deliveries_by_pair
                   if (term.get("ad_id") is None or pair[0] == term["ad_id"])
                   and (term.get("scope_id") is None or pair[1] == term["scope_id"])]
        if not matches:
            warnings.append(f"Restriction from {term.get('source_id')} could not be linked to an evidenced placement; it was not applied.")
        for pair in matches:
            link = (term.get("source_id"), pair[0], pair[1])
            if link in render_condition_links:
                narrowed_exclusions.append({"source_id": term.get("source_id"), "ad_id": pair[0],
                                            "scope_id": pair[1], "restriction": term.get("source_text", "")})
                continue
            excluded_pairs[pair].append(term)
    all_limits: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for limit in evidence["ad_limits"]:
        all_limits[(limit["ad_id"], limit["scope_id"])].append(limit)

    for (ad_id, scope_id), deliveries in sorted(deliveries_by_pair.items()):
        ids = {item["delivery_id"] for item in deliveries}
        outcomes = [row for row in evidence["outcome_reports"] if row["delivery_id"] in ids]
        secondary = [row for row in evidence["secondary_reports"] if row["delivery_id"] in ids]
        limit, limit_warnings = select_applicable_limit(all_limits[(ad_id, scope_id)], as_of=request["as_of"])
        warnings.extend(f"{ad_id}@{scope_id}: {warning}" for warning in limit_warnings)
        limit_id = limit.get("limit_id") if limit else None
        unit_value_term = _term_for(valid_terms, kind="unit_value_usd", source_id=request["case_id"], ad_id=ad_id, scope_id=scope_id)
        if unit_value_term is None and limit_id:
            unit_value_term = _term_for(valid_terms, kind="unit_value_usd", source_id=limit_id, ad_id=ad_id, scope_id=scope_id)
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

        ad_cap = limit.get("max_spend_usd") if limit else None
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
        single_reservation = _single_reservation(terms)
        reason = str(limit.get("reason") or "") if limit else ""
        indivisible = bool(re.search(r"\b(?:indivisible|no partial placement|reservation only|full block|full booking|full \$[0-9,.]+ booking)\b", reason, re.I))
        block_usd = block_term["value"] if block_term else None
        if single_reservation and limit_id and ad_cap is not None and block_usd is None and request.get("budget_usd") and re.search(r"\bfull[- ]budget alternatives?\b", request.get("question", ""), re.I):
            block_usd = request["budget_usd"]
        if single_reservation and indivisible and block_usd is None and ad_cap is not None:
            block_usd = ad_cap
        if single_reservation and block_usd is None:
            warnings.append(f"{ad_id}@{scope_id}: excluded from single-reservation ranking because no current signed complete-block amount supports it.")
            continue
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
            block_usd=block_usd,
            max_blocks=1 if single_reservation else (max_blocks_term["value"] if max_blocks_term else None),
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
            max_options=1 if _single_reservation(valid_terms) else None,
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
    for flag in assignment_audit_flags:
        refs[flag["comparison_id"]] = f"Assignment audit limitation: {flag['source_text']}"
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

    model_rationale = getattr(agent_result, "rationale", "") if agent_result else ""
    rationale = model_rationale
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
    if _single_reservation(valid_terms):
        selected = next((item for item in allocations), None)
        projected = None
        chosen_candidate = next((candidate for candidate in candidates if selected and candidate.ad_id == selected["ad_variant_id"]
                                 and candidate.scope_id == selected["scope"]["scope_id"]), None)
        if chosen_candidate:
            projected = chosen_candidate.projected_outcomes
        if selected:
            amount = Decimal(str(selected["allocation_usd"]))
            net = chosen_candidate.net_contribution_per_dollar * amount if chosen_candidate and chosen_candidate.net_contribution_per_dollar is not None else None
            rationale = (f"Selected one complete reservation: {selected['ad_variant_id']} in {selected['scope']['scope_id']} for ${amount:.2f}"
                         + (f", projecting {projected} qualifying outcomes from historical spend and outcomes" if projected is not None else "")
                         + (f", with estimated net contribution ${net:.2f}" if net is not None else "")
                         + f". ${allocation.unallocated_budget_usd:.2f} remains unallocated; no partial block or second reservation is funded.")
        else:
            rationale = f"No complete reservation passes the supported outcome, secondary-metric, price, and cap checks. ${allocation.unallocated_budget_usd:.2f} remains unallocated."
        reservation_comparison = {"kind": "single_reservation_decision", "selected_ad_id": selected["ad_variant_id"] if selected else None,
                                  "selected_scope_id": selected["scope"]["scope_id"] if selected else None,
                                  "selected_amount_usd": selected["allocation_usd"] if selected else None,
                                  "projected_outcomes": projected, "historical_metric_source_ids": list(chosen_candidate.evidence_ids) if chosen_candidate else [],
                                  "remaining_budget_usd": f"{allocation.unallocated_budget_usd:.2f}",
                                  "one_reservation_only": True}
    else:
        reservation_comparison = None
    rationale_validation = None
    if _primary_metric_claim_conflicts(model_rationale, candidates, request["objective"], allocations):
        rationale = _computed_primary_metric_rationale(request, allocations, candidates, allocation.unallocated_budget_usd)
        rationale_validation = {
            "kind": "rationale_consistency",
            "status": "corrected",
            "reason": "The model's ad-specific primary-metric comparison conflicted with the computed candidate ranking; final wording was rebuilt from the computed plan.",
            "source_ids": sorted({request["case_id"], *(source for candidate in candidates for source in candidate.evidence_ids)}),
        }
        refs_json.append({"source_id": request["case_id"], "detail": rationale_validation["reason"]})
    creative = list(getattr(agent_result, "creative_recommendations", ())) if agent_result else []
    comparisons = list(getattr(agent_result, "comparisons", ())) if agent_result else []
    comparisons.extend(test_slots)
    for flag in assignment_audit_flags:
        comparisons.append({
            "kind": "assignment_audit_guard",
            "comparison_id": flag["comparison_id"],
            "changed_element": flag["changed_element"],
            "finding": flag["finding"],
            "clean_test": flag["clean_test"],
            "source_ids": flag["source_ids"],
        })
    for term in render_conditions:
        linked_restrictions = [item["restriction"] for item in narrowed_exclusions
                               if (item["source_id"], item["ad_id"], item["scope_id"])
                               == (term["source_id"], term["ad_id"], term["scope_id"])]
        comparisons.append({
            "kind": "creative_clearance_condition",
            "ad_id": term["ad_id"],
            "scope_id": term["scope_id"],
            "render": term["value"],
            "condition": term["source_text"],
            "source_ids": [term["source_id"]],
            "narrowed_restrictions": linked_restrictions,
            "status": "required",
        })
    if reservation_comparison:
        comparisons.append(reservation_comparison)
    if rationale_validation:
        comparisons.append(rationale_validation)
    delivery_by_id = {item["delivery_id"]: item for item in evidence.get("deliveries", [])}
    metric_by_pair = {(item.get("ad_variant_id"), (item.get("scope") or {}).get("scope_id")): item for item in metrics_rows}
    pending_treatments = []
    for experiment in evidence.get("ab_tests", []):
        if "treatment" not in str(experiment.get("changed_element", "")).lower():
            continue
        delivery = delivery_by_id.get(experiment.get("delivery_id"), {})
        pair = (delivery.get("ad_id"), delivery.get("scope_id"))
        metric = metric_by_pair.get(pair, {})
        secondary_metric = metric.get("secondary") or {}
        if secondary_metric.get("status") == "pending":
            pending_reports = [item for item in evidence.get("secondary_reports", [])
                               if item.get("delivery_id") == experiment.get("delivery_id")]
            report_ids = [item.get("report_id") for item in pending_reports]
            pending_treatments.append({"comparison_id": experiment.get("comparison_id"), "delivery_id": experiment.get("delivery_id"),
                                       "ad_id": pair[0], "scope_id": pair[1], "metric": secondary_metric.get("name"),
                                       "settles_on": secondary_metric.get("settles_on") or next((item.get("settles_on") for item in pending_reports if item.get("settles_on")), None),
                                       "source_ids": [experiment.get("comparison_id"), *report_ids]})
    if pending_treatments:
        blocked_ids = {item["ad_id"] for item in pending_treatments if item.get("ad_id")}
        for recommendation in creative:
            recommendation_ids = set(recommendation.get("source_ids", []))
            if recommendation_ids.intersection(blocked_ids | {item["comparison_id"] for item in pending_treatments}):
                recommendation["status"] = "hold_pending_secondary"
                recommendation["proposed_change"] = "Hold treatment deployment/edit until the cited secondary metric settles and passes the client limit."
        comparisons.append({"kind": "pending_metric_guard", "decision": "hold_treatment_edit",
                            "metric": pending_treatments[0]["metric"], "blocked_treatments": pending_treatments,
                            "source_ids": sorted({source for item in pending_treatments for source in item["source_ids"]})})
        existing_ref_ids = {item.get("source_id") for item in refs_json}
        for item in pending_treatments:
            for source_id in item["source_ids"]:
                if source_id and source_id not in existing_ref_ids:
                    refs_json.append({"source_id": source_id, "detail": "Pending treatment comparison or secondary metric; do not deploy the edit before settlement."})
                    existing_ref_ids.add(source_id)
        funded_control = next((item for item in allocations if item["ad_variant_id"] not in blocked_ids), None)
        rationale = (f"Do not apply the proposed treatment edit before the next flight: the treatment's {pending_treatments[0]['metric']} result is pending"
                     + (f" until {pending_treatments[0]['settles_on']}" if pending_treatments[0].get("settles_on") else "")
                     + (f". Keep the supported control allocation at ${funded_control['allocation_usd']:.2f}" if funded_control else ". No treatment spend is supported")
                     + f"; the client's {request['secondary_metric']} ceiling remains in force.")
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
        budget_comparison = next((item for item in test_slots if item.get("kind") == "test_budget_feasibility"), None)
        if budget_comparison and not budget_comparison["feasible"]:
            if budget_comparison.get("minimum_required_usd") is None:
                rationale = (f"A test budget constraint appears in the request, but its minimum could not be validated from an exact source quote. "
                             f"${allocation.unallocated_budget_usd:.2f} remains unallocated; no test is scheduled until the per-arm minimum and any setup fee are cited.")
            else:
                rationale = (f"The test requires at least ${budget_comparison['minimum_required_usd']}; only "
                             f"${budget_comparison['remaining_budget_usd']} remains after supported rollout allocations, leaving a "
                             f"${budget_comparison['shortfall_usd']} shortfall. No test is funded; the rollout remainder stays unallocated.")
        else:
            rationale = (f"No source-validated test slot can be scheduled. ${allocation.unallocated_budget_usd:.2f} remains unallocated for rollout; "
                         "a current quoted inventory option with arm capacity, timing, and price is needed before scheduling a test.")
    if assignment_audit_flags:
        rationale = _computed_primary_metric_rationale(request, allocations, candidates, allocation.unallocated_budget_usd)
        for flag in assignment_audit_flags:
            effect = "The new caption line's effect can't be isolated" if flag["changed_element"] == "caption line" else "The changed creative element's effect can't be isolated"
            rationale += (f" {effect}: the assignment audit records repeat participants and no verified cross-list receipt/shopper key. "
                          f"{flag['clean_test']}")
        conditions = list(dict.fromkeys(str(term.get("source_text") or "") for term in render_conditions))
        if conditions:
            rationale += " Required to run: " + " ".join(conditions)
    return {
        "case_id": request["case_id"], "allocations_json": allocations,
        "unallocated_budget_usd": f"{allocation.unallocated_budget_usd:.2f}",
        "decision_metrics_json": selected_metrics,
        "creative_recommendations_json": creative, "comparisons_json": comparisons,
        "evidence_refs_json": refs_json, "rationale": rationale[:1200],
        "_warnings": sorted(set(warnings)),
    }
