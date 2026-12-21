"""Browser installs in CI try again when a package source fails, and set aside the one that did."""

import json
import os
import re
import shutil
import signal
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


# The lock holder a stopped try leaves behind: in its own session, as apt runs as root under sudo, so
# the timeout cannot reach it. A stubborn one ignores SIGTERM. Its process group id goes to holder.pid.
HOLDER = {
    "plain": 'setsid "{flock}" "{lock}" "{sleep}" 30 < /dev/null > /dev/null 2>&1 &',
    "stubborn": 'setsid bash -c \'trap "" TERM; exec "{flock}" "{lock}" "{sleep}" 30\' < /dev/null > /dev/null 2>&1 &',
}

# fuser over /proc: -s finds whether any process holds one of the files, -k -SIGNAL signals each that does.
FAKE_FUSER = """#!/usr/bin/env bash
signal=KILL; kill=; files=()
for arg in "$@"; do case "$arg" in -s) ;; -k) kill=1 ;; -[A-Z]*) signal=${arg#-} ;; *) files+=("$arg") ;; esac; done
found=1
for file in "${files[@]}"; do
  for pid in $(find /proc/[0-9]*/fd -maxdepth 1 -lname "$file" 2>/dev/null | cut -d/ -f3 | sort -u); do
    found=0
    [ -z "$kill" ] || kill -"$signal" "$pid" 2>/dev/null || true
  done
done
exit "$found"
"""


def _run(tmp_path, *command, failures=0, attempts=None, stall=False, holder=None, **settings):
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
        + (
            f'if [ "$n" -eq 1 ]; then {HOLDER[holder].format(flock=shutil.which("flock"), lock=tmp_path / "lock", sleep=shutil.which("sleep"))}\n'
            f'echo $! > "{tmp_path / "holder.pid"}"\n'
            f'for _ in $(seq 1 100); do flock -n "{tmp_path / "lock"}" true || break; sleep 0.05; done\n'
            f'! flock -n "{tmp_path / "lock"}" true || exit 102\n'
            f'else flock -n "{tmp_path / "lock"}" true || exit 101; fi\n'
            if holder
            else ""
        )
        + (f'[ "$n" -gt 1 ] || exec "{shutil.which("sleep")}" 30\n' if stall else "")
        + f'[ "$n" -gt {failures} ] || exit 100\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = _env(INSTALL_BROWSER_APT_SOURCES=str(sources), INSTALL_BROWSER_SUDO=str(sudo), INSTALL_BROWSER_PAUSE="0")
    if attempts is not None:
        env["INSTALL_BROWSER_ATTEMPTS"] = str(attempts)
    env |= settings
    env = {key: value for key, value in env.items() if value is not None}
    try:
        result = subprocess.run(["bash", str(SCRIPT), *(command or (str(fake), "chromium", "--with-deps"))], env=env, capture_output=True, text=True, check=False, timeout=60)
    finally:
        held = tmp_path / "holder.pid"
        if held.exists():
            try:
                os.killpg(int(held.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass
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


def _dpkg(tmp_path):
    dpkg = tmp_path / "dpkg"
    dpkg.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    dpkg.chmod(0o755)
    return str(dpkg)


def _recovery(tmp_path, **settings):
    fuser = tmp_path / "fuser"
    fuser.write_text(FAKE_FUSER, encoding="utf-8")
    fuser.chmod(0o755)
    return {"INSTALL_BROWSER_TIMEOUT": "2", "INSTALL_BROWSER_LOCKS": str(tmp_path / "lock"), "INSTALL_BROWSER_FUSER": str(fuser), "INSTALL_BROWSER_DPKG": _dpkg(tmp_path)} | settings


HOLDS = pytest.mark.skipif(not (shutil.which("flock") and shutil.which("setsid")), reason="the lock holder needs flock and setsid")


@HOLDS
def test_a_stopped_try_stops_what_holds_the_locks_then_finishes_package_setup_then_tries_again(tmp_path):
    # On 2026-12-21 a mirror sent 83 kB/s. A stopped try leaves apt running as root, holding its locks.
    settings = _recovery(tmp_path)
    result, tries = _run(tmp_path, stall=True, holder="plain", **settings)
    # The second try found the lock free.
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=Browser install tried again::try 1 of 3 was stopped after 2s" in result.stdout
    assert "Stopping what still holds apt's locks (SIGTERM)" in result.stdout and "SIGKILL" not in result.stdout
    calls = (tmp_path / "sudo.log").read_text().splitlines()
    fuser, lock, dpkg = settings["INSTALL_BROWSER_FUSER"], settings["INSTALL_BROWSER_LOCKS"], settings["INSTALL_BROWSER_DPKG"]
    # Asked, stopped, asked until free, then package setup; nothing after it.
    assert calls[0] == f"{fuser} -s {lock}" and calls[1] == f"{fuser} -s -k -TERM {lock}"
    assert calls[-1] == f"env DEBIAN_FRONTEND=noninteractive timeout 120 {dpkg} --configure -a"
    assert set(calls[2:-1]) == {f"{fuser} -s {lock}"}


@HOLDS
def test_a_holder_that_ignores_sigterm_is_killed(tmp_path):
    result, tries = _run(tmp_path, stall=True, holder="stubborn", **_recovery(tmp_path, INSTALL_BROWSER_LOCK_WAIT="1"))
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "(SIGTERM)" in result.stdout and "Stopping what still holds apt's locks (SIGKILL)" in result.stdout


def test_without_a_holder_package_setup_is_still_finished(tmp_path):
    settings = _recovery(tmp_path)
    result, tries = _run(tmp_path, stall=True, **settings)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "Stopping" not in result.stdout
    assert (tmp_path / "sudo.log").read_text().splitlines()[-1].endswith(f"{settings['INSTALL_BROWSER_DPKG']} --configure -a")


def test_a_runner_without_fuser_says_so_and_still_finishes_package_setup(tmp_path):
    settings = _recovery(tmp_path, INSTALL_BROWSER_FUSER=str(tmp_path / "no-fuser"))
    result, tries = _run(tmp_path, stall=True, **settings)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=fuser missing::" in result.stdout
    assert (tmp_path / "sudo.log").read_text().splitlines()[-1].endswith(f"{settings['INSTALL_BROWSER_DPKG']} --configure -a")


def test_the_last_try_stopped_fails_the_job_and_says_so(tmp_path):
    result, tries = _run(tmp_path, stall=True, attempts=1, **_recovery(tmp_path))
    assert result.returncode == 124 and tries == 1
    assert "::error title=Browser install failed::1 tries, the last stopped after 2s" in result.stdout


def test_a_try_that_fails_on_its_own_leaves_the_locks_and_package_setup_alone(tmp_path):
    result, tries = _run(tmp_path, failures=1, **_recovery(tmp_path), GITHUB_ACTIONS="true")
    assert result.returncode == 0 and tries == 2 and not (tmp_path / "sudo.log").exists()


def test_a_developer_machine_runs_the_install_without_a_limit(tmp_path):
    # A timeout that only records that it was used.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "timeout").write_text(f'#!/usr/bin/env bash\necho used >> "{tmp_path / "limits"}"\nexit 125\n', encoding="utf-8")
    (bin_dir / "timeout").chmod(0o755)
    result, tries = _run(tmp_path, failures=1, PATH=f"{bin_dir}:{os.environ['PATH']}")
    assert result.returncode == 0 and tries == 2 and not (tmp_path / "limits").exists()


def test_a_developer_machine_that_asks_for_a_limit_is_not_asked_to_stop_anything(tmp_path):
    result, tries = _run(tmp_path, stall=True, INSTALL_BROWSER_TIMEOUT="2")
    assert result.returncode == 0 and tries == 2 and not (tmp_path / "sudo.log").exists()


def test_each_try_on_a_runner_is_limited_to_six_minutes_and_killed_thirty_seconds_later(tmp_path):
    # A timeout that records its settings, then runs the install.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "timeout").write_text(f'#!/usr/bin/env bash\necho "$1 $2 $3" >> "{tmp_path / "limits"}"\nshift 3\nexec "$@"\n', encoding="utf-8")
    (bin_dir / "timeout").chmod(0o755)
    result, tries = _run(tmp_path, failures=1, GITHUB_ACTIONS="true", PATH=f"{bin_dir}:{os.environ['PATH']}")
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert (tmp_path / "limits").read_text().splitlines() == ["-k 30 360"] * 2


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("INSTALL_BROWSER_ATTEMPTS", "three"),
        ("INSTALL_BROWSER_ATTEMPTS", "0"),
        ("INSTALL_BROWSER_PAUSE", "a while"),
        ("INSTALL_BROWSER_TIMEOUT", "0"),
        ("INSTALL_BROWSER_TIMEOUT", "6m"),
        ("INSTALL_BROWSER_LOCK_WAIT", "0"),
    ],
)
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
