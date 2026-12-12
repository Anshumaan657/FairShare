"""Select varied model-judgement pilots from request language, without fixed IDs."""

from __future__ import annotations

import re
from typing import Any


SLOT_REQUIREMENT = re.compile(
    r"\b(?:test slot|slot quotes?|test inventory|approved slot|trial slot|"
    r"comparison requires at least|media per arm|minimum media)\b", re.IGNORECASE
)
MODEL_JUDGEMENT = re.compile(
    r"\b(?:image|video|creative|asset|artwork|caption|clip|thumbnail|visual|"
    r"compare|comparison|a/b|test|inspect|signed|restriction|handoff)\b", re.IGNORECASE
)


def request_complexity(row: dict[str, Any]) -> tuple[int, int, str]:
    """A stable, case-ID-agnostic priority for constraint-dense requests."""
    question = str(row.get("question", ""))
    score = 0
    score += 4 * len(re.findall(r"\b(?:test slot|slot quote|per arm|capacity|review days|settle(?:s|d) by|setup fee)\b", question, re.I))
    score += 3 * len(re.findall(r"\b(?:reservation|block|signed|full[- ]budget|at most one|no partial)\b", question, re.I))
    score += 3 * len(re.findall(r"\b(?:pending|settled|as of|reported by|return ceiling|no-show|protect|limit)\b", question, re.I))
    score += 2 * len(re.findall(r"\b(?:image|video|creative|caption|visual|edit|treatment|control)\b", question, re.I))
    score += 2 * len(re.findall(r"\b(?:market|placement|scope|region|country|city|audience)\b", question, re.I))
    score += min(8, len(question) // 180)
    score += 2 if row.get("objective") == "net_value" else 0
    score += 1 if row.get("objective") == "max_confirmed_outcomes" else 0
    return score, len(question), str(row.get("case_id", ""))


def _score(row: dict[str, Any]) -> int:
    question = str(row.get("question", ""))
    return (3 if re.search(r"\b(?:image|video|clip|thumbnail|visual|artwork)\b", question, re.I) else 0) \
        + (2 if re.search(r"\b(?:a/b|comparison|compare|test)\b", question, re.I) else 0) \
        + (1 if re.search(r"\b(?:signed|eligible|restriction|handoff|inventory)\b", question, re.I) else 0)


def select_pilots(requests: list[dict[str, Any]], *, total: int = 10, slots: int = 4) -> dict[str, Any]:
    if total < 2 or slots < 1 or slots >= total:
        raise ValueError("Pilot selection needs at least two cases and a nonzero slot subset")
    ordered = [row for row in requests if MODEL_JUDGEMENT.search(str(row.get("question", "")))]
    slot_rows = [row for row in ordered if SLOT_REQUIREMENT.search(str(row.get("question", "")))]
    if len(slot_rows) < slots:
        raise ValueError(f"Only {len(slot_rows)} request-language slot cases found; need {slots}")
    slot_rows.sort(key=lambda row: (-_score(row), str(row.get("campaign_id", "")), str(row.get("case_id", ""))))
    selected_slots: list[dict[str, Any]] = []
    used_campaigns: set[str] = set()
    while len(selected_slots) < slots:
        candidate = next((row for row in slot_rows if row not in selected_slots
                          and (str(row.get("campaign_id", "")) not in used_campaigns
                               or all(str(other.get("campaign_id", "")) in used_campaigns for other in slot_rows))), None)
        if candidate is None:
            break
        selected_slots.append(candidate)
        used_campaigns.add(str(candidate.get("campaign_id", "")))

    chosen = list(selected_slots)
    objectives = sorted({str(row.get("objective", "")) for row in ordered if row.get("objective")})
    for objective in objectives:
        if not any(row.get("objective") == objective for row in chosen):
            candidates = [row for row in ordered if row not in chosen and row.get("objective") == objective]
            candidates.sort(key=lambda row: (-_score(row), str(row.get("campaign_id", "")), str(row.get("case_id", ""))))
            candidate = next((row for row in candidates if str(row.get("campaign_id", "")) not in used_campaigns),
                             candidates[0] if candidates else None)
            if candidate:
                chosen.append(candidate)
                used_campaigns.add(str(candidate.get("campaign_id", "")))
    while len(chosen) < total:
        counts = {objective: sum(row.get("objective") == objective for row in chosen) for objective in objectives}
        slot_count = sum(bool(SLOT_REQUIREMENT.search(str(row.get("question", "")))) for row in chosen)
        candidates = [row for row in ordered if row not in chosen
                      and (slot_count < slots or not SLOT_REQUIREMENT.search(str(row.get("question", ""))))]
        if not candidates:
            candidates = [row for row in ordered if row not in chosen]
        if not candidates:
            raise ValueError("Not enough question-specific model-judgement requests for the pilot")
        candidates.sort(key=lambda row: (counts.get(str(row.get("objective")), 0),
                                         0 if str(row.get("campaign_id", "")) in used_campaigns else 1,
                                         -_score(row), str(row.get("case_id", ""))))
        candidate = candidates[0]
        chosen.append(candidate)
        used_campaigns.add(str(candidate.get("campaign_id", "")))

    non_slot = next((row for row in chosen if row not in selected_slots), None)
    if non_slot is None:
        raise ValueError("Pilot did not select a non-slot request")
    two_cases = [selected_slots[0], non_slot]
    return {
        "two": [{"case_id": row["case_id"], "objective": row.get("objective"),
                 "slot_requirement": bool(SLOT_REQUIREMENT.search(str(row.get("question", ""))))}
                for row in two_cases],
        "ten": [{"case_id": row["case_id"], "objective": row.get("objective"),
                 "slot_requirement": bool(SLOT_REQUIREMENT.search(str(row.get("question", ""))))}
                 for row in chosen],
    }
