"""Read-only CI measurements use initial attempts, including later recoveries."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def report():
    spec = importlib.util.spec_from_file_location("pr_ci_report", ROOT / "scripts/pr_ci_report.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preview_reports_every_omitted_failure_even_on_recovery(report):
    jobs = [
        {"name": "scope / Classify PR paths", "steps": [{"name": "Preview integration scope", "conclusion": "success"}, {"name": "Preview UI scope", "conclusion": "skipped"}]},
        {"name": "backend-unit-tests / backend-unit-tests (3)", "conclusion": "failure"},
        {"name": "docker-acceptance / example", "conclusion": "failure"},
        {"name": "PR gate", "conclusion": "failure"},
    ]
    assert report.preview(jobs) == "integration"
    assert report.omitted_failures(jobs) == ["backend-unit-tests"]
    jobs[0]["steps"][0]["conclusion"] = "skipped"
    jobs[0]["steps"][1]["conclusion"] = "success"
    assert report.omitted_failures(jobs) == ["backend-unit-tests", "docker-acceptance"]
    assert report.omitted_failures(jobs[1:]) == []


def test_report_distinguishes_retry_signal_from_cancelled_work(report, capsys):
    runs = [{"id": 7, "run_attempt": 2, "conclusion": "success", "created_at": "2026-12-04T00:00:00Z", "updated_at": "2026-12-04T01:00:00Z"}, {"id": 8, "conclusion": "cancelled"}]
    jobs = [
        {"name": "scope / Classify PR paths", "steps": [{"name": "Preview UI scope", "conclusion": "success"}]},
        {"name": "compose-instances / Compose bundle (storage-agents)", "conclusion": "failure"},
        {"name": "PR gate", "conclusion": "failure"},
    ]
    pages = {"actions/runs/7/attempts/1/jobs?per_page=100": {"jobs": jobs, "total_count": 3}, "actions/runs/8/attempts/1/jobs?per_page=100": {"jobs": [], "total_count": 0}}
    report.summarize(runs, pages.__getitem__, "owner/repo")
    result = capsys.readouterr().out
    assert "60.0 min" in result
    assert "Cancelled runs | 1" in result
    assert "compose-instances" in result and "actions/runs/7/attempts/1" in result
    assert "PR gate |" not in result
    assert "Recovered" in result and "UI" in result


def test_incomplete_job_list_is_never_reported_as_clear(report):
    with pytest.raises(ValueError, match="Incomplete"):
        report.summarize([{"id": 7, "conclusion": "failure", "run_attempt": 1}], lambda _: {"total_count": 2, "jobs": []}, "owner/repo")


def test_weekly_summary_reads_metadata_without_running_pr_code():
    path = ROOT / ".github/workflows/pr-ci-report.yml"
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"actions": "read", "contents": "read"}
    assert "scripts/pr_ci_report.py" in path.read_text()
    assert "download-artifact" not in path.read_text()


def test_cancelled_run_can_already_have_a_failure_but_cannot_prove_safe_omission(report, capsys):
    jobs = [
        {"name": "scope / Classify PR paths", "steps": [{"name": "Preview integration scope", "conclusion": "success"}]},
        {"name": "backend-unit-tests / backend-unit-tests (12)", "conclusion": "failure"},
        {"name": "backend-unit-tests / backend-unit-tests (13)", "conclusion": "cancelled"},
    ]
    report.summarize([{"id": 12, "conclusion": "cancelled"}], lambda _: {"jobs": jobs, "total_count": 3}, "owner/repo")
    result = capsys.readouterr().out
    assert "backend-unit-tests" in result and "runs/12/attempts/1" in result
    assert "integration preview runs | 0" in result


def test_shard_report_compares_cost_and_failure_counts_without_parameter_values(report, tmp_path, capsys):
    xml = tmp_path / "shard.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_telegram_buttons" name="test_press[sqlite-private]" time="1.5"/>'
        '<testcase classname="tests.test_telegram_buttons" name="test_press[postgres-private]" time="2.5"><failure/></testcase>'
        '<testcase classname="tests.test_telegram_buttons" name="test_skipped" time="0"><skipped/></testcase>'
        '<testcase classname="tests.test_scheduler" name="test_tick" time="1"><error/></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    report.shard_summary([xml])
    summary = capsys.readouterr().out
    assert "Telegram | 3 | 1 | 1 | 4.0 | 80.0%" in summary
    assert "Other | 1 | 0 | 1 | 1.0 | 20.0%" in summary
    assert "private" not in summary


@pytest.mark.parametrize("errors", [1, 3])
def test_report_retries_transient_metadata_reads_but_never_hides_a_missing_page(report, monkeypatch, errors):
    import subprocess

    calls = []

    def request(command, **kwargs):
        calls.append(command)
        if len(calls) <= errors:
            raise subprocess.CalledProcessError(1, command, stderr=b"gh: Server Error (HTTP 502)")
        return b'{"jobs":[]}'

    monkeypatch.setattr(report.subprocess, "check_output", request)
    monkeypatch.setattr(report.time, "sleep", lambda seconds: None)
    if errors == 3:
        with pytest.raises(subprocess.CalledProcessError):
            report.read_page("owner/repo", "actions/runs")
    else:
        assert report.read_page("owner/repo", "actions/runs") == {"jobs": []}
    assert calls == [["gh", "api", "repos/owner/repo/actions/runs"]] * min(errors + 1, 3)


def test_admission_cannot_inflate_success_or_hide_group_retries(report, capsys):
    common = {"conclusion": "success", "created_at": "2026-12-04T00:00:00Z", "updated_at": "2026-12-04T00:02:00Z"}
    runs = [
        common | {"id": 10, "event": "pull_request", "run_attempt": 1},
        common | {"id": 11, "event": "merge_group", "run_attempt": 2, "updated_at": "2026-12-04T01:00:00Z"},
    ]
    admission = [{"name": "Queue gate", "conclusion": "success"}, {"name": "scope / Classify PR paths", "steps": [{"name": "Queue admission", "conclusion": "success"}]}]
    group = [{"name": "Queue gate", "conclusion": "failure"}, {"name": "backend-unit-tests / backend-unit-tests (12)", "conclusion": "failure"}]
    pages = {"actions/runs/10/attempts/1/jobs?per_page=100": {"jobs": admission, "total_count": 2}, "actions/runs/11/attempts/1/jobs?per_page=100": {"jobs": group, "total_count": 2}}
    report.summarize(runs, pages.__getitem__, "owner/repo")
    result = capsys.readouterr().out
    assert "Successful runs | 1" in result and "Successful gate median | 60.0 min" in result
    assert "Admission median | 2.0 min" in result and "backend-unit-tests (12)" in result
    assert "- Queue gate" not in result


def test_the_queue_watcher_is_not_a_dependency_of_the_gate(report, capsys):
    workflow = yaml.safe_load((ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8"))
    assert workflow["jobs"]["fail-fast"]["name"] in report.AGGREGATES
    run = {"id": 1, "event": "merge_group", "run_attempt": 1, "conclusion": "success", "created_at": "2026-12-01T00:00:00+00:00", "updated_at": "2026-12-01T00:31:00+00:00"}
    times = {"created_at": "2026-12-01T00:00:00+00:00", "conclusion": "success", "steps": []}
    jobs = [
        {"name": "lint / lint-backend", "started_at": "2026-12-01T00:03:00+00:00", "completed_at": "2026-12-01T00:30:00+00:00"} | times,
        {"name": "Stop at the first failed job", "started_at": "2026-12-01T00:20:00+00:00", "completed_at": "2026-12-01T00:30:10+00:00"} | times,
    ]
    report.summarize([run], lambda endpoint: {"jobs": jobs, "total_count": 2}, "owner/repo")
    assert "first-pass successes | 3.0 min" in capsys.readouterr().out


def test_weekly_inventory_includes_both_events(report, monkeypatch):
    events = []

    def page(repo, endpoint):
        events.append(endpoint.split("event=")[1].split("&")[0])
        return {"workflow_runs": [], "total_count": 0}

    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(report, "read_page", page)
    report.main()
    assert sorted(events) == ["merge_group", "pull_request"]
