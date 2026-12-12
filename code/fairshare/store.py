"""Read-only, source-preserving access to FairShare challenge inputs."""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any, Iterable


DATABASES = {
    "ads": "ads.sqlite",
    "scopes": "case_scopes.sqlite",
    "delivery": "delivery_report.sqlite",
    "outcomes": "outcome_reports.sqlite",
    "secondary": "secondary_reports.sqlite",
    "limits": "ad_limits.sqlite",
    "ab_tests": "ab_tests.sqlite",
    "video_segments": "video_segment_metrics.sqlite",
}


class EvidenceStore:
    """A small read-only query API over the supplied CSV/Markdown/SQLite data."""

    def __init__(self, repo_root: str | Path):
        self.repo_root = Path(repo_root).resolve()
        self.dataset_dir = (self.repo_root / "dataset").resolve()
        if not self.dataset_dir.is_dir():
            raise FileNotFoundError(f"Dataset directory not found: {self.dataset_dir}")

    def _connect(self, database: str) -> sqlite3.Connection:
        if database not in DATABASES:
            raise ValueError("Unknown evidence database")
        path = (self.dataset_dir / DATABASES[database]).resolve()
        if not path.is_file() or path.parent != self.dataset_dir:
            raise FileNotFoundError(f"Evidence database not found: {DATABASES[database]}")
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
        return connection

    def _query(self, database: str, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        connection = self._connect(database)
        try:
            return [dict(row) for row in connection.execute(sql, tuple(params)).fetchall()]
        finally:
            connection.close()

    @staticmethod
    def _in_clause(values: Iterable[str]) -> tuple[str, tuple[str, ...]]:
        clean = tuple(dict.fromkeys(str(value) for value in values if value is not None))
        if not clean:
            return "(NULL)", ()
        return f"({','.join('?' for _ in clean)})", clean

    def list_requests(self, *, samples: bool = False) -> list[dict[str, str]]:
        filename = "sample_marketing_requests.csv" if samples else "marketing_requests.csv"
        path = self.dataset_dir / filename
        with path.open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def get_request(self, case_id: str, *, samples: bool = False) -> dict[str, str] | None:
        for row in self.list_requests(samples=samples):
            if row.get("case_id") == case_id:
                return row
        return None

    def get_brief(self, campaign_id: str) -> dict[str, str] | None:
        if not re.fullmatch(r"campaign_[0-9]+", campaign_id):
            return None
        pattern = re.compile(r"^\s*- \*\*Campaign ID\*\* `([^`]+)`\s*$", re.MULTILINE)
        for path in sorted((self.dataset_dir / "campaign_briefs").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            match = pattern.search(text)
            if match and match.group(1) == campaign_id:
                return {"source_id": path.name, "path": str(path.relative_to(self.repo_root)), "text": text}
        return None

    def get_scopes(self, case_id: str) -> list[dict[str, Any]]:
        return self._query(
            "scopes",
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id",
            (case_id,),
        )

    def get_deliveries(
        self, scope_ids: Iterable[str], *, as_of: str | None = None
    ) -> list[dict[str, Any]]:
        clause, ids = self._in_clause(scope_ids)
        sql = f"SELECT * FROM delivery_report WHERE scope_id IN {clause}"
        params: tuple[Any, ...] = ids
        if as_of is not None:
            date.fromisoformat(as_of)
            sql += " AND delivery_date <= ?"
            params += (as_of,)
        sql += " ORDER BY delivery_id"
        return self._query("delivery", sql, params)

    def get_outcome_reports(
        self, delivery_ids: Iterable[str], *, as_of: str
    ) -> list[dict[str, Any]]:
        date.fromisoformat(as_of)
        clause, ids = self._in_clause(delivery_ids)
        rows = self._query(
            "outcomes",
            f"SELECT * FROM outcome_reports WHERE delivery_id IN {clause} AND reported_on <= ? ORDER BY report_id",
            (*ids, as_of),
        )
        return rows

    def get_secondary_reports(
        self, delivery_ids: Iterable[str], *, as_of: str
    ) -> list[dict[str, Any]]:
        date.fromisoformat(as_of)
        clause, ids = self._in_clause(delivery_ids)
        return self._query(
            "secondary",
            f"SELECT * FROM secondary_reports WHERE delivery_id IN {clause} AND reported_on <= ? ORDER BY report_id",
            (*ids, as_of),
        )

    def get_ad_limits(
        self,
        scope_ids: Iterable[str],
        *,
        as_of: str,
        ad_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        date.fromisoformat(as_of)
        scope_clause, scopes = self._in_clause(scope_ids)
        sql = f"SELECT * FROM ad_limits WHERE scope_id IN {scope_clause}"
        params: tuple[Any, ...] = scopes
        if ad_ids is not None:
            ad_clause, ads = self._in_clause(ad_ids)
            if not ads:
                return []
            sql += f" AND ad_id IN {ad_clause}"
            params += ads
        sql += " ORDER BY scope_id, ad_id, effective_on, reported_on, limit_id"
        rows = self._query("limits", sql, params)
        for row in rows:
            row["reported_by_cutoff"] = row["reported_on"] <= as_of
            row["effective_by_cutoff"] = row["effective_on"] <= as_of
            row["available_as_of"] = row["reported_by_cutoff"] and row["effective_by_cutoff"]
        return rows

    def get_ads(self, ad_ids: Iterable[str]) -> list[dict[str, Any]]:
        clause, ids = self._in_clause(ad_ids)
        return self._query("ads", f"SELECT * FROM ads WHERE ad_id IN {clause} ORDER BY ad_id", ids)

    def get_campaign_ads(self, campaign_id: str) -> list[dict[str, Any]]:
        return self._query(
            "ads",
            "SELECT * FROM ads WHERE campaign_id = ? ORDER BY ad_id",
            (campaign_id,),
        )

    def get_ab_tests(self, delivery_ids: Iterable[str], *, as_of: str) -> list[dict[str, Any]]:
        date.fromisoformat(as_of)
        clause, ids = self._in_clause(delivery_ids)
        return self._query(
            "ab_tests",
            f"SELECT * FROM ab_tests WHERE delivery_id IN {clause} AND reported_on <= ? ORDER BY comparison_id, arm_id, delivery_id",
            (*ids, as_of),
        )

    def get_video_segments(self, delivery_ids: Iterable[str], *, as_of: str) -> list[dict[str, Any]]:
        date.fromisoformat(as_of)
        clause, ids = self._in_clause(delivery_ids)
        return self._query(
            "video_segments",
            f"SELECT * FROM video_segment_metrics WHERE delivery_id IN {clause} AND reported_on <= ? ORDER BY segment_report_id",
            (*ids, as_of),
        )

    def resolve_media(self, media_path: str) -> Path:
        """Resolve a catalog path while preventing traversal outside dataset/media."""
        media_root = (self.dataset_dir / "media").resolve()
        candidate = (self.dataset_dir / media_path).resolve()
        try:
            candidate.relative_to(media_root)
        except ValueError as exc:
            raise ValueError("Creative path escapes the media directory") from exc
        if not candidate.is_file():
            raise FileNotFoundError("Creative asset is unavailable")
        return candidate

    def get_case_evidence(self, case_id: str, *, samples: bool = False) -> dict[str, Any] | None:
        request = self.get_request(case_id, samples=samples)
        if request is None:
            return None
        as_of = request["as_of"]
        scopes = self.get_scopes(case_id)
        scope_ids = [scope["scope_id"] for scope in scopes]
        deliveries = self.get_deliveries(scope_ids, as_of=as_of)
        delivery_ids = [delivery["delivery_id"] for delivery in deliveries]
        ad_ids = sorted({delivery["ad_id"] for delivery in deliveries})
        return {
            "request": request,
            "brief": self.get_brief(request["campaign_id"]),
            "scopes": scopes,
            "deliveries": deliveries,
            "outcome_reports": self.get_outcome_reports(delivery_ids, as_of=as_of),
            "secondary_reports": self.get_secondary_reports(delivery_ids, as_of=as_of),
            "ad_limits": self.get_ad_limits(scope_ids, as_of=as_of),
            "ads": self.get_ads(ad_ids),
            "ab_tests": self.get_ab_tests(delivery_ids, as_of=as_of),
            "video_segments": self.get_video_segments(delivery_ids, as_of=as_of),
        }
