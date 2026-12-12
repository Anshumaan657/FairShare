import json
from pathlib import Path

from fairshare.store import EvidenceStore
from fairshare.tools import CaseToolset


ROOT = Path(__file__).resolve().parents[3]


def test_case26_tools_return_serializable_metrics_creative_and_case_scoped_evidence():
    store = EvidenceStore(ROOT)
    toolset = CaseToolset(store, "case_26", samples=True)
    registry = toolset.registry()
    performance = registry.execute("query_performance", {"ad_id": "ad_120", "scope_id": "scope_70"})
    assert not performance.error
    data = json.loads(performance.content)
    assert isinstance(data["aggregate_metrics"], dict)
    assert data["aggregate_metrics"]["ad_variant_id"] == "ad_120"
    assert data["aggregate_metrics"]["scope"]["scope_id"] == "scope_70"
    assert performance.source_ids

    creative = registry.execute("inspect_creative", {"ad_id": "ad_120", "scope_id": "scope_70"})
    assert not creative.error
    details = json.loads(creative.content)
    assert details["ad_id"] == "ad_120"
    assert details["source_id"] == "ad_120"

    outside = registry.execute("query_performance", {"ad_id": "ad_120", "scope_id": "scope_does_not_exist"})
    assert outside.error
    assert "ValueError" in outside.content
    assert "scope_does_not_exist" not in outside.content

