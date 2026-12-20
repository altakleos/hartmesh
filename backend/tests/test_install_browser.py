"""Browser installs in CI try again when a package source fails, and set aside the one that did."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/install_browser.sh"
INSTALL = re.compile(r"playwright(@\S+)?\s+install\b")
CALL = 'bash "$GITHUB_WORKSPACE/scripts/install_browser.sh" '


def _steps():
    """Every step of every workflow and composite action, with where it is."""
    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            for step in job.get("steps") or []:
                yield path.name, name, step
    for path in sorted((ROOT / ".github/actions").glob("**/action.y*ml")):
        for step in (yaml.safe_load(path.read_text(encoding="utf-8")).get("runs") or {}).get("steps") or []:
            yield str(path.relative_to(ROOT)), "action", step


def _installs(run):
    # A line continued with a backslash is one command.
    return [line.strip() for line in run.replace("\\\n", " ").splitlines() if INSTALL.search(line)]


def _install_lines():
    for place, job, step in _steps():
        for line in _installs(str(step.get("run", ""))):
            yield place, job, step, line


def test_every_browser_install_in_ci_goes_through_the_retrying_script():
    lines = list(_install_lines())
    # The suites that drive a browser: a workflow that adds one is held to the same rule.
    assert {place for place, _, _, _ in lines} >= {"e2e-tests.yml", "replay-e2e.yml", "docker-acceptance.yml", "file-browser-qualification.yml", "compose-instances.yml"}
    for place, job, step, line in lines:
        assert line.startswith(CALL) and len(line) > len(CALL), f"{place}:{job} installs a browser without the retrying script: {line}"
        assert "--with-deps" in line, f"{place}:{job}: {line}"
        assert "continue-on-error" not in step, f"{place}:{job}"


@pytest.mark.parametrize(
    "run",
    [
        "pnpm exec playwright install chromium --with-deps",
        "npx playwright@1.50 install chromium --with-deps",
        ".venv/bin/python -m playwright   install --with-deps chromium",
        "cd frontend-hm\npnpm exec playwright \\\n  install chromium --with-deps\n",
    ],
)
def test_every_spelling_of_an_install_is_found(run):
    (line,) = _installs(run)
    assert "install" in line and "--with-deps" in line


def test_a_change_to_the_script_runs_every_selected_workflow_that_calls_it():
    manifest = json.loads((ROOT / ".github/pr-check-paths.json").read_text(encoding="utf-8"))
    callers = {place for place, _, _, line in _install_lines() if line.startswith(CALL)}
    for workflow in sorted(callers & set(manifest)):
        assert "scripts/install_browser.sh" in manifest[workflow], workflow


def _env(**values):
    env = {key: value for key, value in os.environ.items() if not key.startswith("INSTALL_BROWSER_") and key != "GITHUB_ACTIONS"}
    return env | values


def _run(tmp_path, *command, failures=0, attempts=None, **settings):
    counter = tmp_path / "tries"
    sources = tmp_path / "sources.list.d"
    # Root owns the real lists, so the rename goes through sudo. This stand-in records the call.
    sudo = tmp_path / "sudo"
    sudo.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{tmp_path / "sudo.log"}"\nexec "$@"\n', encoding="utf-8")
    sudo.chmod(0o755)
    fake = tmp_path / "install"
    # The install fails while a Microsoft list is still read, as apt did.
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'n=$(( $(cat "{counter}" 2>/dev/null || echo 0) + 1 ))\necho "$n" > "{counter}"\necho "args: $*"\n'
        f'for list in "{sources}"/microsoft-prod.list "{sources}"/microsoft.sources; do [ ! -e "$list" ] || exit 99; done\n'
        f'[ "$n" -gt {failures} ] || exit 100\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = _env(INSTALL_BROWSER_APT_SOURCES=str(sources), INSTALL_BROWSER_SUDO=str(sudo), INSTALL_BROWSER_PAUSE="0")
    if attempts is not None:
        env["INSTALL_BROWSER_ATTEMPTS"] = str(attempts)
    env |= settings
    env = {key: value for key, value in env.items() if value is not None}
    result = subprocess.run(["bash", str(SCRIPT), *(command or (str(fake), "chromium", "--with-deps"))], env=env, capture_output=True, text=True, check=False)
    tries = int(counter.read_text()) if counter.exists() else 0
    return result, tries


def test_a_failed_install_is_tried_again_and_passes_when_a_later_try_does(tmp_path):
    result, tries = _run(tmp_path, failures=2)
    assert result.returncode == 0 and tries == 3, result.stdout + result.stderr
    assert result.stdout.count("::warning title=Browser install tried again::") == 2
    # The command keeps its own arguments.
    assert result.stdout.count("args: chromium --with-deps") == 3


def test_an_install_that_keeps_failing_fails_the_job_with_its_own_status(tmp_path):
    result, tries = _run(tmp_path, failures=99)
    assert result.returncode == 100 and tries == 3
    assert "::error title=Browser install failed::3 tries, last exit status 100" in result.stdout


def test_an_install_that_passes_runs_once(tmp_path):
    result, tries = _run(tmp_path)
    assert result.returncode == 0 and tries == 1 and "::warning" not in result.stdout


@pytest.mark.parametrize("attempts", [1, 2])
def test_the_number_of_tries_is_a_limit(tmp_path, attempts):
    result, tries = _run(tmp_path, failures=99, attempts=attempts)
    assert result.returncode == 100 and tries == attempts


def _lists(tmp_path):
    sources = tmp_path / "sources.list.d"
    sources.mkdir()
    (sources / "microsoft-prod.list").write_text("deb [arch=amd64] https://packages.microsoft.com/ubuntu/26.04/prod resolute main\n", encoding="utf-8")
    (sources / "microsoft.sources").write_text("Types: deb\nURIs: https://packages.microsoft.com/repos/code\n", encoding="utf-8")
    (sources / "ubuntu.sources").write_text("Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\n", encoding="utf-8")
    (sources / "mixed.list").write_text("# deb https://packages.microsoft.com/repos/old stable main\ndeb http://archive.ubuntu.com/ubuntu resolute main\n", encoding="utf-8")
    (sources / "notes.txt").write_text("deb https://packages.microsoft.com/repos/code stable main\n", encoding="utf-8")
    (sources / "other.list").write_text("deb https://learn.microsoft.com/ubuntu resolute main\n", encoding="utf-8")
    (sources / "noted.sources").write_text("X-Note: packages.microsoft.com is not used here\nTypes: deb\nURIs: http://archive.ubuntu.com/ubuntu\n", encoding="utf-8")
    return sources


def test_the_microsoft_lists_are_set_aside_before_the_install_and_no_other(tmp_path):
    sources = _lists(tmp_path)
    result, tries = _run(tmp_path)
    # The fake install fails while either Microsoft list is still there.
    assert result.returncode == 0 and tries == 1, result.stdout + result.stderr
    # A list that names the host only in a comment, another Microsoft host, and a file apt does not read, stay.
    assert sorted(path.name for path in sources.iterdir()) == ["microsoft-prod.list.disabled", "microsoft.sources.disabled", "mixed.list", "noted.sources", "notes.txt", "other.list", "ubuntu.sources"]
    # Each rename went through sudo.
    assert sorted((tmp_path / "sudo.log").read_text().splitlines()) == sorted(f"mv {sources / name} {sources / name}.disabled" for name in ("microsoft-prod.list", "microsoft.sources"))


def test_a_ci_runner_sets_its_own_lists_aside(tmp_path):
    sources = _lists(tmp_path)
    # The runner's folder, here a temporary one, is used on GitHub Actions without being named.
    result, tries = _run(tmp_path, attempts=1, INSTALL_BROWSER_APT_SOURCES=None, INSTALL_BROWSER_RUNNER_SOURCES=str(sources), GITHUB_ACTIONS="true")
    assert result.returncode == 0 and tries == 1, result.stdout + result.stderr
    assert not (sources / "microsoft-prod.list").exists() and (sources / "microsoft-prod.list.disabled").exists()


def test_a_developer_machine_keeps_its_lists(tmp_path):
    sources = _lists(tmp_path)
    # The same folder is left alone anywhere but on a CI runner.
    result, tries = _run(tmp_path, attempts=1, INSTALL_BROWSER_APT_SOURCES=None, INSTALL_BROWSER_RUNNER_SOURCES=str(sources))
    assert tries == 1 and result.returncode == 99
    assert not (tmp_path / "sudo.log").exists() and (sources / "microsoft-prod.list").exists()


def test_a_field_name_in_another_case_still_counts(tmp_path):
    sources = tmp_path / "sources.list.d"
    sources.mkdir()
    (sources / "microsoft.sources").write_text("types: deb\nuris: https://packages.microsoft.com/repos/code\n", encoding="utf-8")
    result, tries = _run(tmp_path)
    assert result.returncode == 0 and tries == 1 and (sources / "microsoft.sources.disabled").exists()


@pytest.mark.parametrize(("name", "value"), [("INSTALL_BROWSER_ATTEMPTS", "three"), ("INSTALL_BROWSER_ATTEMPTS", "0"), ("INSTALL_BROWSER_PAUSE", "a while")])
def test_a_setting_that_is_not_a_number_is_refused_before_anything_runs(tmp_path, name, value):
    result, tries = _run(tmp_path, **{name: value})
    assert result.returncode == 2 and tries == 0 and "must be" in result.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root renames in a read-only folder")
def test_a_list_that_cannot_be_set_aside_leaves_the_install_to_run(tmp_path):
    sources = _lists(tmp_path)
    sources.chmod(0o555)
    try:
        result, tries = _run(tmp_path, failures=99, attempts=1)
    finally:
        sources.chmod(0o755)
    assert result.stdout.count("::warning title=Package list kept::") == 2
    # The install ran, and failed as apt would with the list still there.
    assert tries == 1 and result.returncode == 99


def test_without_a_source_folder_the_install_still_runs(tmp_path):
    result, tries = _run(tmp_path)
    assert result.returncode == 0 and tries == 1


def test_a_call_without_a_command_is_refused(tmp_path):
    result = subprocess.run(["bash", str(SCRIPT)], env=_env(), capture_output=True, text=True, check=False)
    assert result.returncode == 2 and "usage:" in result.stderr
