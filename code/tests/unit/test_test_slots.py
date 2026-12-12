from fairshare.planning import _evaluate_test_slots
from fairshare.terms import validate_question_terms
from fairshare.planning import create_plan
from fairshare.evaluator import _deterministic_check
from fairshare.tracing import TraceWriter


def _term(label, quote, *, price, minimum, capacity, rate, start="2026-02-22", review=2):
    return {"kind": "test_slot_option", "source_id": "limit-current", "source_text": quote,
            "value": {"label": label, "ad_id": "ad_24", "scope_id": "scope_253",
                      "price_usd": price, "minimum_per_arm": minimum, "capacity_per_arm": capacity,
                      "delivery_per_arm_per_day": rate, "start_date": start, "review_days": review}}


def _request(deadline="2026-02-25"):
    return {"case_id": "request-x", "question": "Choose a test slot.", "as_of": "2026-02-22",
            "decision_deadline": deadline}


def test_slot_terms_require_current_source_linkage_and_cited_fields():
    quote = ("US accelerated test slot for ad_24 costs $22 total, needs 16 per arm, delivers 16 per arm per day, "
             "starts February 22 with two review days and capacity of 17 per arm.")
    term = _term("US accelerated test slot", quote, price=22, minimum=16, capacity=17, rate=16)
    good = validate_question_terms([term], sources={"limit-current": quote}, known_ad_ids={"ad_24"},
                                   known_scope_ids={"scope_253"}, known_scope_markets={"scope_253": "US"},
                                   as_of="2026-02-22", decision_deadline="2026-02-25",
                                   request_source_id="request-x", applicable_limit_ids={"limit-current"},
                                   applicable_limit_links={"limit-current": ("ad_24", "scope_253")})
    assert len(good["valid"]) == 1
    bad_timing = {**term, "value": {**term["value"], "review_days": 3}}
    rejected_timing = validate_question_terms([bad_timing], sources={"limit-current": quote}, known_ad_ids={"ad_24"},
                                              known_scope_ids={"scope_253"}, known_scope_markets={"scope_253": "US"},
                                              as_of="2026-02-22", decision_deadline="2026-02-25",
                                              request_source_id="request-x", applicable_limit_ids={"limit-current"},
                                              applicable_limit_links={"limit-current": ("ad_24", "scope_253")})
    assert not rejected_timing["valid"]
    assert "review_days is not supported" in rejected_timing["rejected"][0]["reason"]
    stale = validate_question_terms([term], sources={"limit-current": quote}, known_ad_ids={"ad_24"},
                                    known_scope_ids={"scope_253"}, known_scope_markets={"scope_253": "US"},
                                    as_of="2026-02-22", decision_deadline="2026-02-25",
                                    request_source_id="request-x", applicable_limit_ids=set())
    assert not stale["valid"]


def test_largest_feasible_sample_selected_and_settlement_computed():
    quote = "US Accelerated and Standard test slots for ad_24 cost $22 and $28; minimum 16 and 24; capacity 17 and 30; delivery 16 and 12 per day; starts February 22; review 2"
    terms = [
        _term("Accelerated", quote, price=22, minimum=16, capacity=17, rate=16),
        _term("Standard", quote, price=28, minimum=24, capacity=30, rate=12),
    ]
    rows, warnings, chosen = _evaluate_test_slots(terms, _request(), {"scope_253": {"eligible": 1}}, 30)
    assert chosen["label"] == "Accelerated"
    assert chosen["settled_date"] == "2026-02-25"
    assert not warnings
    assert [row["feasible"] for row in rows] == [True, False]


def test_capacity_deadline_and_remaining_budget_can_each_block_slot():
    quote = "US Slot for ad_24 costs $22 minimum 16 capacity 15 delivers 16 per day starts February 22 review 2"
    term = _term("Slot", quote, price=22, minimum=16, capacity=15, rate=16)
    rows, warnings, chosen = _evaluate_test_slots([term], _request(), {"scope_253": {"eligible": 1}}, 30)
    assert chosen is None and rows[0]["checks"]["capacity"] is False
    late = _term("Late", quote, price=22, minimum=16, capacity=17, rate=16, start="2026-02-23")
    rows, _, chosen = _evaluate_test_slots([late], _request(), {"scope_253": {"eligible": 1}}, 30)
    assert chosen is None and rows[0]["checks"]["settles_by_deadline"] is False
    expensive = _term("Over budget", quote, price=31, minimum=16, capacity=17, rate=16)
    rows, _, chosen = _evaluate_test_slots([expensive], _request(), {"scope_253": {"eligible": 1}}, 30)
    assert chosen is None and rows[0]["checks"]["fits_remaining_budget"] is False


def test_slot_options_must_not_be_assumed_current_when_not_whitelisted():
    quote = "US Slot for ad_24 costs $22 minimum 16 capacity 17 delivers 16 per day starts February 22 review 2"
    term = _term("Slot", quote, price=22, minimum=16, capacity=17, rate=16)
    result = validate_question_terms([term], sources={"limit-current": quote}, known_ad_ids={"ad_24"},
                                      known_scope_ids={"scope_253"}, known_scope_markets={"scope_253": "US"},
                                      as_of="2026-02-22", decision_deadline="2026-02-25",
                                      request_source_id="request-x", applicable_limit_ids=set())
    assert not result["valid"]
    assert "currently applicable" in result["rejected"][0]["reason"]


def test_evaluator_recomputes_slot_feasibility_from_saved_source_terms(tmp_path):
    quote = ("US Accelerated test slot for ad_24 costs $22 total, needs 16 per arm, delivers 16 per arm per day, "
             "starts February 22 with 2 review days and capacity of 17 per arm.")
    request = {**_request(), "question": "Choose a test slot.", "budget_usd": "30",
               "objective": "cost_per_outcome", "success_event": "orders", "secondary_metric": "returns",
               "secondary_operator": "<=", "secondary_limit_pct": "8"}
    evidence = {"request": request, "scopes": [{"scope_id": "scope_253", "eligible": 1,
                "max_spend_usd": 30, "region": "United States", "country": "US"}],
                "deliveries": [], "outcome_reports": [], "secondary_reports": [],
                "ad_limits": [{"limit_id": "limit-current", "ad_id": "ad_24", "scope_id": "scope_253",
                               "max_spend_usd": 30, "effective_on": "2026-02-21", "reported_on": "2026-02-21",
                               "reason": quote, "reported_by_cutoff": True, "effective_by_cutoff": True}],
                "ads": [{"ad_id": "ad_24"}], "ab_tests": [], "video_segments": [], "brief": None}
    term = _term("Accelerated", quote, price=22, minimum=16, capacity=17, rate=16)
    validated = validate_question_terms([term], sources={"limit-current": quote}, known_ad_ids={"ad_24"},
                                        known_scope_ids={"scope_253"}, known_scope_markets={"scope_253": "United States|US"},
                                        as_of=request["as_of"], decision_deadline=request["decision_deadline"],
                                        request_source_id=request["case_id"], applicable_limit_ids={"limit-current"},
                                        applicable_limit_links={"limit-current": ("ad_24", "scope_253")})
    assert len(validated["valid"]) == 1
    row = create_plan(evidence, validated["valid"], None)
    assert "Accelerated" in row["rationale"] and "settles 2026-02-25" in row["rationale"]
    assert row["comparisons_json"][0]["selected"] is True
    trace = TraceWriter(tmp_path, request["case_id"])
    trace.append("precomputed_evidence", source_ids=[request["case_id"], "limit-current", "scope_253", "ad_24"])
    trace.append("validated_final", valid_terms=validated["valid"])
    verdict = _deterministic_check(request, evidence, row, traces=tmp_path)
    assert verdict["reasoning"] and verdict["decision"], verdict
    broken = {**row, "comparisons_json": [{**row["comparisons_json"][0], "settled_date": "2026-02-26"}]}
    verdict = _deterministic_check(request, evidence, broken, traces=tmp_path)
    assert any("test slot selection" in issue for issue in verdict["issues"])
