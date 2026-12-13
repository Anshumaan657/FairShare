from fairshare.assembly import select_output_rows


def test_assembly_prefers_only_valid_model_rows_and_uses_fallback_for_remaining_ids():
    model = {"case_a": {"case_id": "case_a", "value": "model"}}
    fallback = {case_id: {"case_id": case_id, "value": "fallback"} for case_id in ("case_a", "case_b")}
    rows, sources = select_output_rows(model, fallback, {"case_a"}, {"case_a", "case_b"})
    assert [row["value"] for row in rows] == ["model", "fallback"]
    assert sources == {"case_a": "model", "case_b": "deterministic_fallback"}
