from fairshare.planning import _allocate_fixed_options
from fairshare.terms import validate_question_terms
from fairshare.planning import create_plan
from fairshare.tracing import TraceWriter
from fairshare.evaluator import _deterministic_check


def _option(label, text, allocations):
    return {"kind": "fixed_booking_option", "source_id": "request_1", "source_text": text,
            "value": {"label": label, "allocations": allocations}}


def _placement(ad, scope, spend, outcomes, numerator, denominator, allocation_source, secondary_source):
    return {"ad_id": ad, "scope_id": scope, "spend_usd": spend,
            "primary_outcomes": outcomes, "secondary_numerator": numerator,
            "secondary_denominator": denominator, "allocation_source_text": allocation_source,
            "secondary_source_text": secondary_source}


def test_fixed_options_require_exact_sources_markets_and_every_numeric_claim():
    question = ("The signed plan offers fixed booking options and they cannot be prorated. "
                "Bundle: spend $40 on ad_n in North for 10 orders and $50 on ad_s in South for 7 orders; "
                "the bundle has 1 uninstall from 12 North installs and 1 from 18 South installs.")
    valid = _option("Bundle", question[question.index("Bundle:"):], [
        _placement("ad_n", "scope_n", 40, 10, 1, 12,
                   "spend $40 on ad_n in North for 10 orders", "1 uninstall from 12 North installs"),
        _placement("ad_s", "scope_s", 50, 7, 1, 18,
                   "$50 on ad_s in South for 7 orders", "1 from 18 South installs"),
    ])
    result = validate_question_terms([valid], sources={"request_1": question},
                                     known_ad_ids={"ad_n", "ad_s"}, known_scope_ids={"scope_n", "scope_s"},
                                     known_scope_markets={"scope_n": "North", "scope_s": "South"},
                                     as_of="2026-01-01", decision_deadline="2026-01-02")
    assert len(result["valid"]) == 1
    invalid = _option("Bundle", question[question.index("Bundle:"):], [
        _placement("ad_n", "scope_n", 400, 10, 1, 12,
                   "spend $40 on ad_n in North for 10 orders", "1 uninstall from 12 North installs"),
        _placement("ad_s", "scope_s", 50, 7, 1, 18,
                   "spend $50 on ad_s in South for 7 orders", "1 from 18 South installs"),
    ])
    result = validate_question_terms([invalid], sources={"request_1": question},
                                     known_ad_ids={"ad_n", "ad_s"}, known_scope_ids={"scope_n", "scope_s"},
                                     known_scope_markets={"scope_n": "North", "scope_s": "South"},
                                     as_of="2026-01-01", decision_deadline="2026-01-02")
    assert not result["valid"]
    assert "not present in allocation source text" in result["rejected"][0]["reason"]


def test_fixed_allocator_rejects_failing_single_option_and_selects_passing_bundle():
    question = ("The signed plan offers fixed booking options and they cannot be prorated. "
                "North video: spend $60 on ad_n in North for 12 orders from 20 installs with 3 uninstalls. "
                "South text: spend $60 on ad_s in South for 8 orders from 20 installs with 1 uninstall. "
                "Bundle: spend $40 on ad_n in North for 10 orders and $50 on ad_s in South for 7 orders; "
                "the bundle has 1 uninstall from 12 North installs and 1 from 18 South installs.")
    options = [
        _option("North video", "North video: spend $60 on ad_n in North for 12 orders from 20 installs with 3 uninstalls.",
                [_placement("ad_n", "scope_n", 60, 12, 3, 20,
                            "spend $60 on ad_n in North for 12 orders", "North for 12 orders from 20 installs with 3 uninstalls")]),
        _option("South text", "South text: spend $60 on ad_s in South for 8 orders from 20 installs with 1 uninstall.",
                [_placement("ad_s", "scope_s", 60, 8, 1, 20,
                            "spend $60 on ad_s in South for 8 orders", "South for 8 orders from 20 installs with 1 uninstall")]),
        _option("Bundle", question[question.index("Bundle:"):], [
            _placement("ad_n", "scope_n", 40, 10, 1, 12,
                       "spend $40 on ad_n in North for 10 orders", "1 uninstall from 12 North installs"),
            _placement("ad_s", "scope_s", 50, 7, 1, 18,
                       "$50 on ad_s in South for 7 orders", "1 from 18 South installs"),
        ]),
    ]
    validated = validate_question_terms(options, sources={"request_1": question},
                                        known_ad_ids={"ad_n", "ad_s"}, known_scope_ids={"scope_n", "scope_s"},
                                        known_scope_markets={"scope_n": "North", "scope_s": "South"},
                                        as_of="2026-01-01", decision_deadline="2026-01-02")
    assert len(validated["valid"]) == 3
    request = {"case_id": "request_1", "objective": "max_confirmed_outcomes", "budget_usd": 100,
               "secondary_metric": "uninstall_rate", "secondary_operator": "<=", "secondary_limit_pct": 10,
               "as_of": "2026-01-01"}
    scopes = {"scope_n": {"eligible": 1, "max_spend_usd": 80},
              "scope_s": {"eligible": 1, "max_spend_usd": 60}}
    allocation, metrics, warnings, label = _allocate_fixed_options(
        validated["valid"], request, scopes, {}, validated["valid"],
    )
    assert label == "Bundle"
    assert [(item.ad_id, item.scope_id, float(item.allocation_usd)) for item in allocation.allocations] == [
        ("ad_n", "scope_n", 40.0), ("ad_s", "scope_s", 50.0),
    ]
    assert float(allocation.unallocated_budget_usd) == 10
    assert sum(item["qualifying_outcomes"] for item in metrics) == 17
    assert any("North video" in warning for warning in warnings)


def test_evaluator_revalidates_projected_fixed_option_from_trace_terms(tmp_path):
    question = ("Choose a fixed booking option; the options cannot be prorated. "
                "Bundle: spend $40 on ad_n in North for 10 orders and $50 on ad_s in South for 7 orders; "
                "the bundle has 1 uninstall from 12 North installs and 1 from 18 South installs.")
    option = _option("Bundle", question[question.index("Bundle:"):], [
        _placement("ad_n", "scope_n", 40, 10, 1, 12,
                   "spend $40 on ad_n in North for 10 orders", "1 uninstall from 12 North installs"),
        _placement("ad_s", "scope_s", 50, 7, 1, 18,
                   "$50 on ad_s in South for 7 orders", "1 from 18 South installs"),
    ])
    request = {"case_id": "request_1", "question": question, "objective": "max_confirmed_outcomes",
               "budget_usd": 100, "as_of": "2026-01-01", "decision_deadline": "2026-01-02",
               "success_event": "orders", "secondary_metric": "uninstall_rate",
               "secondary_operator": "<=", "secondary_limit_pct": 10}
    scopes = [{"scope_id": "scope_n", "eligible": 1, "max_spend_usd": 80, "region": "North"},
              {"scope_id": "scope_s", "eligible": 1, "max_spend_usd": 60, "region": "South"}]
    evidence = {"request": request, "scopes": scopes, "deliveries": [], "outcome_reports": [],
                "secondary_reports": [], "ad_limits": [], "ads": [], "ab_tests": [],
                "video_segments": [], "brief": None}
    evidence["ads"] = [{"ad_id": "ad_n"}, {"ad_id": "ad_s"}]
    validated = validate_question_terms([option], sources={"request_1": question},
                                        known_ad_ids={"ad_n", "ad_s"}, known_scope_ids={"scope_n", "scope_s"},
                                        known_scope_markets={"scope_n": "North", "scope_s": "South"},
                                        as_of=request["as_of"], decision_deadline=request["decision_deadline"])
    assert len(validated["valid"]) == 1
    unsupported = create_plan(evidence, [], None)
    assert unsupported["allocations_json"] == []
    assert unsupported["unallocated_budget_usd"] == "100.00"
    assert any("none were source-validated" in warning for warning in unsupported["_warnings"])
    row = create_plan(evidence, validated["valid"], None)
    trace = TraceWriter(tmp_path, "request_1")
    trace.append("precomputed_evidence", source_ids=["request_1", "scope_n", "scope_s"])
    trace.append("validated_final", valid_terms=validated["valid"])
    verdict = _deterministic_check(request, evidence, row, traces=tmp_path)
    assert verdict["evidence"] and verdict["reasoning"] and verdict["decision"], verdict
    assert verdict["issues"] == []
