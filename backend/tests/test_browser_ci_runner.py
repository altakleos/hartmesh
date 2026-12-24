"""Host browser CI installs the locked runtime and verifies it before tests."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from support.ci_paths import trigger_paths

ROOT = Path(__file__).resolve().parents[2]
BROWSER_JOBS = [
    ("e2e-tests.yml", "e2e-tests"),
    ("replay-e2e.yml", "fullstack-replay-render"),
]


def _browser_job(workflow, job):
    config = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))
    return config["jobs"][job]


def _chromium_probe(steps):
    return next(step for step in steps if step.get("id") == "chromium")


def test_each_browser_project_has_its_own_time_limit():
    job = _browser_job("e2e-tests.yml", "browser-project")
    assert job["timeout-minutes"] == "${{ matrix.minutes }}"
    limits = {entry["name"]: entry["minutes"] for entry in job["strategy"]["matrix"]["include"]}
    # The slowest measured part took 14.4 minutes, and on 2026-12-21 a runner's Ubuntu mirror
    # took 16 minutes to install the browser's system packages. A slow runner must not cut a
    # suite off before its last tests.
    assert limits == dict.fromkeys(["chromium-phone-1", "chromium-phone-2", "webkit-phone-1", "webkit-phone-2", "webkit-phone-3", "webkit-phone-4", "webkit-desktop-1", "webkit-desktop-2"], 40)
    assert _browser_job("e2e-tests.yml", "e2e-tests")["timeout-minutes"] == 50


def test_the_parts_of_each_browser_project_cover_it_once_and_report_apart():
    job = _browser_job("e2e-tests.yml", "browser-project")
    entries = job["strategy"]["matrix"]["include"]
    parts = {}
    for entry in entries:
        index, total = map(int, entry["shard"].split("/"))
        parts.setdefault(entry["project"], []).append((index, total))
    # Every part of 1/N to N/N is there once. A missing part would leave its tests out of every run.
    assert {project: sorted(found) for project, found in parts.items()} == {project: [(n, len(found)) for n in range(1, len(found) + 1)] for project, found in parts.items()}
    assert set(parts) == {"chromium-phone", "webkit-phone", "webkit-desktop"}
    assert job["name"] == "${{ matrix.name }}"
    run = next(step["run"] for step in job["steps"] if "pnpm exec playwright test" in step.get("run", ""))
    assert "--project=${{ matrix.project }}" in run and "--shard=${{ matrix.shard }}" in run and "--workers=${{ matrix.workers }}" in run
    # A runner has four cores, and the browsers share them with the product server. WebKit failed tests with four workers.
    assert {(entry["project"], entry["browser"], entry["workers"]) for entry in entries} == {("chromium-phone", "chromium", 3), ("webkit-phone", "webkit", 2), ("webkit-desktop", "webkit", 2)}
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["with"]["name"] == "playwright-report-${{ matrix.name }}"


def test_the_desktop_shards_cover_the_suite_once():
    job = _browser_job("e2e-tests.yml", "e2e-tests")
    shards = job["strategy"]["matrix"]["shard"]
    # The whole project, not a phone project whose name starts the same.
    (step,) = [step for step in job["steps"] if "--project=chromium" in step.get("run", "").split()]
    words = step["run"].split()
    assert shards == list(range(1, len(shards) + 1))
    shard = words.index("--shard=${{")
    assert words[shard : shard + 3] == ["--shard=${{", "matrix.shard", f"}}}}/{len(shards)}"] and "--workers=3" in words
    # The jobs of the sign-in suites run no part of the suite, so the parts stay whole.
    assert job["strategy"]["matrix"]["include"] == [{"shard": name} for name in ("sign-in", "services-1", "services-2", "slack-app-1", "slack-app-2")]
    assert step["if"] == "${{ matrix.shard != 'sign-in' && !startsWith(matrix.shard, 'services') && !startsWith(matrix.shard, 'slack-app') }}"


def test_the_sign_in_suites_run_in_jobs_of_their_own_and_nowhere_else():
    job = _browser_job("e2e-tests.yml", "e2e-tests")
    # Each takes minutes; beside a part of the suite it made that job the last to finish.
    halves = {"playwright.service-connections.config.ts": "services", "playwright.slack-app.config.ts": "slack-app"}
    for config, name in {"playwright.auth.config.ts": None, **halves}.items():
        (step,) = [step for step in job["steps"] if config in step.get("run", "")]
        where = f"startsWith(matrix.shard, '{name}')" if name else "matrix.shard == 'sign-in'"
        assert step["if"] == f"${{{{ !cancelled() && {where} && steps.chromium.outcome == 'success' }}}}"
        if name:
            # In two halves of its tests, so of one file too, and still one test after another.
            assert f'--shard="${{PART#{name}-}}/2"' in step["run"] and step["env"]["PART"] == "${{ matrix.shard }}"
            suite = (ROOT / "frontend-hm" / config).read_text(encoding="utf-8")
            assert "fullyParallel: true," in suite and "workers: 1," in suite


@pytest.mark.parametrize(("workflow", "job"), BROWSER_JOBS)
def test_browser_ci_installs_locked_product_playwright(workflow, job):
    browser_job = _browser_job(workflow, job)
    assert browser_job["runs-on"] == "ubuntu-26.04"
    assert "container" not in browser_job
    lock = yaml.safe_load((ROOT / "frontend-hm/pnpm-lock.yaml").read_text(encoding="utf-8"))
    assert lock["importers"]["."]["devDependencies"]["@playwright/test"]["version"]
    steps = browser_job["steps"]
    deps = next(i for i, step in enumerate(steps) if step.get("run") == "pnpm install --frozen-lockfile")
    install = next(i for i, step in enumerate(steps) if step.get("run") == 'bash "$GITHUB_WORKSPACE/scripts/install_browser.sh" pnpm exec playwright install chromium --with-deps')
    assert deps < install
    assert steps[deps]["working-directory"] == steps[install]["working-directory"] == "frontend-hm"


@pytest.mark.parametrize(("workflow", "job"), BROWSER_JOBS)
def test_browser_ci_verifies_chromium_before_running_tests(workflow, job):
    steps = _browser_job(workflow, job)["steps"]
    probe = _chromium_probe(steps)
    assert probe["working-directory"] == "frontend-hm"
    assert "await chromium.launch()" in probe["run"]
    assert "await browser.close()" in probe["run"]
    tests = [i for i, step in enumerate(steps) if "pnpm exec playwright test" in step.get("run", "")]
    assert tests, "The browser job must execute tests"
    install = next(i for i, step in enumerate(steps) if "playwright install chromium" in step.get("run", ""))
    assert install < steps.index(probe) < min(tests)


@pytest.mark.parametrize(("workflow", "job"), BROWSER_JOBS)
def test_auth_recovery_requires_a_working_browser(workflow, job):
    steps = _browser_job(workflow, job)["steps"]
    probe = _chromium_probe(steps)
    auth = next(
        step
        for step in steps
        if any(
            name in step.get("run", "")
            for name in (
                "playwright.auth.config.ts",
                "playwright.gateway-auth.config.ts",
            )
        )
    )
    assert f"steps.{probe['id']}.outcome == 'success'" in auth["if"]
    assert "!cancelled()" in auth["if"]
    if workflow == "e2e-tests.yml":
        assert "matrix.shard == 'sign-in'" in auth["if"]


@pytest.mark.parametrize(("workflow", "job"), BROWSER_JOBS)
def test_browser_ci_uses_and_verifies_host_python(workflow, job):
    steps = _browser_job(workflow, job)["steps"]
    setup = next(i for i, step in enumerate(steps) if step.get("uses", "").startswith("actions/setup-python@"))
    assert steps[setup]["with"]["python-version"] == "3.12"
    sync = next(i for i, step in enumerate(steps) if "uv sync" in step.get("run", ""))
    verify = next(i for i, step in enumerate(steps) if 'uv run --no-sync python -c "import ssl, sqlite3"' == step.get("run"))
    assert setup < sync < verify < steps.index(_chromium_probe(steps))


def test_connection_gateway_changes_run_the_settings_browser_journey():
    workflow = "e2e-tests.yml"
    for event in ("pull_request", "push"):
        assert {
            "backend/app/connections/**",
            "backend/tests/support/service_*.py",
            "backend/tests/support/provider_app*.py",
            "backend/app/channels/slack*.py",
            "backend/app/gateway/routers/slack_app.py",
            "backend/tests/support/slack_*.py",
            "backend/tests/support/sign_in_service_stub.py",
            "backend/tests/support/mcp_endpoint_stubs.py",
            "backend/packages/harness/deerflow/tools/builtins/suggest_connection_tool.py",
        } <= set(trigger_paths(workflow, event))
    job = _browser_job(workflow, "e2e-tests")
    checks = [step for step in job["steps"] if "playwright.service-connections.config.ts" in step.get("run", "")]
    assert len(checks) == 1
    assert checks[0]["working-directory"] == "frontend-hm"
    assert checks[0]["if"] == "${{ !cancelled() && startsWith(matrix.shard, 'services') && steps.chromium.outcome == 'success' }}"
    assert [{"shard": "services-1"}, {"shard": "services-2"}] == [entry for entry in job["strategy"]["matrix"]["include"] if entry["shard"].startswith("services")]


@pytest.mark.parametrize(("workflow", "job"), BROWSER_JOBS)
@pytest.mark.parametrize("failure", [None, "launch", "close"])
def test_committed_chromium_probe_propagates_browser_failures(workflow, job, failure, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is unavailable; static browser workflow checks still apply")
    program = _chromium_probe(_browser_job(workflow, job)["steps"])["run"]
    assert program.startswith("node <<'NODE'\n") and program.endswith("NODE\n")
    javascript = program.removeprefix("node <<'NODE'\n").removesuffix("NODE\n")
    package = tmp_path / "node_modules/@playwright/test"
    package.mkdir(parents=True)
    package.joinpath("index.js").write_text(
        """
exports.chromium = { async launch() {
  console.log('launch');
  if (process.env.PROBE_FAILURE === 'launch') throw new Error('launch refused');
  return { async close() {
    console.log('close');
    if (process.env.PROBE_FAILURE === 'close') throw new Error('close refused');
  }};
}};
""",
        encoding="utf-8",
    )
    env = {**os.environ, "PROBE_FAILURE": failure or ""}
    result = subprocess.run(
        [node, "-"],
        input=javascript,
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.stdout.splitlines() == (["launch"] if failure == "launch" else ["launch", "close"])
    assert (result.returncode == 0) is (failure is None)
    if failure:
        assert f"{failure} refused" in result.stderr


@pytest.mark.parametrize("config", sorted((ROOT / "frontend-hm").glob("playwright*.config.ts")), ids=lambda path: path.name)
def test_browser_suites_run_against_a_built_frontend(config):
    # The development server's pages take no input until its reload socket has sent
    # them data, so a socket that is blocked or cut leaves them dead for good.
    source = config.read_text(encoding="utf-8")
    assert not re.search(r"\bnext(\.js)? dev\b|\bpnpm (run )?dev\b", source)
