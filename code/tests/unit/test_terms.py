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
