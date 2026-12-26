"""What a person reads of a scheduled run's stored error.

A run's error is copied from the run record. An earlier release wrote a failed model call's own text
there (the model provider's words, which can quote a masked key), and an error of the code around a
run is still written as its text. A session other than an administrator's reads only the errors the
host writes and the tasks page knows; any other reads as none, which the page tells as a failure it
cannot explain. An administrator's session reads every error as stored.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient

from app.gateway.auth.models import User
from app.gateway.routers import scheduled_tasks
from deerflow.mcp.service_questions import NOBODY_THERE, unattended_error, unattended_stop_reason
from deerflow.models.call_failures import UNANSWERED, sentence
from deerflow.persistence.scheduled_task_runs.finalization import AGENT_STOP_LAST_ERROR_PREFIX, AUTO_PAUSE_LAST_ERROR, STOPPED_EARLY_ERROR
from deerflow.scheduler import host_notes
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX

RAW = "Error code: 401 - Incorrect API key provided: sk-proj-****************************abcd."
OTHER = "could not read /srv/example/settings.yaml"
KNOWN = [
    host_notes.RUN_ERROR_RESTARTED,
    host_notes.RUN_ERROR_INTERRUPTED,
    STOPPED_EARLY_ERROR,
    AUTO_PAUSE_LAST_ERROR,
    f"{AGENT_STOP_LAST_ERROR_PREFIX}run-7",
    f"{UNSCHEDULABLE_ERROR_PREFIX}the cron field has 6 parts",
    "the task did not finish within 2 hours; execution retirement was unconfirmed at timeout",
    "blocked:run_failed",
    "no_verdict",
    "conversation not found",
    UNANSWERED,
    sentence("rejected_request", "large"),
]


class TaskRepo:
    def __init__(self, task):
        self.task = task
        self.latest_error = RAW

    async def get(self, task_id, *, user_id):
        return self.task

    async def list_by_user(self, user_id):
        return [self.task]

    async def list_by_user_and_thread(self, user_id, thread_id):
        return [self.task]

    async def words_beside(self, tasks):
        return tasks

    async def automatic_runs_used_for(self, ids):
        return {}

    async def active_run_status_for(self, ids):
        return {}

    async def get_active_run_status(self, task_id):
        return None

    async def latest_scheduled_run_for(self, ids):
        return {self.task["id"]: {"id": "run-latest", "status": "failed", "error": self.latest_error}}


class RunRepo:
    def __init__(self, runs):
        self.runs = runs

    async def list_by_task(self, task_id, *, limit, offset, status):
        return self.runs


def app_for(role: str):
    user = User(email=f"{role}@example.com", password_hash="x", system_role=role, id=uuid4())
    app = make_authed_test_app(user_factory=lambda: user, signed_in=True)
    app.include_router(scheduled_tasks.router)
    task = {"id": "task-1", "user_id": str(user.id), "status": "paused", "last_error": RAW, "title": "Monthly review"}
    app.state.scheduled_task_repo = TaskRepo(task)
    runs = [{"id": f"run-{index}", "status": "failed", "error": error} for index, error in enumerate([RAW, OTHER, None, *KNOWN])]
    app.state.scheduled_task_run_repo = RunRepo(runs)
    return app


@pytest.mark.parametrize("role", ["user", "admin"])
@pytest.mark.parametrize(
    "error,safe",
    [
        (host_notes.MODEL_UNAVAILABLE, True),
        (host_notes.MODEL_REJECTION_PREFIX + "Copper 3.5 (快)", True),
        (host_notes.MODEL_REJECTION_PREFIX + "model/path:quick", True),
        (host_notes.MODEL_REJECTION_PREFIX + "模型 · v2.1-beta [A+B]", True),
        (host_notes.MODEL_REJECTION_PREFIX + "Model: Quick, XL", True),
        (host_notes.MODEL_REJECTION_PREFIX + "x" * 200, True),
        (host_notes.MODEL_REJECTION_PREFIX, False),
        (host_notes.MODEL_REJECTION_PREFIX + "x" * 201, False),
        (host_notes.MODEL_REJECTION_PREFIX + "Copper\ntrace", False),
        (host_notes.MODEL_REJECTION_PREFIX + "sk-proj-********abcd", False),
        (host_notes.MODEL_REJECTION_PREFIX + "sk-proj-example", False),
        (host_notes.MODEL_REJECTION_PREFIX.upper() + "Copper", False),
        (host_notes.MODEL_REJECTION_PREFIX + OTHER, False),
        (host_notes.MODEL_REJECTION_PREFIX + "https://example.org/diagnostic", False),
        (host_notes.MODEL_REJECTION_PREFIX + "model/../secret", False),
        (host_notes.MODEL_REJECTION_PREFIX + "Error code: 401 - Incorrect API key", False),
        (host_notes.MODEL_REJECTION_PREFIX + "Bearer secret", False),
        (host_notes.MODEL_UNAVAILABLE + " " + RAW, False),
        (unattended_error(unattended_stop_reason("Valley & Co.")), True),
        (unattended_error(unattended_stop_reason("特快")), True),
        (unattended_error(unattended_stop_reason("Valley/Desk")), True),
        (unattended_error(unattended_stop_reason("Valley: Planner!")), True),
        (unattended_error(unattended_stop_reason("示例（工作台）")), True),
        (unattended_error(unattended_stop_reason("桥牌：办公、数据！")), True),
        (unattended_error(unattended_stop_reason("Valley — Central")), True),
        (unattended_error(unattended_stop_reason("V" * 55)), True),
        (NOBODY_THERE.replace("{vendor}", "V" * 38), False),
        (NOBODY_THERE.replace("{vendor}", ""), False),
        (NOBODY_THERE.replace("{vendor}", "Traceback"), False),
        (NOBODY_THERE.replace("{vendor}", "/srv/private"), False),
        (NOBODY_THERE.replace("{vendor}", "https://example.org/trace"), False),
        (NOBODY_THERE.replace("{vendor}", "C:/example/data"), False),
        (NOBODY_THERE.replace("{vendor}", "Valley: /srv/file"), False),
        (NOBODY_THERE.replace("{vendor}", "Valley/../data"), False),
        (NOBODY_THERE.replace("{vendor}", "Valley: Bearer abc"), False),
        (NOBODY_THERE.replace("{vendor}", "sk-proj-********abcd"), False),
        (NOBODY_THERE.replace("{vendor}", "sk-proj-example"), False),
        (NOBODY_THERE.replace("{vendor}", "Example\nDiagnostics"), False),
        (NOBODY_THERE.replace("{vendor}", "Example") + " " + RAW, False),
    ],
)
def test_model_outcomes_on_task_and_run_reads(role, error, safe):
    from app.gateway.person_view_of_errors import person_view_of_run_error

    assert person_view_of_run_error(error, administrator=False) is None
    app = app_for(role)
    app.state.scheduled_task_repo.task["last_error"] = error
    app.state.scheduled_task_repo.latest_error = error
    app.state.scheduled_task_run_repo.runs[0]["error"] = error
    with TestClient(app) as client:
        task = client.get("/api/scheduled-tasks/task-1")
        listed = client.get("/api/scheduled-tasks")
        recent = client.get("/api/threads/thread-1/scheduled-tasks")
        runs = client.get("/api/scheduled-tasks/task-1/runs")
    expected = error if role == "admin" or safe else None
    if expected is None and error.startswith(host_notes.MODEL_REJECTION_PREFIX):
        expected = host_notes.MODEL_UNAVAILABLE
    for response in (task, listed, recent, runs):
        assert response.status_code == 200
    assert task.json()["last_error"] == expected
    for item in (listed.json()[0], recent.json()[0]):
        assert item["last_error"] == expected
        assert item["latest_scheduled_run"]["error"] == expected
    assert runs.json()[0]["error"] == expected


def test_every_error_the_tasks_page_tells_in_its_own_words_passes():
    """The values the shared contract pins for the tasks page all reach a person; a new one must be added here too."""
    import json
    from pathlib import Path

    from app.gateway.person_view_of_errors import known_error

    contract = json.loads((Path(__file__).resolve().parents[2] / "contracts/scheduled_goal_notes_contract.json").read_text(encoding="utf-8"))
    pinned = [
        *(value + "Copper" if name == "model_rejection_prefix" else value for name, value in contract["host_run_errors"].items()),
        *contract["web_outcome_errors"].values(),
        *(value.replace("{vendor}", "Studio") for value in contract["web_outcome_error_templates"].values()),
        *(prefix + ("2 hours; execution retirement was unconfirmed at timeout" if name == "time_limit" else "invalid cron") for name, prefix in contract["web_outcome_error_prefixes"].items()),
        f"{contract['agent_stop_last_error_prefix']}run-1",
        contract["auto_pause_last_error"],
        *contract["unmet_reason_codes"],
        *contract["check_failure_codes"],
    ]
    assert [error for error in pinned if not known_error(error, scheduled=True)] == []
    assert not known_error(RAW) and not known_error(OTHER)


@pytest.mark.parametrize(
    "stored",
    [
        "example_service_diagnostic",
        "invalid_api_key",
        "The run stopped at its step limit. private detail",
        f"{UNSCHEDULABLE_ERROR_PREFIX}{RAW}",
        f"{AGENT_STOP_LAST_ERROR_PREFIX}{RAW}",
        f"the task did not finish within {RAW}",
        sentence("rejected_request", "sk-proj-********abcd"),
    ],
)
def test_diagnostics_cannot_pass_as_host_notes(stored):
    from app.gateway.person_view_of_errors import person_view_of_run_error

    assert person_view_of_run_error(stored, administrator=False) is None
    assert person_view_of_run_error(stored, administrator=True) == stored


def test_every_error_the_run_host_writes_passes():
    """The run manager, the worker and an agent's runtime write these sentences as a run's error;
    a new one written in the same way must reach a person too."""
    import re
    from pathlib import Path

    from app.gateway.person_view_of_errors import known_error
    from deerflow.agent_instances import contract

    runs = Path(__file__).resolve().parents[1] / "packages/harness/deerflow/runtime/runs"
    source = "\n".join((runs / name).read_text(encoding="utf-8") for name in ("manager.py", "worker.py", "terminal.py"))
    # Fenced runs (``_mark_ownership_lost``, ``_fence_local_record``, the lease renewal's ``fence``) and the admission's own error.
    fenced = re.findall(r'(?:_mark_ownership_lost|_fence_local_record)\((?:[^()]|\([^()]*\))*?reason="([^"]+)"', source)
    written = fenced + re.findall(r'fence\("([^"]+)"\)', source) + re.findall(r'error="([^"]+)"', source)
    refusals = [
        contract.ExecutionUnavailable(None).detail,
        contract.ExecutionUnavailable(contract.WORKSPACE_OUTCOME_UNVERIFIED).detail,
        contract.LeftConversation().detail,
        *(kind("Ana").detail for kind in _subclasses(contract.ResidentUnavailable)),
    ]
    assert "Run admission failed before execution." in written
    assert [error for error in written + refusals if not known_error(error)] == []


def _subclasses(kind):
    for sub in kind.__subclasses__():
        yield sub
        yield from _subclasses(sub)


@pytest.mark.parametrize("role", ["user", "admin"])
def test_a_person_reads_no_stored_text_of_a_scheduled_runs_error(role):
    with TestClient(app_for(role)) as client:
        task = client.get("/api/scheduled-tasks/task-1")
        listed = client.get("/api/scheduled-tasks")
        in_thread = client.get("/api/threads/thread-1/scheduled-tasks")
        runs = client.get("/api/scheduled-tasks/task-1/runs")

    for response in (task, listed, in_thread, runs):
        assert response.status_code == 200, response.text
    errors = [run["error"] for run in runs.json()]
    if role == "admin":
        assert task.json()["last_error"] == RAW and listed.json()[0]["latest_scheduled_run"]["error"] == RAW
        assert errors == [RAW, OTHER, None, *KNOWN]
        return
    assert task.json()["last_error"] is None
    for each in (listed.json()[0], in_thread.json()[0]):
        assert each["last_error"] is None and each["latest_scheduled_run"]["error"] is None
    # What the host writes and the page tells in its own words passes; the rest reads as none.
    assert errors == [None, None, None, *KNOWN]
    for response in (task, listed, in_thread, runs):
        assert "sk-proj" not in response.text and "/srv/" not in response.text


@pytest.mark.parametrize("kind", ["goal", "en-US", "zh-CN"])
def test_interruption_notes_survive_only_as_exact_host_values(kind):
    from app.gateway.person_view_of_errors import person_view_of_run_error
    from deerflow.agents.middlewares.model_length_finish_reason_middleware import interrupted_reply_notice
    from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON

    note = MODEL_STREAM_INTERRUPTED_STOP_REASON if kind == "goal" else interrupted_reply_notice(kind)
    assert person_view_of_run_error(note, administrator=False) == note
    assert person_view_of_run_error(f"{note} provider detail", administrator=False) is None
