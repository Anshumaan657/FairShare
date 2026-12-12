"""Latest-snapshot selection and evidence-compatible metric aggregation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _number(value: Any | None) -> Decimal | None:
    if value is None:
        return None
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("Metric values must be finite")
    return number


@dataclass(frozen=True)
class MetricValue:
    name: str
    value: int | float | None
    unit: str
    status: str
    operator: str | None = None
    limit: float | None = None
    meets_limit: bool | None = None

    def to_json(self) -> dict[str, Any]:
        result = {"name": self.name, "value": self.value, "unit": self.unit, "status": self.status}
        if self.operator is not None:
            result.update({"operator": self.operator, "limit": self.limit, "meets_limit": self.meets_limit})
        return result


@dataclass(frozen=True)
class AggregatedMetrics:
    spend_usd: float
    qualifying_outcomes: int | None
    primary: MetricValue
    secondary: MetricValue
    evidence_ids: tuple[str, ...]
    warnings: tuple[str, ...] = ()

    def to_json(self, ad_id: str, scope_id: str) -> dict[str, Any]:
        return {
            "ad_variant_id": ad_id,
            "scope": {"scope_id": scope_id},
            "spend_usd": self.spend_usd,
            "qualifying_outcomes": self.qualifying_outcomes,
            "primary": self.primary.to_json(),
            "secondary": self.secondary.to_json(),
        }


def _latest(rows: Iterable[dict[str, Any]], key_fields: tuple[str, ...], *, as_of: str) -> dict[tuple[Any, ...], dict[str, Any]]:
    cutoff = _date(as_of)
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        reported_on = row.get("reported_on")
        if not reported_on or _date(reported_on) > cutoff:
            continue
        key = tuple(row[field] for field in key_fields)
        current = latest.get(key)
        order = (reported_on, str(row.get("report_id", "")))
        if current is None or order > (current["reported_on"], str(current.get("report_id", ""))):
            latest[key] = row
    return latest


def _status_for_report(row: dict[str, Any], as_of: str, *, delivery_date: str | None = None, window_days: int = 0) -> str:
    cutoff = _date(as_of)
    settles_on = _date(row.get("settles_on"))
    if row.get("count") is None and row.get("numerator") is None:
        return "pending" if settles_on is not None and settles_on > cutoff else "unavailable"
    if settles_on is not None and settles_on > cutoff:
        return "partial_window"
    if delivery_date and window_days > 0:
        window_end = _date(delivery_date) + timedelta(days=window_days)
        if window_end > cutoff:
            return "partial_window"
    return "confirmed"


def _rounded(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _meets(value: Decimal | None, operator: str, limit: Decimal | None) -> bool | None:
    if value is None or limit is None:
        return None
    if operator == "<":
        return value < limit
    if operator == "<=":
        return value <= limit
    if operator == ">":
        return value > limit
    if operator == ">=":
        return value >= limit
    raise ValueError(f"Unsupported secondary operator: {operator}")


def aggregate_metrics(
    deliveries: list[dict[str, Any]],
    outcome_reports: list[dict[str, Any]],
    secondary_reports: list[dict[str, Any]],
    *,
    success_event: str,
    secondary_metric: str,
    secondary_operator: str,
    secondary_limit: Any,
    objective: str,
    as_of: str,
    outcome_value_usd: Any = None,
    incentive_cost_usd: Any = None,
) -> AggregatedMetrics:
    """Aggregate one ad/scope's history without double-counting snapshots."""
    _date(as_of)
    delivery_by_id = {item["delivery_id"]: item for item in deliveries}
    spend = sum((_number(item.get("spend_usd")) or Decimal(0) for item in deliveries), Decimal(0))
    warnings: list[str] = []

    outcome_snapshots = _latest(
        (row for row in outcome_reports if row.get("event") == success_event and row.get("stage") == "outcome"),
        ("delivery_id", "event"),
        as_of=as_of,
    )
    outcome_rows = [outcome_snapshots[(delivery_id, success_event)] for delivery_id in delivery_by_id if (delivery_id, success_event) in outcome_snapshots]
    outcomes: int | None = None
    outcome_status = "unavailable"
    if len(outcome_rows) == len(delivery_by_id) and delivery_by_id:
        definitions = {row.get("measurement_definition") for row in outcome_rows if row.get("measurement_definition")}
        if len(definitions) > 1:
            warnings.append("Conflicting measurement definitions; qualifying outcomes were not pooled.")
        else:
            statuses = [
                _status_for_report(row, as_of, delivery_date=delivery_by_id[row["delivery_id"]]["delivery_date"])
                for row in outcome_rows
            ]
            if "pending" in statuses:
                outcome_status = "pending"
            elif "unavailable" in statuses:
                outcome_status = "unavailable"
            elif "partial_window" in statuses:
                outcome_status = "partial_window"
            else:
                outcome_status = "confirmed"
            if outcome_status in {"confirmed", "partial_window"}:
                outcomes = sum(int(row["count"]) for row in outcome_rows)
    outcome_evidence = {row["report_id"] for row in outcome_rows}

    if objective == "cost_per_outcome":
        primary_name, primary_unit = "cost_per_outcome", "USD"
        primary_value = spend / Decimal(outcomes) if outcomes and outcome_status in {"confirmed", "partial_window"} else None
        primary_status = outcome_status if primary_value is not None else ("unavailable" if outcomes == 0 and outcome_status != "pending" else outcome_status)
    elif objective == "max_confirmed_outcomes":
        primary_name, primary_unit = "confirmed_outcomes", "outcomes"
        primary_value = Decimal(outcomes) if outcomes is not None else None
        primary_status = outcome_status
    elif objective == "net_value":
        primary_name, primary_unit = "net_value", "USD"
        unit_value = _number(outcome_value_usd)
        incentive = _number(incentive_cost_usd) or Decimal(0)
        primary_value = (
            Decimal(outcomes) * (unit_value - incentive) - spend
            if outcomes is not None and unit_value is not None and outcome_status in {"confirmed", "partial_window"}
            else None
        )
        primary_status = outcome_status if primary_value is not None else "unavailable"
    else:
        raise ValueError(f"Unsupported objective: {objective}")
    primary = MetricValue(primary_name, _rounded(primary_value), primary_unit, primary_status)

    secondary_snapshots = _latest(
        (row for row in secondary_reports if row.get("metric") == secondary_metric),
        ("delivery_id", "metric"),
        as_of=as_of,
    )
    secondary_rows = [secondary_snapshots[(delivery_id, secondary_metric)] for delivery_id in delivery_by_id if (delivery_id, secondary_metric) in secondary_snapshots]
    secondary_value: Decimal | None = None
    secondary_status = "unavailable"
    if len(secondary_rows) == len(delivery_by_id) and delivery_by_id:
        windows = {int(row["window_days"]) for row in secondary_rows}
        if len(windows) > 1:
            warnings.append("Conflicting secondary windows; rates were not pooled.")
        elif any(row.get("denominator") == 0 for row in secondary_rows):
            secondary_status = "unavailable"
        else:
            statuses = [
                _status_for_report(
                    row,
                    as_of,
                    delivery_date=delivery_by_id[row["delivery_id"]]["delivery_date"],
                    window_days=int(row["window_days"]),
                )
                for row in secondary_rows
            ]
            if "pending" in statuses:
                secondary_status = "pending"
            elif "unavailable" in statuses:
                secondary_status = "unavailable"
            elif "partial_window" in statuses:
                secondary_status = "partial_window"
            else:
                secondary_status = "confirmed"
            if secondary_status in {"confirmed", "partial_window"}:
                denominator = sum(int(row["denominator"]) for row in secondary_rows)
                if denominator > 0 and all(row.get("numerator") is not None for row in secondary_rows):
                    numerator = sum(int(row["numerator"]) for row in secondary_rows)
                    secondary_value = Decimal(100) * Decimal(numerator) / Decimal(denominator)
    secondary_limit_decimal = _number(secondary_limit)
    secondary = MetricValue(
        secondary_metric,
        _rounded(secondary_value),
        "percent",
        secondary_status,
        secondary_operator,
        float(secondary_limit_decimal) if secondary_limit_decimal is not None else None,
        _meets(secondary_value, secondary_operator, secondary_limit_decimal),
    )
    evidence_ids = set(outcome_evidence)
    evidence_ids.update(row["report_id"] for row in secondary_rows)
    return AggregatedMetrics(
        spend_usd=float(spend.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        qualifying_outcomes=outcomes,
        primary=primary,
        secondary=secondary,
        evidence_ids=tuple(sorted(evidence_ids)),
        warnings=tuple(warnings),
    )
