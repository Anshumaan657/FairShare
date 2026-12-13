import csv
import zipfile

from fairshare.scorer import OUTPUT_FIELDS
from package_submission import package_submission


def test_packager_checks_run_artifacts_and_excludes_local_secrets(tmp_path):
    code = tmp_path / "code"
    traces = code / "traces" / "final"
    traces.mkdir(parents=True)
    (code / "fairshare").mkdir()
    (code / "fairshare" / "module.py").write_text("value = 1\n", encoding="utf-8")
    (code / ".env.example").write_text("FAIRSHARE_API_KEY=\n", encoding="utf-8")
    (code / ".env").write_text("FAIRSHARE_API_KEY=private\n", encoding="utf-8")
    (code / ".cache").mkdir()
    (code / ".cache" / "temporary.bin").write_bytes(b"cache")
    (traces / "case_x.jsonl").write_text('{"event":"case_start"}\n', encoding="utf-8")
    (traces / "case_y.jsonl").write_text('{"event":"case_start"}\n', encoding="utf-8")
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    expected = ["case_x", "case_y", *(f"case_{index}" for index in range(498))]
    (dataset / "marketing_requests.csv").write_text("case_id\n" + "\n".join(expected) + "\n", encoding="utf-8")
    (tmp_path / "code.zip").write_bytes(b"previous archive")
    with (tmp_path / "output.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        for case_id in ("case_x", "case_y"):
            writer.writerow({"case_id": case_id, **{field: "[]" for field in OUTPUT_FIELDS if field.endswith("_json")},
                             "unallocated_budget_usd": "0.00", "rationale": "test"})
    evaluation_dir = code / "evaluation"
    evaluation_dir.mkdir()
    (evaluation_dir / "evaluation.md").write_text(
        "Requests: 2\nMissing: 0; extra: 0; duplicate: 0\n"
        "LLM judged cases: 1; code-only cases: 1\n"
        "- `case_x` — evidence True; reasoning True; decision True; LLM judge judged; LLM judge verdict.\n"
        "- `case_y` — evidence True; reasoning False; decision True; LLM judge not_run; code-only deterministic verdict; LLM unjudged.\n",
        encoding="utf-8")
    (evaluation_dir / "usage_report.md").write_text(
        "Total tokens: 2\nEstimated total cost: $0\nLLM judged cases: 1; code-only deterministic cases: 1\n", encoding="utf-8")
    (evaluation_dir / "sample_mismatches.md").write_text("Passed: 37/37\n", encoding="utf-8")

    result = package_submission(tmp_path, traces, expected_requests=2, allow_partial=True)
    backups = list(tmp_path.glob("code.zip.previous*"))
    assert any(path.read_bytes() == b"previous archive" for path in backups)
    with zipfile.ZipFile(result) as archive:
        names = set(archive.namelist())
    assert "fairshare/module.py" in names
    assert ".env.example" in names
    assert ".env" not in names
    assert ".cache/temporary.bin" not in names
    assert "traces/case_x.jsonl" in names
    assert "traces/case_y.jsonl" in names
