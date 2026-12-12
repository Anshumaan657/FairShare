from __future__ import annotations

from pathlib import Path

from fairshare.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[3]


def test_all_37_samples_resolve_briefs_and_cutoff_safe_evidence():
    store = EvidenceStore(ROOT)
    requests = store.list_requests(samples=True)
    assert len(requests) == 37
    assert len({row["case_id"] for row in requests}) == 37
    for request in requests:
        evidence = store.get_case_evidence(request["case_id"], samples=True)
        assert evidence is not None
        assert evidence["brief"] is not None
        assert evidence["scopes"]
        cutoff = request["as_of"]
        assert all(item["delivery_date"] <= cutoff for item in evidence["deliveries"])
        assert all(item["reported_on"] <= cutoff for item in evidence["outcome_reports"])
        assert all(item["reported_on"] <= cutoff for item in evidence["secondary_reports"])


def test_case_26_keeps_ad_limit_and_scope_caps_separate():
    store = EvidenceStore(ROOT)
    scopes = {row["scope_id"]: row for row in store.get_scopes("case_26")}
    assert scopes["scope_70"]["max_spend_usd"] == 105
    assert scopes["scope_113"]["max_spend_usd"] == 87
    limits = store.get_ad_limits(["scope_70", "scope_113"], as_of="2026-07-23")
    flor_ad_limit = [r for r in limits if r["scope_id"] == "scope_70" and r["ad_id"] == "ad_120"]
    assert len(flor_ad_limit) == 1
    assert flor_ad_limit[0]["max_spend_usd"] == 25
    assert flor_ad_limit[0]["available_as_of"] is True
