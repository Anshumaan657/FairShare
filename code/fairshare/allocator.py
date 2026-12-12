"""Deterministic ranked allocation under independent caps."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_DOWN
from typing import Any


CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: Any | None) -> Decimal | None:
    if value is None:
        return None
    result = Decimal(str(value))
    if not result.is_finite() or result < 0:
        raise ValueError("Money values must be finite and non-negative")
    return result.quantize(CENT, rounding=ROUND_DOWN)


def decimal(value: Any | None) -> Decimal | None:
    if value is None:
        return None
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Numeric metric must be finite")
    return result


def meets_limit(value: Any | None, operator: str, limit: Any | None) -> bool | None:
    if value is None or limit is None:
        return None
    if operator not in {"<", "<=", ">", ">="}:
        raise ValueError(f"Unsupported secondary operator: {operator}")
    left, right = decimal(value), decimal(limit)
    operations = {
        "<": left < right,
        "<=": left <= right,
        ">": left > right,
        ">=": left >= right,
    }
    return operations[operator]


@dataclass(frozen=True)
class Candidate:
    ad_id: str
    scope_id: str
    spend_usd: Decimal | float | int | str
    qualifying_outcomes: int | None
    secondary_value: Decimal | float | int | str | None
    secondary_operator: str
    secondary_limit: Decimal | float | int | str | None
    secondary_status: str = "confirmed"
    primary_status: str = "confirmed"
    eligible: bool = True
    primary_supported: bool = True
    projection_authorized: bool = False
    evidence_ids: tuple[str, ...] = ()
    ad_limit_id: str | None = None
    ad_cap_usd: Decimal | float | int | str | None = None
    capacity_units: int | None = None
    capacity_spend_usd: Decimal | float | int | str | None = None
    capacity_conversion_source_id: str | None = None
    block_usd: Decimal | float | int | str | None = None
    max_blocks: int | None = None
    unit_value_usd: Decimal | float | int | str | None = None
    incentive_cost_usd: Decimal | float | int | str = 0
    ranking_evidence_ok: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def passes_secondary(self) -> bool:
        if self.secondary_status not in {"confirmed", "partial_window"}:
            return False
        return meets_limit(self.secondary_value, self.secondary_operator, self.secondary_limit) is True

    @property
    def cost_per_outcome(self) -> Decimal | None:
        spend = money(self.spend_usd)
        outcomes = self.qualifying_outcomes
        if spend is None or outcomes is None or outcomes <= 0:
            return None
        return spend / Decimal(outcomes)

    @property
    def net_contribution_per_dollar(self) -> Decimal | None:
        spend = money(self.spend_usd)
        outcomes = self.qualifying_outcomes
        value = decimal(self.unit_value_usd)
        incentive = decimal(self.incentive_cost_usd)
        if spend is None or spend <= 0 or outcomes is None or value is None or incentive is None:
            return None
        block = money(self.block_usd)
        if block is not None:
            projected = self.projected_outcomes
            if projected is None or block <= 0:
                return None
            net = Decimal(projected) * (value - incentive) - block
            return net / block
        net = Decimal(outcomes) * (value - incentive) - spend
        return net / spend

    @property
    def projected_outcomes(self) -> int | None:
        block, spend = money(self.block_usd), money(self.spend_usd)
        if block is None or spend is None or spend <= 0 or self.qualifying_outcomes is None:
            return None
        estimate = block * Decimal(self.qualifying_outcomes) / spend
        return int(estimate.to_integral_value(rounding=ROUND_DOWN))


@dataclass(frozen=True)
class Allocation:
    ad_id: str
    scope_id: str
    allocation_usd: Decimal
    ad_limit_id: str | None = None
    evidence_ids: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        result = {
            "ad_variant_id": self.ad_id,
            "scope": {"scope_id": self.scope_id},
            "allocation_usd": float(self.allocation_usd),
        }
        return result


@dataclass(frozen=True)
class AllocationResult:
    allocations: tuple[Allocation, ...]
    unallocated_budget_usd: Decimal
    warnings: tuple[dict[str, Any], ...] = ()

    def to_json(self) -> list[dict[str, Any]]:
        return [item.to_json() for item in self.allocations]


def _rank_key(candidate: Candidate, objective: str) -> tuple[Any, ...] | None:
    if (
        not candidate.eligible
        or not candidate.primary_supported
        or not candidate.ranking_evidence_ok
        or not candidate.passes_secondary
        or candidate.primary_status not in {"confirmed", "partial_window", "projected"}
        or (candidate.primary_status == "projected" and not candidate.projection_authorized)
    ):
        return None
    if objective == "cost_per_outcome":
        block = money(candidate.block_usd)
        projected = candidate.projected_outcomes
        if block is not None:
            if projected is None or projected <= 0:
                return None
            return (block / Decimal(projected), -projected, candidate.ad_id, candidate.scope_id)
        value = candidate.cost_per_outcome
        if value is None:
            return None
        return (value, -(candidate.qualifying_outcomes or 0), candidate.ad_id, candidate.scope_id)
    if objective == "max_confirmed_outcomes":
        outcomes = candidate.projected_outcomes if candidate.block_usd is not None else candidate.qualifying_outcomes
        if outcomes is None:
            return None
        cost = candidate.cost_per_outcome or Decimal("Infinity")
        return (-outcomes, cost, candidate.ad_id, candidate.scope_id)
    if objective == "net_value":
        value = candidate.net_contribution_per_dollar
        if value is None or value <= 0:
            return None
        return (-value, -Decimal(candidate.qualifying_outcomes or 0), candidate.ad_id, candidate.scope_id)
    raise ValueError(f"Unsupported objective: {objective}")


def allocate(
    *,
    objective: str,
    budget_usd: Decimal | float | int | str,
    candidates: list[Candidate],
    scope_caps_usd: dict[str, Decimal | float | int | str | None],
    max_options: int | None = None,
) -> AllocationResult:
    """Fill sorted passing candidates, spilling after an applicable cap binds.

    A missing cap means no known cap; a zero cap is honored only when that
    zero came from a selected, applicable evidence record.
    """
    budget = money(budget_usd)
    if budget is None:
        raise ValueError("A request budget is required")
    if max_options is not None and max_options < 1:
        raise ValueError("max_options must be positive when set")
    scope_left: dict[str, Decimal | None] = {
        scope_id: money(cap) if cap is not None else None
        for scope_id, cap in scope_caps_usd.items()
    }
    ranked = []
    warnings: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for candidate in candidates:
        if candidate.capacity_units is not None and candidate.capacity_units < 0:
            raise ValueError("Remaining capacity cannot be negative")
        if candidate.max_blocks is not None and candidate.max_blocks < 0:
            raise ValueError("Maximum block count cannot be negative")
        if candidate.capacity_units is not None and candidate.capacity_spend_usd is None:
            warning_key = (candidate.ad_id, candidate.scope_id, candidate.ad_limit_id)
            warnings[warning_key] = {
                "type": "unconverted_remaining_capacity",
                "ad_variant_id": candidate.ad_id,
                "scope_id": candidate.scope_id,
                "remaining_capacity_units": candidate.capacity_units,
                "source_id": candidate.ad_limit_id,
                "detail": "No validated conversion from remaining units to spend; no dollar cap was inferred.",
            }
        key = _rank_key(candidate, objective)
        if key is not None:
            ranked.append((key, candidate))
    ranked.sort(key=lambda pair: pair[0])

    allocations: list[Allocation] = []
    ad_left: dict[tuple[str, str], Decimal | None] = {}
    for _, candidate in ranked:
        if max_options is not None and len(allocations) >= max_options:
            break
        if budget <= ZERO:
            break
        key = (candidate.ad_id, candidate.scope_id)
        if key not in ad_left:
            ad_left[key] = money(candidate.ad_cap_usd) if candidate.ad_cap_usd is not None else None
        limits = [budget]
        if ad_left[key] is not None:
            limits.append(ad_left[key])
        if candidate.scope_id in scope_left and scope_left[candidate.scope_id] is not None:
            limits.append(scope_left[candidate.scope_id])
        if candidate.capacity_spend_usd is not None:
            limits.append(money(candidate.capacity_spend_usd))
        amount = min(limits).quantize(CENT, rounding=ROUND_DOWN)

        block = money(candidate.block_usd)
        if block is not None:
            if block <= ZERO:
                raise ValueError("Block price must be positive")
            complete_blocks = int(amount // block)
            if candidate.max_blocks is not None:
                complete_blocks = min(complete_blocks, candidate.max_blocks)
            amount = (block * complete_blocks).quantize(CENT, rounding=ROUND_DOWN)
        if amount <= ZERO:
            continue

        allocations.append(
            Allocation(
                ad_id=candidate.ad_id,
                scope_id=candidate.scope_id,
                allocation_usd=amount,
                ad_limit_id=candidate.ad_limit_id,
                evidence_ids=candidate.evidence_ids,
            )
        )
        budget -= amount
        if ad_left[key] is not None:
            ad_left[key] -= amount
        if candidate.scope_id in scope_left and scope_left[candidate.scope_id] is not None:
            scope_left[candidate.scope_id] -= amount

    allocations.sort(key=lambda item: (item.ad_id, item.scope_id))
    return AllocationResult(
        tuple(allocations),
        budget.quantize(CENT, rounding=ROUND_DOWN),
        tuple(warnings[key] for key in sorted(warnings, key=lambda item: (item[0], item[1], item[2] or ""))),
    )
