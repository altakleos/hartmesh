"""Qualification and selection for the optional Telegram integration matrix."""

import importlib.util
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
SCRIPT = ROOT / "scripts/telegram_ci.py"


@pytest.fixture
def policy():
    spec = importlib.util.spec_from_file_location("telegram_ci", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_reviewed_telegram_modules_can_be_deferred(policy):
    modules = policy.extended_modules()
    assert "test_telegram_digest_items" in modules
    for name in (
        "token_pattern",
        "work_refusal_decisions",
        "binding_constraint_race",
        "work_result_recovery",
        "supervisor",
        "work_worker",
        "missing_permission",
        "start_review_reply",
        "closed_assignment_prompts",
        "closed_assignment_proof",
        "closed_assignment_reopens",
        "account_data",
        "ci",
    ):
        assert f"test_telegram_{name}" not in modules


@pytest.mark.parametrize("text", ["", "../test_telegram_bad", "test_other", "test_telegram_absent", "test_telegram_one\ntest_telegram_one", "test_telegram_one -x", "test_telegram_*"])
def test_bad_manifest_cannot_emit_pytest_options(policy, tmp_path, text):
    manifest = tmp_path / "manifest"
    manifest.write_text(text, encoding="utf-8")
    (tmp_path / "test_telegram_one.py").touch()
    with pytest.raises(ValueError):
        policy.extended_modules(manifest, tmp_path)


def test_real_pytest_collects_helpers_and_runs_the_exact_complement_once(policy, tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_telegram_digest_items.py").write_text("value = 42\ndef test_deferred(): assert False\n", encoding="utf-8")
    (tests / "test_telegram_digest_items_extra.py").write_text("from test_telegram_digest_items import value\ndef test_imported(): assert value == 42\n", encoding="utf-8")
    (tests / "test_telegram_future.py").write_text("def test_future(): pass\n", encoding="utf-8")
    (tests / "test_other.py").write_text("def test_other(): pass\n", encoding="utf-8")
    # The unit shards split by file, as `make test-shard` does. A file left to the
    # other shard is not collected here and can still be imported.
    (tests / "conftest.py").write_text("from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect  # noqa: F401\n", encoding="utf-8")
    (tmp_path / ".test_durations").write_text("{}", encoding="utf-8")
    names = []
    for shard in ("1", "2"):
        report = tmp_path / f"{shard}.xml"
        env = {**os.environ, "PYTEST_ADDOPTS": policy.options(), "PYTHONPATH": str(ROOT / "backend/tests")}
        subprocess.run([sys.executable, "-m", "pytest", "-q", "--file-shard", f"{shard}/2", f"--junitxml={report}", "tests"], check=True, cwd=tmp_path, env=env)
        names.extend(case.attrib["name"] for case in ET.parse(report).iter("testcase"))
    assert sorted(names) == ["test_future", "test_imported", "test_other"]


def test_a_product_ui_source_change_leaves_out_every_telegram_module_that_cannot_read_the_repository(policy, tmp_path):
    for name in ("test_telegram_reader", "test_telegram_behaviour", "test_telegram_other_behaviour", "test_other"):
        (tmp_path / f"{name}.py").touch()
    assert policy.repository_options(tmp_path, ("test_telegram_reader",)) == "--ignore=tests/test_telegram_behaviour.py --ignore=tests/test_telegram_other_behaviour.py"
    # A reader that was renamed or removed, or a module that is not a regular file, fails the job.
    for readers in ((), ("test_telegram_absent",), ("test_telegram_reader", "test_telegram_absent")):
        with pytest.raises(ValueError):
            policy.repository_options(tmp_path, readers)
    (tmp_path / "test_telegram_link.py").symlink_to(tmp_path / "test_other.py")
    with pytest.raises(ValueError):
        policy.repository_options(tmp_path, ("test_telegram_reader",))


def test_every_telegram_module_that_reads_the_checkout_stays_in_the_reduced_backend_run(policy):
    # A product UI source file reaches a backend test only when the test reads the checkout
    # outside backend/. These are the ways a test module here finds that checkout.
    reads_the_checkout = re.compile(r"parents\[[2-9]\]|\.parent\.parent\.parent|rev-parse|ls-files|show-toplevel|frontend")
    readers = {path.stem for path in (ROOT / "backend/tests").glob("test_telegram_*.py") if reads_the_checkout.search(path.read_text(encoding="utf-8"))}
    assert readers == set(policy.REPOSITORY_READERS), "List a Telegram test module that reads the checkout in REPOSITORY_READERS of scripts/telegram_ci.py"
    ignored = set(policy.repository_options().split())
    assert not ignored & {f"--ignore=tests/{name}.py" for name in readers}
    assert len(ignored) > 400 and all(re.fullmatch(r"--ignore=tests/test_telegram_[a-z0-9_]+\.py", option) for option in ignored)


def test_no_strict_io_test_reads_the_product_ui_source():
    # The reduced backend run has no strict I/O suite. That holds only while none of its tests can see the product UI.
    readers = sorted(path.name for path in (ROOT / "backend/tests/blocking_io").rglob("*.py") if re.search(r"frontend[-_]hm", path.read_text(encoding="utf-8")))
    assert readers == [], "A strict I/O test that reads frontend-hm needs the strict I/O suite back in the reduced backend run"


def test_no_test_left_out_of_the_reduced_run_reads_the_product_ui_source_through_a_helper(policy):
    tests = ROOT / "backend/tests"
    helpers = [*tests.glob("_*.py"), *(tests / "support").rglob("*.py")]
    reading = {path.stem for path in helpers if re.search(r"frontend[-_]hm", path.read_text(encoding="utf-8"))}
    # The Compose helper makes an empty directory of that name. A helper that reads the UI belongs here too.
    assert reading == {"compose"}
    uses_one = re.compile(rf"^\s*(?:from|import)\b.*\b(?:{'|'.join(sorted(reading))})\b", re.MULTILINE)
    kept = {f"{name}.py" for name in policy.REPOSITORY_READERS}
    left_out = [path for path in tests.glob("test_telegram_*.py") if path.name not in kept] + [*(tests / "blocking_io").rglob("*.py")]
    users = sorted(path.name for path in [*left_out, *helpers] if uses_one.search(path.read_text(encoding="utf-8")))
    assert users == [], "Keep a test that reads frontend-hm through a helper in the reduced backend run"


def test_the_command_the_shards_run_prints_the_selection_it_is_asked_for(policy):
    def printed(*words):
        return subprocess.run([sys.executable, "-I", "scripts/telegram_ci.py", *words], check=True, cwd=ROOT, capture_output=True, text=True).stdout.strip()

    assert printed("--options") == policy.options() != policy.repository_options() == printed("--options", "repository")


def test_real_pytest_runs_the_reduced_selection_as_balanced_shards_of_the_kept_files(policy, tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    for name in ("test_alpha", "test_telegram_behaviour", "test_telegram_more_behaviour", "test_telegram_reader", "test_zulu"):
        (tests / f"{name}.py").write_text(f"def {name}(): pass\n", encoding="utf-8")
    (tests / "conftest.py").write_text("from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect  # noqa: F401\n", encoding="utf-8")
    (tmp_path / ".test_durations").write_text("{}", encoding="utf-8")
    names = []
    for shard in ("1", "2", "3"):
        report = tmp_path / f"{shard}.xml"
        env = {**os.environ, "PYTEST_ADDOPTS": policy.repository_options(tests, ("test_telegram_reader",)), "PYTHONPATH": str(ROOT / "backend/tests")}
        subprocess.run([sys.executable, "-m", "pytest", "-q", "--file-shard", f"{shard}/3", f"--junitxml={report}", "tests"], check=True, cwd=tmp_path, env=env)
        names.append([case.attrib["name"] for case in ET.parse(report).iter("testcase")])
    # The plan is made of the three kept files, so no shard is left holding only the files that were dropped.
    assert names == [["test_alpha"], ["test_telegram_reader"], ["test_zulu"]]


def test_shadow_reports_a_missed_failure_without_printing_parameter_data(policy, tmp_path, capsys):
    report = tmp_path / "shard.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_telegram_digest_items" name="test_input[private]" time="4"><error/></testcase>'
        '<testcase classname="tests.test_telegram_supervisor" name="test_conflict" time="1"><failure/></testcase>'
        '<testcase classname="tests.test_telegram_digest_items" name="test_skip" time="1"><skipped/></testcase>'
        '<testcase classname="tests.test_other" name="test_other" time="3"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    assert policy.report([report]) == 1
    text = capsys.readouterr().out
    assert "Extended | 1 | 1 | 1 | 4.0 | 50.0%" in text
    assert "Essential | 1 | 0 | 1 | 1.0 |" in text and "private" not in text


def test_ci_rollout_defaults_to_full_with_an_isolated_pilot_and_full_release():
    def workflow(name):
        return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)

    backend = workflow("backend-unit-tests.yml")
    assert backend["on"]["workflow_call"]["inputs"]["telegram_essential"]["default"] == "false"
    steps = backend["jobs"]["backend-unit-tests"]["steps"]
    selection = next(step for step in steps if step.get("id") == "telegram")
    assert "github.event_name == 'merge_group'" in selection["if"]
    assert "inputs.telegram_essential" in selection["if"] and "vars." not in selection["if"]
    decision = workflow("pr-check-scope.yml")["jobs"]["scope"]["outputs"]["telegram_essential"]
    assert "steps.plan.outputs.telegram_essential == 'true' && vars.HARTMESH_TELEGRAM_ESSENTIAL == 'v1'" in decision
    # The reduced backend run has its own switch, and contains the essential selection when both are on.
    reduced = workflow("pr-check-scope.yml")["jobs"]["scope"]["outputs"]["backend_repository"]
    assert reduced == "${{ steps.plan.outputs.backend_repository == 'true' && vars.HARTMESH_BACKEND_REPOSITORY == 'v1' }}"
    selected = workflow("pr-gate.yml")["jobs"]["backend-unit-tests"]["with"]
    assert selected["repository_only"] == "${{ needs.scope.outputs.backend_repository == 'true' }}"
    assert selected["telegram_essential"] == "${{ needs.scope.outputs.telegram_essential == 'true' && needs.scope.outputs.backend_repository != 'true' }}"
    assert "needs.scope.outputs.backend_repository != 'true'" in workflow("pr-gate.yml")["jobs"]["backend-blocking-io-tests"]["if"]
    assert "github.event_name == 'workflow_dispatch' && inputs.telegram_pilot" in selection["if"]
    assert "steps.telegram.outputs.options" in next(step for step in steps if step.get("run", "").startswith("make test-shard"))["env"]["PYTEST_ADDOPTS"]
    assert "telegram_essential" in workflow("pr-gate.yml")["jobs"]["backend-unit-tests"]["with"]
    assert "with" not in workflow("main-backend.yml")["jobs"]["regression"]
    release = workflow("container.yaml")["jobs"]
    assert "release-tests" in release["container"]["needs"]
    assert release["release-tests"]["uses"] == "./.github/workflows/backend-unit-tests.yml"
    assert "with" not in release["release-tests"]
    assert release["release-tests"]["if"] == "github.event_name == 'push'"
    assert "needs.release-tests.result == 'success'" in release["container"]["if"]
    assert "github.event_name == 'workflow_dispatch' && needs.release-tests.result == 'skipped'" in release["container"]["if"]


def test_budget_excludes_skips_and_extended_tests(tmp_path, policy, capsys):
    report = tmp_path / "shard.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_telegram_digest_items" time="120"/>'
        '<testcase classname="tests.test_telegram_supervisor" time="5"/>'
        '<testcase classname="tests.test_other" time="4"/>'
        '<testcase classname="tests.test_other" time="20"><skipped/></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    assert policy.report([report]) == 0
    assert "55.6%" in capsys.readouterr().out
