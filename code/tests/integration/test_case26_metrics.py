from pathlib import Path

from fairshare.metrics import aggregate_metrics
from fairshare.store import EvidenceStore


ROOT = Path(__file__).resolve().parents[3]


def test_case_26_metrics_follow_cutoff_and_pool_count_evidence():
    store = EvidenceStore(ROOT)
    evidence = store.get_case_evidence("case_26", samples=True)
    request = evidence["request"]

    def aggregate(ad_id, scope_id):
        deliveries = [
            item for item in evidence["deliveries"]
            if item["ad_id"] == ad_id and item["scope_id"] == scope_id
        ]
        delivery_ids = {item["delivery_id"] for item in deliveries}
        return aggregate_metrics(
            deliveries,
            [item for item in evidence["outcome_reports"] if item["delivery_id"] in delivery_ids],
            [item for item in evidence["secondary_reports"] if item["delivery_id"] in delivery_ids],
            success_event=request["success_event"],
            secondary_metric=request["secondary_metric"],
            secondary_operator=request["secondary_operator"],
            secondary_limit=request["secondary_limit_pct"],
            objective=request["objective"],
            as_of=request["as_of"],
        )

    florida = aggregate("ad_120", "scope_70")
    california = aggregate("ad_120", "scope_113")
    pending = aggregate("ad_117", "scope_113")
    assert florida.primary.value == 4.5
    assert florida.secondary.value == 5.88
    assert california.primary.value == 4.82
    assert california.secondary.value == 5.56
    assert pending.primary.status == "confirmed"
    assert pending.secondary.status == "pending"
