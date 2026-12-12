from pathlib import Path

from evaluation.pilot_selection import select_pilots
from fairshare.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[3]


def test_current_scored_requests_supply_dynamic_varied_pilot_and_four_slot_cases():
    selected = select_pilots(EvidenceStore(ROOT).list_requests())
    assert len(selected["two"]) == 2
    assert len(selected["ten"]) == 10
    assert sum(item["slot_requirement"] for item in selected["ten"]) >= 4
    assert len({item["objective"] for item in selected["ten"]}) == 3
    assert all(item["case_id"] for item in selected["ten"])
