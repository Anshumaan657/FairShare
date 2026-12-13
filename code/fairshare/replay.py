"""Revalidate genuine saved agent responses without repeating provider calls."""

from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any

from .agent import AgentResult, _applicable_limit_ids, _applicable_limit_links, _parse_final, _source_map
from .terms import validate_question_terms
from .tools import CaseToolset
from .tracing import TraceWriter, trace_filename


def restore_unaffected_judgments(original_audit: str | Path, checkpoint_dir: str | Path,
                                 trace_dir: str | Path) -> list[str]:
    """Revalidate genuine saved verdicts only when allocation and rationale match the original plan."""
    audit = json.loads(Path(original_audit).read_text(encoding="utf-8"))
    restored: list[str] = []
    for item in audit.get("cases", []):
        case_id = item.get("case_id")
        original = item.get("checkpoint", {})
        checkpoint = None
        for candidate in Path(checkpoint_dir).glob("*.json"):
            try:
                if json.loads(candidate.read_text(encoding="utf-8")).get("case_id") == case_id:
                    checkpoint = candidate
                    break
            except (OSError, json.JSONDecodeError):
                continue
        trace_path = Path(trace_dir) / trace_filename(str(case_id))
        if not checkpoint or not trace_path.is_file():
            continue
        current = json.loads(checkpoint.read_text(encoding="utf-8"))
        if any(current.get(field) != original.get(field) for field in ("allocations_json", "rationale")):
            continue
        events = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not any(event.get("event") == "judge_verdict_stale" for event in events):
            continue
        genuine = next((event for event in reversed(item.get("judge_links_before_replay", []))
                        if event.get("event") == "judge_batch_link"
                        and isinstance(event.get("verdict"), dict)
                        and event["verdict"].get("status") == "judged"
                        and all(type(event["verdict"].get(key)) is bool
                                for key in ("evidence", "reasoning", "decision"))), None)
        if genuine is None:
            continue
        decision = {key: current.get(key) for key in ("allocations_json", "rationale")}
        digest = hashlib.sha256(json.dumps(decision, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        TraceWriter(trace_dir, str(case_id)).append(
            "judge_verdict_restored", batch_id=genuine["batch_id"], verdict=genuine["verdict"],
            plan_sha256=digest, reason="Allocation and rationale match the archived judged plan.",
        )
        restored.append(str(case_id))
    return restored


def _validate_cited_objects(value: Any, sources: dict[str, str], name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(value, list):
        return [], [{"reason": f"{name} list is invalid"}]
    valid, rejected = [], []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            rejected.append({"index": index, "reason": f"{name} must be an object"})
            continue
        refs = item.get("source_ids", [])
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in sources for ref in refs):
            rejected.append({"index": index, "reason": f"{name} contains unknown or missing source IDs"})
            continue
        if len(json.dumps(item, ensure_ascii=False)) > 3000:
            rejected.append({"index": index, "reason": f"{name} exceeds size limit"})
            continue
        valid.append(item)
    return valid, rejected


def replay_final_response(
    toolset: CaseToolset,
    text: str,
    *,
    provider_name: str,
    model: str,
    turns: int,
    tool_calls: int,
    input_tokens: int,
    output_tokens: int,
) -> AgentResult:
    """Parse and validate the saved final model response against current evidence."""
    final = _parse_final(text)
    request = toolset.request
    sources = _source_map(toolset)
    validated = validate_question_terms(
        final.get("terms", []), sources=sources,
        known_ad_ids=set(toolset.ads), known_scope_ids=set(toolset.scopes),
        as_of=request["as_of"], decision_deadline=request["decision_deadline"],
        known_scope_markets={scope_id: "|".join(dict.fromkeys(
            str(row.get(key) or "") for key in ("region", "city", "country") if row.get(key)))
            for scope_id, row in toolset.scopes.items()},
        request_source_id=request["case_id"],
        applicable_limit_ids=_applicable_limit_ids(toolset.evidence, request["as_of"]),
        applicable_limit_links=_applicable_limit_links(toolset.evidence, request["as_of"]),
    )
    creative, rejected_creative = _validate_cited_objects(final.get("creative_recommendations", []), sources, "creative")
    comparisons, rejected_comparisons = _validate_cited_objects(final.get("comparisons", []), sources, "comparison")
    evidence_ids = final.get("evidence_source_ids", [])
    accepted_evidence = tuple(sorted({item for item in evidence_ids if isinstance(item, str) and item in sources})) \
        if isinstance(evidence_ids, list) else ()
    rationale = final.get("rationale", "")
    if not isinstance(rationale, str):
        rationale = ""
    return AgentResult(
        case_id=request["case_id"], valid_terms=tuple(validated["valid"]),
        rejected_terms=tuple(validated["rejected"]), creative_recommendations=tuple(creative),
        rejected_creative=tuple(rejected_creative), comparisons=tuple(comparisons),
        rejected_comparisons=tuple(rejected_comparisons), evidence_source_ids=accepted_evidence,
        rationale=rationale[:1200], turns=max(0, turns), tool_calls=max(0, tool_calls),
        input_tokens=max(0, input_tokens), output_tokens=max(0, output_tokens),
        estimated_cost_usd=0.0, provider=provider_name, model=model,
    )
