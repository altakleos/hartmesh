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
    mirrors = tmp_path / "apt-mirrors.txt"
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
        # The mirror list as each try finds it.
        f'[ ! -e "{mirrors}" ] || cp "{mirrors}" "{tmp_path}/mirrors.$n"\n'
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
        + (f'[ "$n" -gt {int(stall)} ] || exec "{shutil.which("sleep")}" 30\n' if stall else "")
        + f'[ "$n" -gt {failures} ] || exit 100\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    env = _env(INSTALL_BROWSER_APT_SOURCES=str(sources), INSTALL_BROWSER_SUDO=str(sudo), INSTALL_BROWSER_PAUSE="0", INSTALL_BROWSER_RUNNER_MIRRORS=str(mirrors), INSTALL_BROWSER_CURL=str(tmp_path / "no-curl"))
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


def _apt(tmp_path, body=""):
    apt = tmp_path / "apt-get"
    apt.write_text(f"#!/usr/bin/env bash\n{body}", encoding="utf-8")
    apt.chmod(0o755)
    return str(apt)


def _repair(settings):
    return f"env DEBIAN_FRONTEND=noninteractive timeout -k 30 120 {settings['INSTALL_BROWSER_APT']} --fix-broken install -y --no-install-recommends"


def _recovery(tmp_path, **settings):
    fuser = tmp_path / "fuser"
    fuser.write_text(FAKE_FUSER, encoding="utf-8")
    fuser.chmod(0o755)
    return {"INSTALL_BROWSER_TIMEOUT": "2", "INSTALL_BROWSER_LOCKS": str(tmp_path / "lock"), "INSTALL_BROWSER_FUSER": str(fuser), "INSTALL_BROWSER_DPKG": _dpkg(tmp_path), "INSTALL_BROWSER_APT": _apt(tmp_path)} | settings


HOLDS = pytest.mark.skipif(not (shutil.which("flock") and shutil.which("setsid")), reason="the lock holder needs flock and setsid")


@HOLDS
def test_a_stopped_try_stops_what_holds_the_locks_then_repairs_the_packages_then_tries_again(tmp_path):
    # On 2026-12-21 a mirror sent 83 kB/s. A stopped try leaves apt running as root, holding its locks.
    settings = _recovery(tmp_path)
    result, tries = _run(tmp_path, stall=True, holder="plain", **settings)
    # The second try found the lock free.
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=Browser install tried again::try 1 of 3 was stopped after 2s" in result.stdout
    assert "Stopping what still holds apt's locks (SIGTERM)" in result.stdout and "SIGKILL" not in result.stdout
    calls = (tmp_path / "sudo.log").read_text().splitlines()
    fuser, lock, dpkg = settings["INSTALL_BROWSER_FUSER"], settings["INSTALL_BROWSER_LOCKS"], settings["INSTALL_BROWSER_DPKG"]
    # Asked, stopped, asked until free, then package setup and the repair; nothing after them.
    assert calls[0] == f"{fuser} -s {lock}" and calls[1] == f"{fuser} -s -k -TERM {lock}"
    assert calls[-2:] == [f"env DEBIAN_FRONTEND=noninteractive timeout 120 {dpkg} --configure -a", _repair(settings)]
    assert set(calls[2:-2]) == {f"{fuser} -s {lock}"}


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
    dpkg_call, repair = (tmp_path / "sudo.log").read_text().splitlines()[-2:]
    assert dpkg_call.endswith(f"{settings['INSTALL_BROWSER_DPKG']} --configure -a") and repair == _repair(settings)


def test_a_runner_without_fuser_says_so_and_still_finishes_package_setup(tmp_path):
    settings = _recovery(tmp_path, INSTALL_BROWSER_FUSER=str(tmp_path / "no-fuser"))
    result, tries = _run(tmp_path, stall=True, **settings)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=fuser missing::" in result.stdout
    dpkg_call, repair = (tmp_path / "sudo.log").read_text().splitlines()[-2:]
    assert dpkg_call.endswith(f"{settings['INSTALL_BROWSER_DPKG']} --configure -a") and repair == _repair(settings)


def test_packages_left_half_unpacked_are_repaired_before_the_next_try(tmp_path):
    # On 2026-12-27 a try was stopped while packages were being unpacked. dpkg --configure -a could not
    # finish them, and both later tries ended with "E: Unmet dependencies. Try 'apt --fix-broken install'".
    repaired, started = tmp_path / "repaired", tmp_path / "started"
    install = tmp_path / "refusing-install"
    install.write_text(
        f'#!/usr/bin/env bash\nif [ ! -e "{started}" ]; then : > "{started}"; exec "{shutil.which("sleep")}" 30; fi\n[ -e "{repaired}" ] || exit 100\n',
        encoding="utf-8",
    )
    install.chmod(0o755)
    settings = _recovery(tmp_path)
    _apt(tmp_path, f': > "{repaired}"\n')
    result, _ = _run(tmp_path, str(install), **settings)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("::warning title=Browser install tried again::") == 1


def test_a_repair_that_fails_leaves_the_next_try_to_run(tmp_path):
    settings = _recovery(tmp_path)
    _apt(tmp_path, "exit 100\n")
    result, tries = _run(tmp_path, stall=True, **settings)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=Packages not repaired::apt-get --fix-broken install failed" in result.stdout


def test_a_repair_that_fails_is_made_again_after_the_next_failed_try(tmp_path):
    # The try after a failed repair ends by itself, on the unmet dependencies, and is not stopped.
    repaired, started, asked = tmp_path / "repaired", tmp_path / "started", tmp_path / "asked"
    install = tmp_path / "refusing-install"
    install.write_text(
        f'#!/usr/bin/env bash\nif [ ! -e "{started}" ]; then : > "{started}"; exec "{shutil.which("sleep")}" 30; fi\n[ -e "{repaired}" ] || exit 100\n',
        encoding="utf-8",
    )
    install.chmod(0o755)
    settings = _recovery(tmp_path)
    # The first repair fails, as a download can.
    _apt(tmp_path, f'if [ ! -e "{asked}" ]; then : > "{asked}"; exit 100; fi\n: > "{repaired}"\n')
    result, _ = _run(tmp_path, str(install), **settings)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("::warning title=Browser install tried again::") == 2
    assert (tmp_path / "sudo.log").read_text().splitlines()[-1] == _repair(settings)


def test_the_repair_downloads_from_the_mirror_chosen_after_the_stop(tmp_path):
    mirrors = _mirrors(tmp_path)
    settings = _recovery(tmp_path)
    _apt(tmp_path, f'cp "{mirrors}" "{tmp_path}/mirrors.repair"\n')
    result, tries = _run(tmp_path, stall=True, INSTALL_BROWSER_APT_MIRRORS=str(mirrors), **settings)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert (tmp_path / "mirrors.repair").read_text() == _list(ARCHIVE, SECURITY)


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


def test_each_try_on_a_runner_is_limited_to_four_minutes_and_killed_thirty_seconds_later(tmp_path):
    # A timeout that records its settings, then runs the install.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "timeout").write_text(f'#!/usr/bin/env bash\necho "$1 $2 $3" >> "{tmp_path / "limits"}"\nshift 3\nexec "$@"\n', encoding="utf-8")
    (bin_dir / "timeout").chmod(0o755)
    result, tries = _run(tmp_path, failures=1, GITHUB_ACTIONS="true", PATH=f"{bin_dir}:{os.environ['PATH']}")
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert (tmp_path / "limits").read_text().splitlines() == ["-k 30 240"] * 2


AZURE = "http://azure.archive.ubuntu.com/ubuntu/"
ARCHIVE = "https://archive.ubuntu.com/ubuntu/"
SECURITY = "https://security.ubuntu.com/ubuntu/"
EC2 = "http://us-east-2.ec2.archive.ubuntu.com/ubuntu/"
US = "http://us.archive.ubuntu.com/ubuntu/"


def _list(*mirrors):
    return "".join(f"{uri}\tpriority:{n}\n" for n, uri in enumerate(mirrors, 1))


# The mirror list of the GitHub runner images (ubuntu-24.04 and ubuntu-26.04 are set up by one script).
IMAGE_LIST = _list(AZURE, ARCHIVE, SECURITY)


def _mirrors(tmp_path, text=IMAGE_LIST):
    mirrors = tmp_path / "apt-mirrors.txt"
    mirrors.write_text(text, encoding="utf-8")
    return mirrors


def _curl(tmp_path, speeds, together=0):
    """A curl that reports a speed for each mirror, in bytes a second.

    A speed with an exit status is (speed, status); a mirror that is not named refuses the connection.
    With ``together``, a mirror after the first answers only once that many are being asked at once.
    """
    cases = ""
    for uri, speed in speeds.items():
        speed, status = speed if isinstance(speed, tuple) else (speed, 0)
        cases += f'  "{uri}"dists/*) printf "%s" "{speed}"; status={status} ;;\n'
    wait = (
        f'if [[ "$url" != "{AZURE}"* ]]; then : > "{tmp_path}/asked.$$"\n'
        f'  for _ in $(seq 1 100); do [ "$(ls "{tmp_path}"/asked.* | wc -l)" -ge {together} ] && break; sleep 0.05; done\n'
        f'  [ "$(ls "{tmp_path}"/asked.* | wc -l)" -ge {together} ] || exit 7\nfi\n'
        if together
        else ""
    )
    curl = tmp_path / "curl"
    curl.write_text(
        f'#!/usr/bin/env bash\necho "$*" >> "{tmp_path / "curl.log"}"\nurl="${{@: -1}}"\n{wait}status=7\ncase "$url" in\n{cases}esac\nexit "$status"\n',
        encoding="utf-8",
    )
    curl.chmod(0o755)
    return str(curl)


def _asked(tmp_path):
    log = tmp_path / "curl.log"
    return [line.split()[-1].split("dists/")[0] for line in log.read_text().splitlines()] if log.exists() else []


def _measured(tmp_path, speeds, text=IMAGE_LIST, together=0, **settings):
    """A run on a runner whose install passes at once, with the mirrors giving these speeds."""
    mirrors = _mirrors(tmp_path, text)
    result, tries = _run(tmp_path, GITHUB_ACTIONS="true", INSTALL_BROWSER_CURL=_curl(tmp_path, speeds, together), **settings)
    assert result.returncode == 0 and tries == 1, result.stdout + result.stderr
    return result.stdout, mirrors.read_text()


def test_a_healthy_first_mirror_is_the_only_one_measured(tmp_path):
    output, after = _measured(tmp_path, {AZURE: "11200000"})
    assert after == IMAGE_LIST and _asked(tmp_path) == [AZURE]
    assert "Ubuntu mirrors: azure.archive.ubuntu.com 11.20 MB/s; using it" in output and "::warning" not in output
    # A few megabytes of a large index, for five seconds at most.
    (call,) = (tmp_path / "curl.log").read_text().splitlines()
    assert "-r 0-4194303" in call and "--max-time 5" in call and call.endswith("/Contents-amd64.gz")


def test_a_slow_first_mirror_gives_way_to_the_fastest_before_the_first_try(tmp_path):
    output, after = _measured(tmp_path, {AZURE: "90000", ARCHIVE: "400000", EC2: "10100000", US: "3800000"}, together=3)
    # The fastest first, two behind it, the slow one gone, security last.
    assert after == (tmp_path / "mirrors.1").read_text() == _list(EC2, US, ARCHIVE, SECURITY)
    assert sorted(_asked(tmp_path)) == sorted([AZURE, ARCHIVE, EC2, US])
    assert (
        "::warning title=Ubuntu mirror left::Ubuntu mirrors: azure.archive.ubuntu.com 0.09 MB/s, archive.ubuntu.com 0.40 MB/s, "
        "us-east-2.ec2.archive.ubuntu.com 10.10 MB/s, us.archive.ubuntu.com 3.80 MB/s; blacklisted azure.archive.ubuntu.com for this job; "
        "using us-east-2.ec2.archive.ubuntu.com"
    ) in output


def test_a_listed_mirror_that_could_not_be_measured_stays_behind_the_fastest(tmp_path):
    _, after = _measured(tmp_path, {AZURE: "90000", EC2: "10100000"})
    assert after == _list(EC2, ARCHIVE, SECURITY)


def test_when_all_are_slow_the_fastest_is_used_and_said_to_be(tmp_path):
    output, after = _measured(tmp_path, {AZURE: "90000", ARCHIVE: "400000", EC2: "200000", US: "100000"})
    assert after == _list(ARCHIVE, EC2, US, SECURITY)
    assert "all are under 2.00 MB/s; using archive.ubuntu.com" in output


def test_a_slow_first_mirror_is_never_replaced_by_a_slower_one(tmp_path):
    output, after = _measured(tmp_path, {AZURE: "900000", ARCHIVE: "4000", EC2: "200000", US: "900000"})
    assert after == IMAGE_LIST
    assert "none of the others is better, using azure.archive.ubuntu.com" in output


def test_a_mirror_that_sends_nothing_in_time_is_slow(tmp_path):
    # curl exits 28 when its time is up, with what it measured.
    _, after = _measured(tmp_path, {AZURE: ("0", 28), ARCHIVE: ("400000.500", 28)})
    assert after == _list(ARCHIVE, SECURITY)


@pytest.mark.parametrize(
    "speeds",
    [{}, {AZURE: ("0", 22), ARCHIVE: "9000000"}, {AZURE: "not a number", ARCHIVE: "9000000"}, {AZURE: "90000"}],
    ids=["nothing answers", "first refused", "no number", "only the slow one answers"],
)
def test_a_failed_measurement_changes_nothing(tmp_path, speeds):
    output, after = _measured(tmp_path, speeds)
    assert after == IMAGE_LIST and "Ubuntu mirror left" not in output


def test_without_curl_nothing_changes(tmp_path):
    mirrors = _mirrors(tmp_path)
    result, tries = _run(tmp_path, GITHUB_ACTIONS="true")
    assert result.returncode == 0 and tries == 1 and mirrors.read_text() == IMAGE_LIST, result.stdout + result.stderr
    assert "Ubuntu mirrors not measured: nothing could be fetched from azure.archive.ubuntu.com" in result.stdout


@pytest.mark.parametrize(
    "text",
    ["", "# nothing listed\n", "<html>not a list</html>\n" + IMAGE_LIST, f"{AZURE}\n{ARCHIVE}\n", _list(SECURITY)],
    ids=["empty", "comments only", "another format", "no priorities", "security only"],
)
def test_a_list_that_is_not_as_expected_is_not_measured(tmp_path, text):
    output, after = _measured(tmp_path, {AZURE: "90000", ARCHIVE: "9000000"}, text=text)
    assert after == text and _asked(tmp_path) == [] and "Ubuntu mirrors not measured:" in output


def test_security_is_never_measured_or_chosen(tmp_path):
    _, after = _measured(tmp_path, {AZURE: "90000", SECURITY: "99000000"})
    assert after == IMAGE_LIST and SECURITY not in _asked(tmp_path)


def test_the_best_priority_is_the_lowest_number_wherever_its_line_is(tmp_path):
    text = f"# priority:1 is tried first\n{SECURITY}\tpriority:3\n{ARCHIVE}\tpriority:2\n{AZURE}\tpriority:1\n"
    _, after = _measured(tmp_path, {AZURE: "90000", ARCHIVE: "9000000"}, text=text)
    assert after == _list(ARCHIVE, SECURITY)


def test_a_developer_machine_measures_and_changes_nothing(tmp_path):
    mirrors = _mirrors(tmp_path)
    result, tries = _run(tmp_path, INSTALL_BROWSER_CURL=_curl(tmp_path, {AZURE: "90000", ARCHIVE: "9000000"}))
    assert result.returncode == 0 and tries == 1 and mirrors.read_text() == IMAGE_LIST
    assert _asked(tmp_path) == [] and "mirror" not in result.stdout


def test_a_list_that_cannot_be_changed_leaves_the_install_to_run(tmp_path):
    refusing = tmp_path / "bin"
    refusing.mkdir()
    (refusing / "tee").write_text("#!/usr/bin/env bash\nexit 4\n", encoding="utf-8")
    (refusing / "tee").chmod(0o755)
    output, after = _measured(tmp_path, {AZURE: "90000", ARCHIVE: "9000000"}, PATH=f"{refusing}:{os.environ['PATH']}")
    assert after == IMAGE_LIST and "cannot be changed" in output


def _slow(tmp_path, stall=1, speeds=None, **settings):
    """A run whose first tries are stopped for time. Without speeds there is no curl."""
    curl = {} if speeds is None else {"INSTALL_BROWSER_CURL": _curl(tmp_path, speeds)}
    return _run(tmp_path, stall=stall, **_recovery(tmp_path, **({"INSTALL_BROWSER_APT_MIRRORS": str(tmp_path / "apt-mirrors.txt")} | curl | settings)))


def test_a_stopped_try_leaves_its_mirror_though_it_measured_well(tmp_path):
    mirrors = _mirrors(tmp_path)
    result, tries = _slow(tmp_path, speeds={AZURE: "11000000", ARCHIVE: "500000", EC2: "10000000"})
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert (tmp_path / "mirrors.1").read_text() == IMAGE_LIST
    assert (tmp_path / "mirrors.2").read_text() == mirrors.read_text() == _list(EC2, ARCHIVE, SECURITY)
    assert "blacklisted azure.archive.ubuntu.com for this job; using us-east-2.ec2.archive.ubuntu.com" in result.stdout
    # Root owns the list, so it is changed through sudo.
    assert f"tee {mirrors}" in (tmp_path / "sudo.log").read_text().splitlines()


def test_a_stopped_try_keeps_its_mirror_when_the_others_are_slow_and_slower(tmp_path):
    mirrors = _mirrors(tmp_path)
    result, tries = _slow(tmp_path, speeds={AZURE: "11000000", ARCHIVE: "500000"})
    assert result.returncode == 0 and tries == 2 and mirrors.read_text() == IMAGE_LIST, result.stdout + result.stderr


def test_a_mirror_that_was_left_is_not_taken_again(tmp_path):
    mirrors = _mirrors(tmp_path)
    result, tries = _slow(tmp_path, stall=2, speeds={AZURE: "11000000", ARCHIVE: "3000000", EC2: "10000000"})
    assert result.returncode == 0 and tries == 3, result.stdout + result.stderr
    assert (tmp_path / "mirrors.3").read_text() == mirrors.read_text() == _list(ARCHIVE, SECURITY)


def test_without_a_measurement_a_stopped_try_goes_on_to_the_next_listed_mirror_and_keeps_the_last(tmp_path):
    _mirrors(tmp_path)
    result, tries = _slow(tmp_path, stall=2)
    assert result.returncode == 0 and tries == 3, result.stdout + result.stderr
    assert (tmp_path / "mirrors.2").read_text() == (tmp_path / "mirrors.3").read_text() == _list(ARCHIVE, SECURITY)
    assert result.stdout.count("::warning title=Ubuntu mirror left::") == 1


def test_a_stopped_try_without_a_list_is_still_tried_again(tmp_path):
    result, tries = _slow(tmp_path)
    assert result.returncode == 0 and tries == 2, result.stdout + result.stderr
    assert "::warning title=Ubuntu mirror kept::" in result.stdout and not (tmp_path / "apt-mirrors.txt").exists()


def test_a_try_that_fails_on_its_own_keeps_the_mirrors(tmp_path):
    # A refused package source (403) ends the try by itself; apt already goes past a mirror that fails.
    mirrors = _mirrors(tmp_path)
    result, tries = _run(tmp_path, failures=2, GITHUB_ACTIONS="true", INSTALL_BROWSER_CURL=_curl(tmp_path, {AZURE: "11000000"}), **_recovery(tmp_path))
    assert result.returncode == 0 and tries == 3, result.stdout + result.stderr
    assert mirrors.read_text() == IMAGE_LIST and _asked(tmp_path) == [AZURE]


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
