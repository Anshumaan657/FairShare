from __future__ import annotations

import sqlite3

import pytest

from fairshare.store import EvidenceStore


def test_request_lookup_is_exact_and_brief_is_cited(mini_repo):
    store = EvidenceStore(mini_repo)
    assert store.get_request("case_1")["campaign_id"] == "campaign_1"
    assert store.get_request("case_1' OR 1=1 --") is None
    brief = store.get_brief("campaign_1")
    assert brief["source_id"] == "client.md"
    assert "Campaign ID" in brief["text"]


def test_sqlite_connections_are_read_only(mini_repo):
    store = EvidenceStore(mini_repo)
    with pytest.raises(sqlite3.OperationalError):
        store._query("scopes", "INSERT INTO case_scopes(scope_id) VALUES ('bad')")


def test_reports_obey_cutoff_and_keep_pending_record_state(mini_repo):
    store = EvidenceStore(mini_repo)
    reports = store.get_outcome_reports(["delivery_1"], as_of="2026-06-05")
    assert [row["report_id"] for row in reports] == ["out_1"]
    assert reports[0]["count"] == 2


def test_ad_limit_history_is_returned_with_date_applicability_flags(mini_repo):
    store = EvidenceStore(mini_repo)
    rows = store.get_ad_limits(["scope_1"], as_of="2026-06-05")
    by_id = {row["limit_id"]: row for row in rows}
    assert by_id["limit_1"]["available_as_of"] is True
    assert by_id["limit_2"]["effective_by_cutoff"] is False
    assert by_id["limit_2"]["reported_by_cutoff"] is True
    assert by_id["limit_3"]["reported_by_cutoff"] is False


def test_media_path_cannot_escape_dataset_root(mini_repo):
    store = EvidenceStore(mini_repo)
    assert store.resolve_media("media/creative.jpg").is_file()
    with pytest.raises(ValueError):
        store.resolve_media("media/../../outside.txt")


def test_unknown_database_rejected(mini_repo):
    store = EvidenceStore(mini_repo)
    with pytest.raises(ValueError):
        store._connect("not_a_database")
