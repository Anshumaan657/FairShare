import importlib.util
from pathlib import Path


def test_resume_controller_can_be_imported_without_starting_a_run():
    path = Path(__file__).resolve().parents[2] / "resume_full_run.py"
    spec = importlib.util.spec_from_file_location("fairshare_resume_controller_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.run_full)
