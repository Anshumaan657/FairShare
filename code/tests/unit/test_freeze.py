import json

import pytest

from fairshare.freeze import assert_manifest, manifest_for, write_manifest


def test_freeze_manifest_accepts_only_same_model_and_prompt_fingerprint(tmp_path):
    path = tmp_path / "freeze.json"
    saved = write_manifest(path, "gemini-free/gemini-3.5-flash-lite@endpoint")
    assert saved == manifest_for("gemini-free/gemini-3.5-flash-lite@endpoint")
    assert json.loads(path.read_text())["prompt_sha256"] == saved["prompt_sha256"]
    assert_manifest(path, "gemini-free/gemini-3.5-flash-lite@endpoint")
    with pytest.raises(ValueError, match="differs"):
        assert_manifest(path, "other-provider/other-model@endpoint")


def test_full_run_freeze_gate_requires_a_ten_case_manifest(tmp_path):
    with pytest.raises(ValueError, match="complete the ten-case pilot"):
        assert_manifest(tmp_path / "absent.json", "model")
