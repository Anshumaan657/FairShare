import json

from fairshare.terms import validate_question_terms


def test_question_term_requires_exact_source_and_typed_value():
    sources = {"case_1": "Run a test for $25 by 2026-06-10."}
    valid = validate_question_terms([{
        "kind": "test_price_usd", "value": "25", "unit": "USD",
        "source_id": "case_1", "source_text": "$25",
    }], sources=sources, known_ad_ids={"ad_1"}, known_scope_ids={"scope_1"},
        as_of="2026-06-05", decision_deadline="2026-06-12")
    assert valid["valid"][0]["value"] == "25"
    assert valid["rejected"] == []

    rejected = validate_question_terms([{
        "kind": "test_price_usd", "value": "25", "unit": "EUR",
        "source_id": "case_1", "source_text": "$250",
    }], sources=sources, known_ad_ids={"ad_1"}, known_scope_ids={"scope_1"},
        as_of="2026-06-05", decision_deadline="2026-06-12")
    assert rejected["valid"] == []
    assert "exact substring" in rejected["rejected"][0]["reason"]
    assert "USD" in rejected["rejected"][0]["reason"]


def test_money_kind_normalizes_semantic_unit_only_from_matching_dollar_source():
    source = "$25 per qualifying unit; reserve one $155 block."
    result = validate_question_terms([
        {"kind": "unit_value_usd", "value": 25, "unit": "qualifying_unit", "source_id": "case_1",
         "source_text": "$25 per qualifying unit"},
        {"kind": "block_price_usd", "value": 155, "unit": "block", "source_id": "case_1",
         "source_text": "$155 block"},
    ], sources={"case_1": source}, known_ad_ids=set(), known_scope_ids=set(),
        as_of="2026-06-05", decision_deadline="2026-06-12")
    assert [item["unit"] for item in result["valid"]] == ["USD", "USD"]
    assert result["rejected"] == []


def test_money_kind_does_not_override_explicit_foreign_currency_or_uncited_amount():
    source = "$25 per qualifying unit."
    result = validate_question_terms([
        {"kind": "unit_value_usd", "value": 25, "unit": "EUR", "source_id": "case_1", "source_text": source},
        {"kind": "block_price_usd", "value": 155, "unit": "block", "source_id": "case_1", "source_text": source},
    ], sources={"case_1": source}, known_ad_ids=set(), known_scope_ids=set(),
        as_of="2026-06-05", decision_deadline="2026-06-12")
    assert result["valid"] == []
    assert len(result["rejected"]) == 2


def test_saved_response_replay_revalidates_dollar_term_without_calling_provider():
    from types import SimpleNamespace
    from fairshare.replay import replay_final_response

    request = {"case_id": "case_1", "as_of": "2026-06-05", "decision_deadline": "2026-06-12",
               "question": "Fund the product with $25 per qualifying unit signed contribution."}
    evidence = {"request": request, "ad_limits": [], "scopes": [], "ads": [], "outcome_reports": [],
                "secondary_reports": [], "ab_tests": [], "video_segments": []}
    toolset = SimpleNamespace(case_id="case_1", request=request, evidence=evidence, ads={}, scopes={})
    response = json.dumps({"terms": [{"kind": "unit_value_usd", "value": 25,
                                      "unit": "qualifying_unit", "source_id": "case_1",
                                      "source_text": "$25 per qualifying unit"}],
                           "creative_recommendations": [], "comparisons": [],
                           "rationale": "The signed contribution is $25 per qualifying unit.",
                           "evidence_source_ids": ["case_1"]})
    result = replay_final_response(toolset, response, provider_name="gemini-free", model="frozen-model",
                                  turns=2, tool_calls=1, input_tokens=100, output_tokens=20)
    assert result.valid_terms[0]["unit"] == "USD"
    assert result.turns == 2
    assert result.estimated_cost_usd == 0


def test_terms_reject_unknown_ids_invalid_dates_and_untrusted_shapes():
    result = validate_question_terms([
        {"kind": "capacity_units", "value": True, "source_id": "case_1", "source_text": "x"},
        {"kind": "creative_restriction", "value": "Do this", "source_id": "case_1", "source_text": "x", "ad_id": ["ad_1"]},
        {"kind": "deadline", "value": "2026-07-01", "source_id": "case_1", "source_text": "x"},
        "not an object",
    ], sources={"case_1": "x"}, known_ad_ids={"ad_1"}, known_scope_ids=set(),
        as_of="2026-06-05", decision_deadline="2026-06-12")
    assert not result["valid"]
    assert len(result["rejected"]) == 4


def test_restriction_effect_is_validated_and_preserved():
    result = validate_question_terms([{
        "kind": "eligibility_restriction", "value": "exclude", "effect": "exclude",
        "source_id": "case_1", "source_text": "Do not fund ad_1 in scope_1.",
        "ad_id": "ad_1", "scope_id": "scope_1",
    }], sources={"case_1": "Do not fund ad_1 in scope_1."}, known_ad_ids={"ad_1"},
        known_scope_ids={"scope_1"}, as_of="2026-06-05", decision_deadline="2026-06-12")
    assert result["valid"][0]["effect"] == "exclude"
    result = validate_question_terms([{
        "kind": "eligibility_restriction", "value": "exclude", "effect": ["exclude"],
        "source_id": "case_1", "source_text": "Do not fund ad_1 in scope_1.",
    }], sources={"case_1": "Do not fund ad_1 in scope_1."}, known_ad_ids={"ad_1"},
        known_scope_ids={"scope_1"}, as_of="2026-06-05", decision_deadline="2026-06-12")
    assert not result["valid"]


def test_exclusion_requires_linked_placement_and_explicit_prohibition():
    sources = {
        "brief": "Get platform engineers in the US and Canada to download the guide.",
        "case_1": "Do not fund ad_1 in scope_1.",
    }
    kwargs = dict(sources=sources, known_ad_ids={"ad_1"}, known_scope_ids={"scope_1"},
                  known_scope_markets={"scope_1": "US|United States"}, as_of="2026-06-05",
                  decision_deadline="2026-06-12", request_source_id="case_1")
    unlinked = validate_question_terms([{
        "kind": "eligibility_restriction", "value": "exclude all out-of-market scopes", "effect": "exclude",
        "source_id": "brief", "source_text": sources["brief"],
    }], **kwargs)
    assert unlinked["valid"] == []
    assert any("blanket exclusions" in item["reason"] for item in unlinked["rejected"])
    assert any("explicit prohibitive" in item["reason"] for item in unlinked["rejected"])

    positive_target = validate_question_terms([{
        "kind": "eligibility_restriction", "value": "exclude the US placement", "effect": "exclude",
        "source_id": "brief", "source_text": "in the US and Canada", "scope_id": "scope_1",
    }], **kwargs)
    assert positive_target["valid"] == []
    assert any("explicit prohibitive" in item["reason"] for item in positive_target["rejected"])

    explicit = validate_question_terms([{
        "kind": "eligibility_restriction", "value": "exclude this placement", "effect": "exclude",
        "source_id": "case_1", "source_text": "Do not fund ad_1 in scope_1.",
        "ad_id": "ad_1", "scope_id": "scope_1",
    }], **kwargs)
    assert explicit["rejected"] == []
    assert explicit["valid"][0]["effect"] == "exclude"
