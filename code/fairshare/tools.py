"""Allowlisted, case-pinned read-only agent tools."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from .media import MediaInspector
from .store import EvidenceStore


MAX_TOOL_RESULT_CHARS = 16_000
MAX_TOOL_CALLS = 12
MAX_TOOLS_PER_TURN = 4


@dataclass(frozen=True)
class ToolResult:
    content: str
    source_ids: tuple[str, ...] = ()
    image_paths: tuple[Any, ...] = ()
    error: bool = False


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], ToolResult]

    def api_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self, definitions: list[ToolDefinition]):
        self.definitions = {item.name: item for item in definitions}
        self.calls = 0

    def schemas(self) -> list[dict[str, Any]]:
        return [definition.api_schema() for definition in self.definitions.values()]

    def execute(self, name: str, arguments: Any) -> ToolResult:
        if self.calls >= MAX_TOOL_CALLS:
            return ToolResult("Tool-call limit reached.", error=True)
        self.calls += 1
        definition = self.definitions.get(name)
        if definition is None:
            return ToolResult("Tool is not allowlisted for this case.", error=True)
        if not isinstance(arguments, dict):
            return ToolResult("Tool arguments must be a JSON object.", error=True)
        properties = definition.parameters.get("properties", {})
        required = set(definition.parameters.get("required", []))
        if set(arguments) - set(properties) or required - set(arguments):
            return ToolResult("Tool arguments do not match the allowlisted schema.", error=True)
        for key, value in arguments.items():
            schema = properties[key]
            if schema.get("type") == "string" and (
                not isinstance(value, str)
                or len(value) < int(schema.get("minLength", 0))
                or len(value) > int(schema.get("maxLength", 200))
            ):
                return ToolResult("Tool string argument is invalid or too long.", error=True)
        try:
            result = definition.handler(arguments)
        except (KeyError, TypeError, ValueError, FileNotFoundError) as exc:
            return ToolResult(f"Tool rejected request: {type(exc).__name__}.", error=True)
        except Exception as exc:
            return ToolResult(f"Tool failed: {type(exc).__name__}.", error=True)
        if len(result.content) > MAX_TOOL_RESULT_CHARS:
            try:
                data = json.loads(result.content)
                if isinstance(data, dict):
                    counts = {}
                    for key, value in data.items():
                        if isinstance(value, list) and len(value) > 12:
                            counts[key] = len(value)
                            data[key] = value[:12]
                    data["_tool_output_truncated"] = True
                    data["_tool_original_list_counts"] = counts
                    clipped = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                else:
                    clipped = result.content[: MAX_TOOL_RESULT_CHARS - 80] + " [truncated; query a narrower source]"
            except json.JSONDecodeError:
                clipped = result.content[: MAX_TOOL_RESULT_CHARS - 80] + " [truncated; query a narrower source]"
            if len(clipped) > MAX_TOOL_RESULT_CHARS:
                clipped = json.dumps({"_tool_output_truncated": True, "message": "Query a narrower source."})
            return ToolResult(clipped, result.source_ids, result.image_paths, result.error)
        return result


def _object_schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


class CaseToolset:
    def __init__(self, store: EvidenceStore, case_id: str, *, samples: bool = False, media_inspector: MediaInspector | None = None):
        self.store = store
        self.case_id = case_id
        self.samples = samples
        self.evidence = store.get_case_evidence(case_id, samples=samples)
        if self.evidence is None:
            raise KeyError("Request was not found")
        self.request = self.evidence["request"]
        self.media = media_inspector or MediaInspector(store)
        self.scopes = {row["scope_id"]: row for row in self.evidence["scopes"]}
        self.ads = {row["ad_id"]: row for row in store.get_campaign_ads(self.request["campaign_id"])}
        self.ads.update({row["ad_id"]: row for row in self.evidence["ads"]})

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    def _case_evidence(self, _: dict[str, Any]) -> ToolResult:
        source_ids = [self.case_id]
        source_ids.extend(row["scope_id"] for row in self.evidence["scopes"])
        source_ids.extend(row["delivery_id"] for row in self.evidence["deliveries"])
        source_ids.extend(row["ad_id"] for row in self.evidence["ads"])
        for record in self.evidence["ad_limits"]:
            source_ids.append(record["limit_id"])
        source_ids.extend(record["report_id"] for record in self.evidence["outcome_reports"])
        source_ids.extend(record["report_id"] for record in self.evidence["secondary_reports"])
        source_ids.extend(record["comparison_id"] for record in self.evidence["ab_tests"])
        source_ids.extend(record["segment_report_id"] for record in self.evidence["video_segments"])
        return ToolResult(self._json(self.evidence), tuple(sorted(set(source_ids))))

    def _brief(self, _: dict[str, Any]) -> ToolResult:
        brief = self.evidence["brief"]
        if brief is None:
            raise ValueError("Campaign brief unavailable")
        return ToolResult(brief["text"], (brief["source_id"],))

    def _performance(self, args: dict[str, Any]) -> ToolResult:
        ad_id, scope_id = args.get("ad_id"), args.get("scope_id")
        if ad_id not in self.ads or scope_id not in self.scopes:
            raise ValueError("Ad or scope is outside this request")
        deliveries = [row for row in self.evidence["deliveries"] if row["ad_id"] == ad_id and row["scope_id"] == scope_id]
        delivery_ids = {row["delivery_id"] for row in deliveries}
        results = {
            "deliveries": deliveries,
            "outcome_reports": [row for row in self.evidence["outcome_reports"] if row["delivery_id"] in delivery_ids],
            "secondary_reports": [row for row in self.evidence["secondary_reports"] if row["delivery_id"] in delivery_ids],
        }
        from .metrics import aggregate_metrics
        aggregate = aggregate_metrics(
            deliveries,
            results["outcome_reports"],
            results["secondary_reports"],
            success_event=self.request["success_event"],
            secondary_metric=self.request["secondary_metric"],
            secondary_operator=self.request["secondary_operator"],
            secondary_limit=self.request["secondary_limit_pct"],
            objective=self.request["objective"],
            as_of=self.request["as_of"],
            outcome_value_usd=self.request.get("outcome_value_usd"),
            incentive_cost_usd=self.request.get("incentive_cost_usd"),
        )
        results["aggregate_metrics"] = aggregate.to_json(ad_id, scope_id)
        results["aggregate_metric_warnings"] = list(aggregate.warnings)
        ids = [row["delivery_id"] for row in deliveries]
        ids += [row["report_id"] for row in results["outcome_reports"] + results["secondary_reports"]]
        return ToolResult(self._json(results), tuple(ids))

    def _limits(self, args: dict[str, Any]) -> ToolResult:
        ad_id, scope_id = args.get("ad_id"), args.get("scope_id")
        if ad_id not in self.ads or scope_id not in self.scopes:
            raise ValueError("Ad or scope is outside this request")
        rows = [row for row in self.evidence["ad_limits"] if row["ad_id"] == ad_id and row["scope_id"] == scope_id]
        return ToolResult(self._json(rows), tuple(row["limit_id"] for row in rows))

    def _creative(self, args: dict[str, Any]) -> ToolResult:
        ad_id, scope_id = args.get("ad_id"), args.get("scope_id")
        ad = self.ads.get(ad_id)
        if ad is None or (scope_id is not None and scope_id not in self.scopes):
            raise ValueError("Creative or scope is outside this request")
        asset = self.store.resolve_media(ad["media_path"]) if ad.get("media_path") else None
        deliveries = [row for row in self.evidence["deliveries"] if row["ad_id"] == ad_id and (scope_id is None or row["scope_id"] == scope_id)]
        delivery_ids = {row["delivery_id"] for row in deliveries}
        segments = [row for row in self.evidence["video_segments"] if row["delivery_id"] in delivery_ids]
        segments.sort(key=lambda row: (-(row.get("cta_clicks") or 0), row["segment_start_ms"], row["segment_report_id"]))
        selected_ranges = [(row["segment_start_ms"], row["segment_end_ms"]) for row in segments[:3]]
        previews = self.media.previews(ad["media_path"], segment_ranges_ms=selected_ranges) if asset else ()
        details = {
            "ad_id": ad_id,
            "ad_copy": ad.get("ad_copy"),
            "cta": ad.get("cta"),
            "media_path": ad.get("media_path"),
            "source_id": ad_id,
            "served_deliveries": [row["delivery_id"] for row in deliveries],
            "video_segments": segments[:3],
            "preview_frame_count": len(previews),
        }
        ids = [ad_id, *(row["segment_report_id"] for row in segments[:3]), *[row["delivery_id"] for row in deliveries]]
        return ToolResult(self._json(details), tuple(ids), previews)

    def _comparison(self, args: dict[str, Any]) -> ToolResult:
        comparison_id = args.get("comparison_id")
        rows = [row for row in self.evidence["ab_tests"] if row["comparison_id"] == comparison_id]
        if not rows:
            raise ValueError("Comparison is not available by this cutoff")
        return ToolResult(self._json(rows), tuple(sorted({row["comparison_id"] for row in rows} | {row["delivery_id"] for row in rows})))

    def registry(self) -> ToolRegistry:
        string_id = {"type": "string", "minLength": 1, "maxLength": 80}
        definitions = [
            ToolDefinition("get_case_evidence", "Retrieve cutoff-filtered evidence for this request only.", _object_schema({}), self._case_evidence),
            ToolDefinition("get_campaign_brief", "Retrieve this request's campaign brief.", _object_schema({}), self._brief),
            ToolDefinition("query_performance", "Retrieve deliveries and reports for an evidenced ad/scope pair.", _object_schema({"ad_id": string_id, "scope_id": string_id}, ["ad_id", "scope_id"]), self._performance),
            ToolDefinition("get_ad_limit_history", "Inspect all ad-specific cap/revision reasons for an evidenced ad/scope pair.", _object_schema({"ad_id": string_id, "scope_id": string_id}, ["ad_id", "scope_id"]), self._limits),
            ToolDefinition("inspect_creative", "Inspect the served copy, CTA, image or selected video segments for an evidenced ad.", _object_schema({"ad_id": string_id, "scope_id": string_id}, ["ad_id"]), self._creative),
            ToolDefinition("query_comparison", "Retrieve a completed A/B comparison available by as_of.", _object_schema({"comparison_id": string_id}, ["comparison_id"]), self._comparison),
        ]
        return ToolRegistry(definitions)
