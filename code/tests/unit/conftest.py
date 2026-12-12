from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

import pytest


@pytest.fixture
def mini_repo(tmp_path: Path) -> Path:
    dataset = tmp_path / "dataset"
    (dataset / "campaign_briefs").mkdir(parents=True)
    (dataset / "media").mkdir()
    with (dataset / "marketing_requests.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["case_id", "campaign_id", "as_of"])
        writer.writeheader()
        writer.writerow({"case_id": "case_1", "campaign_id": "campaign_1", "as_of": "2026-06-05"})
    with (dataset / "sample_marketing_requests.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["case_id", "campaign_id", "as_of"])
        writer.writeheader()
        writer.writerow({"case_id": "sample_1", "campaign_id": "campaign_1", "as_of": "2026-06-05"})
    (dataset / "campaign_briefs" / "client.md").write_text(
        "# Example\n\n- **Campaign ID** `campaign_1`\n", encoding="utf-8"
    )
    (dataset / "media" / "creative.jpg").write_bytes(b"synthetic")

    schemas = {
        "ads.sqlite": "CREATE TABLE ads(ad_id TEXT, campaign_id TEXT, ad_copy TEXT, cta TEXT, media_path TEXT, ad_source TEXT, brand TEXT)",
        "case_scopes.sqlite": "CREATE TABLE case_scopes(scope_id TEXT, case_id TEXT, country TEXT, region TEXT, audience TEXT, platform TEXT, channel TEXT, device TEXT, os TEXT, language TEXT, age_band TEXT, eligible INTEGER, max_spend_usd REAL)",
        "delivery_report.sqlite": "CREATE TABLE delivery_report(delivery_id TEXT, scope_id TEXT, delivery_date TEXT, impressions INTEGER, clicks INTEGER, interactions INTEGER, video_starts INTEGER, spend_usd REAL, ad_id TEXT)",
        "outcome_reports.sqlite": "CREATE TABLE outcome_reports(report_id TEXT, delivery_id TEXT, event TEXT, stage TEXT, count INTEGER, reported_on TEXT, settles_on TEXT, measurement_definition TEXT)",
        "secondary_reports.sqlite": "CREATE TABLE secondary_reports(report_id TEXT, delivery_id TEXT, metric TEXT, numerator INTEGER, denominator INTEGER, window_days INTEGER, reported_on TEXT, settles_on TEXT)",
        "ad_limits.sqlite": "CREATE TABLE ad_limits(limit_id TEXT, scope_id TEXT, ad_id TEXT, max_spend_usd REAL, remaining_capacity INTEGER, effective_on TEXT, reported_on TEXT, reason TEXT)",
        "ab_tests.sqlite": "CREATE TABLE ab_tests(comparison_id TEXT, arm_id TEXT, delivery_id TEXT, assignment_method TEXT, changed_element TEXT, held_fixed TEXT, reported_on TEXT)",
        "video_segment_metrics.sqlite": "CREATE TABLE video_segment_metrics(segment_report_id TEXT, delivery_id TEXT, segment_start_ms INTEGER, segment_end_ms INTEGER, playbacks_at_start INTEGER, playbacks_at_end INTEGER, cta_clicks INTEGER, reported_on TEXT)",
    }
    for filename, schema in schemas.items():
        connection = sqlite3.connect(dataset / filename)
        connection.execute(schema)
        connection.commit()
        connection.close()

    connection = sqlite3.connect(dataset / "case_scopes.sqlite")
    connection.execute("INSERT INTO case_scopes VALUES ('scope_1','case_1','US','CA','aud','Meta','feed',NULL,NULL,'en-US',NULL,1,100)")
    connection.commit()
    connection.close()
    connection = sqlite3.connect(dataset / "delivery_report.sqlite")
    connection.execute("INSERT INTO delivery_report VALUES ('delivery_1','scope_1','2026-06-01',100,10,10,NULL,20,'ad_1')")
    connection.commit()
    connection.close()
    connection = sqlite3.connect(dataset / "outcome_reports.sqlite")
    connection.executemany(
        "INSERT INTO outcome_reports VALUES (?,?,?,?,?,?,?,?)",
        [
            ("out_1", "delivery_1", "signup", "outcome", 2, "2026-06-03", None, "same window"),
            ("out_2", "delivery_1", "signup", "outcome", None, "2026-06-06", "2026-06-08", "same window"),
        ],
    )
    connection.commit()
    connection.close()
    connection = sqlite3.connect(dataset / "ad_limits.sqlite")
    connection.executemany(
        "INSERT INTO ad_limits VALUES (?,?,?,?,?,?,?,?)",
        [
            ("limit_1", "scope_1", "ad_1", 25, None, "2026-06-01", "2026-06-01", "Current signed limit."),
            ("limit_2", "scope_1", "ad_1", 0, 0, "2026-06-06", "2026-06-05", "Future-window revision."),
            ("limit_3", "scope_1", "ad_1", 0, 0, "2026-06-04", "2026-06-06", "Not reported by cutoff."),
        ],
    )
    connection.commit()
    connection.close()
    return tmp_path
