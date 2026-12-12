from fairshare.metrics import aggregate_metrics


def delivery(delivery_id, spend=25, date="2026-06-01"):
    return {"delivery_id": delivery_id, "spend_usd": spend, "delivery_date": date}


def outcome(report_id, delivery_id, count, reported, *, settles=None, definition="qualified-v1"):
    return {
        "report_id": report_id,
        "delivery_id": delivery_id,
        "event": "signup",
        "stage": "outcome",
        "count": count,
        "reported_on": reported,
        "settles_on": settles,
        "measurement_definition": definition,
    }


def secondary(report_id, delivery_id, numerator, denominator, reported, *, window=7, settles=None):
    return {
        "report_id": report_id,
        "delivery_id": delivery_id,
        "metric": "return_rate",
        "numerator": numerator,
        "denominator": denominator,
        "window_days": window,
        "reported_on": reported,
        "settles_on": settles,
    }


def aggregate(deliveries, outcomes, secondary_reports, **overrides):
    args = {
        "success_event": "signup",
        "secondary_metric": "return_rate",
        "secondary_operator": "<=",
        "secondary_limit": 20,
        "objective": "cost_per_outcome",
        "as_of": "2026-06-10",
    }
    args.update(overrides)
    return aggregate_metrics(deliveries, outcomes, secondary_reports, **args)


def test_uses_latest_outcome_snapshot_and_pools_counts_before_cost():
    result = aggregate(
        [delivery("d1", 20), delivery("d2", 30)],
        [
            outcome("r1-old", "d1", 2, "2026-06-02"),
            outcome("r1-new", "d1", 3, "2026-06-05"),
            outcome("r2", "d2", 7, "2026-06-05"),
        ],
        [secondary("s1", "d1", 1, 10, "2026-06-09"), secondary("s2", "d2", 4, 20, "2026-06-09")],
    )
    assert result.spend_usd == 50
    assert result.qualifying_outcomes == 10
    assert result.primary.value == 5
    assert result.secondary.value == 16.67
    assert result.secondary.meets_limit is True
    assert "r1-old" not in result.evidence_ids
    assert "r1-new" in result.evidence_ids


def test_latest_pending_snapshot_prevents_fallback_to_old_confirmed_count():
    result = aggregate(
        [delivery("d1")],
        [
            outcome("r1-old", "d1", 2, "2026-06-02"),
            outcome("r1-pending", "d1", None, "2026-06-09", settles="2026-06-12"),
        ],
        [secondary("s1", "d1", 1, 10, "2026-06-09")],
    )
    assert result.qualifying_outcomes is None
    assert result.primary.value is None
    assert result.primary.status == "pending"


def test_conflicting_measurement_definitions_block_outcome_pooling():
    result = aggregate(
        [delivery("d1"), delivery("d2")],
        [outcome("r1", "d1", 2, "2026-06-05", definition="v1"), outcome("r2", "d2", 3, "2026-06-05", definition="v2")],
        [secondary("s1", "d1", 1, 10, "2026-06-09"), secondary("s2", "d2", 1, 10, "2026-06-09")],
    )
    assert result.qualifying_outcomes is None
    assert result.primary.status == "unavailable"
    assert any("Conflicting measurement" in warning for warning in result.warnings)


def test_secondary_rates_pool_raw_counts_and_reject_mixed_windows():
    result = aggregate(
        [delivery("d1"), delivery("d2")],
        [outcome("r1", "d1", 3, "2026-06-05"), outcome("r2", "d2", 4, "2026-06-05")],
        [secondary("s1", "d1", 1, 10, "2026-06-09", window=3), secondary("s2", "d2", 4, 20, "2026-06-09", window=7)],
    )
    assert result.secondary.value is None
    assert result.secondary.status == "unavailable"
    assert any("Conflicting secondary windows" in warning for warning in result.warnings)


def test_measured_zero_is_preserved_and_zero_denominator_is_unavailable():
    result = aggregate(
        [delivery("d1")],
        [outcome("r1", "d1", 0, "2026-06-05")],
        [secondary("s1", "d1", 0, 0, "2026-06-09")],
        objective="max_confirmed_outcomes",
    )
    assert result.qualifying_outcomes == 0
    assert result.primary.value == 0
    assert result.primary.status == "confirmed"
    assert result.secondary.value is None
    assert result.secondary.status == "unavailable"


def test_secondary_window_after_cutoff_is_partial_not_confirmed():
    result = aggregate(
        [delivery("d1", date="2026-06-05")],
        [outcome("r1", "d1", 2, "2026-06-06")],
        [secondary("s1", "d1", 1, 10, "2026-06-09", window=7)],
    )
    assert result.secondary.status == "partial_window"
    assert result.secondary.value == 10
