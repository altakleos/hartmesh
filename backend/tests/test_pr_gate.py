import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def gate():
    spec = importlib.util.spec_from_file_location("pr_results", ROOT / "scripts/check_pr_results.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docs_gate_requires_lint_and_rejects_unexpected_skips(gate):
    lanes = {"backend": "false", "compose": "false", "frontend": "false", "docker": "false", "specialized": "[]"}
    jobs = gate.expected_results(lanes, {"example.yml"})
    assert jobs["lint"] == "success"
    assert jobs["backend-unit-tests"] == jobs["example"] == "skipped"
    gate.check_results(lanes, {"example.yml"}, {name: {"result": result} for name, result in jobs.items()})
    for result in ("failure", "cancelled", "skipped"):
        actual = {name: {"result": value} for name, value in jobs.items()}
        actual["lint"]["result"] = result
        with pytest.raises(ValueError):
            gate.check_results(lanes, {"example.yml"}, actual)


def test_full_gate_rejects_missing_jobs_or_invalid_scope(gate):
    lanes = dict.fromkeys(("backend", "compose", "frontend", "docker"), "true") | {"specialized": '["*"]'}
    expected = gate.expected_results(lanes, {"windows.yml"})
    assert set(expected.values()) == {"success"}
    actual = {key: {"result": result} for key, result in expected.items() if key != "windows"}
    with pytest.raises(ValueError):
        gate.check_results(lanes, {"windows.yml"}, actual)
    for overrides in ({"compose": ""}, {"specialized": "null"}, {"specialized": '["unknown.yml"]'}):
        with pytest.raises(ValueError):
            gate.expected_results(lanes | overrides, {"windows.yml"})


def test_gate_accounts_for_every_selected_workflow(gate):
    manifest = json.loads((ROOT / ".github/pr-check-paths.json").read_text())
    workflow = yaml.load((ROOT / ".github/workflows/pr-gate.yml").read_text(), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    final = jobs["gate"]
    assert "github.event.pull_request.draft && 'Draft preview'" in final["name"]
    assert "github.event_name == 'merge_group' || needs.scope.outputs.queue == 'true'" in final["name"]
    assert "&& 'Queue gate' || 'PR gate'" in final["name"]
    assert "needs.scope.outputs.lint_backend" in jobs["lint"]["with"]["backend"]
    assert "needs.scope.outputs.lint_frontend" in jobs["lint"]["with"]["frontend"]
    assert final["if"].startswith("always() &&")
    assert "needs.scope.result != 'success'" in final["steps"][0]["if"]
    assert 'git show "$BASE_SHA:scripts/check_pr_results.py"' in final["steps"][-1]["run"]
    assert set(final["needs"]) == jobs.keys() - {"gate"}
    lanes = dict.fromkeys(("backend", "compose", "frontend", "docker"), "true") | {"specialized": '["*"]'}
    assert gate.expected_results(lanes, set(manifest)).keys() == set(final["needs"])
    for name in manifest:
        assert jobs[Path(name).stem]["uses"] == "./.github/workflows/" + name
    for job in jobs.values():
        if "uses" in job:
            called = yaml.load((ROOT / job["uses"]).read_text(), Loader=yaml.BaseLoader)
            assert "workflow_call" in called["on"]
            assert "pull_request" not in called["on"]
