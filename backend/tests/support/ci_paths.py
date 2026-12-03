"""Resolve the actual path policy for specialized PR and push checks."""

import json
from pathlib import Path

import yaml

GITHUB = Path(__file__).resolve().parents[3] / ".github"


def trigger_paths(workflow_name: str, event: str) -> list[str]:
    workflow = yaml.load((GITHUB / "workflows" / workflow_name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    if event == "pull_request":
        assert "workflow_call" in workflow["on"]
        return json.loads((GITHUB / "pr-check-paths.json").read_text(encoding="utf-8"))[workflow_name]
    assert event == "push"
    return workflow["on"]["push"]["paths"]
