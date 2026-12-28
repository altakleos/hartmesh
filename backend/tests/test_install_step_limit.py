"""A stuck dependency install fails in minutes, not at its job's time limit.

A step that only installs dependencies takes seconds. In every workflow the
pull request gate calls, it has its own limit.
"""

import re
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
LIMIT_MINUTES = 5
INSTALL = re.compile(r"(uv sync|pnpm install)( --?[\w-]+( [\w-]+)?)*")


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _only_installs(script: str) -> bool:
    commands = [line.strip() for line in script.splitlines() if line.strip() and not line.strip().startswith(("#", "cd "))]
    return bool(commands) and all(INSTALL.fullmatch(command) for command in commands)


def _install_steps():
    called = {job["uses"].rsplit("/", 1)[1] for job in _load("pr-gate.yml")["jobs"].values() if job.get("uses", "").startswith("./")}
    for name in sorted(called):
        for job_name, job in _load(name)["jobs"].items():
            for step in job.get("steps", []):
                if _only_installs(step.get("run", "")):
                    yield f"{name}: {job_name}: {step.get('name') or step['run'].strip()}", step


def test_every_install_step_the_gate_runs_has_its_own_limit():
    steps = dict(_install_steps())

    assert any(label.startswith("backend-unit-tests.yml: backend-unit-tests:") for label in steps)
    assert {label: step.get("timeout-minutes") for label, step in steps.items() if step.get("timeout-minutes") != LIMIT_MINUTES} == {}
