"""A NUL or half a surrogate in what a person sends is refused, wherever their text is stored."""

import json
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import set_up
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import delegate
from test_agent_work_records import work as work

from deerflow.config.app_config import reset_app_config
from deerflow.config.scheduler_config import SchedulerConfig

pytestmark = pytest.mark.asyncio
BAD = {"nul": "\x00", "half a surrogate": "\ud800"}


def sent(body, bad):
    """The body with the character in it, as JSON a client may write."""
    return {"content": json.dumps(body).replace("BAD", json.dumps(bad)[1:-1]), "headers": {"content-type": "application/json"}}


@pytest.fixture(autouse=True)
def configured(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("sandbox:\n  use: deerflow.sandbox.local:LocalSandboxProvider\nagents_api:\n  enabled: true\n", encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    yield
    reset_app_config()


@pytest_asyncio.fixture
async def synth(work, monkeypatch):
    from app.gateway.routers import agent_instances, agent_work, human_input

    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    service, instance, _sf = work
    app = request_app(service.agents, permissions=("agents:read", "agents:write", "runs:create", "memory:read", "memory:write"))
    app.include_router(agent_work.router)
    app.include_router(human_input.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test", headers={"content-type": "application/json"}) as client:
        yield client, f"/api/agent-instances/{instance.id}", await delegate(service, instance)


ASK = {"expected_work_revision": 1, "expected_assignment_revision": 1, "purpose": "information", "question": "Which?", "reason": "Unknown", "expected_response": "A name"}
SYNTH = {
    "an assignment's words": ("/work", {"objective": "Look BAD", "success_criteria": "One"}),
    "an assignment's finish line": ("/work", {"objective": "Look", "success_criteria": "One BAD"}),
    "a change of its words": ("/work/{work}/commands", {"action": "edit", "expected_revision": 1, "expected_assignment_revision": 1, "objective": "Look BAD"}),
    "a note": ("/work/{work}/commands", {"action": "cancel", "expected_revision": 1, "expected_assignment_revision": 1, "note": "Done BAD"}),
    "a question": ("/work/{work}/requests", ASK | {"question": "Which BAD"}),
    "a choice": ("/work/{work}/requests", ASK | {"choices": ["BAD"]}),
}


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("case", SYNTH)
async def test_of_a_synths_work(synth, case, bad):
    client, base, record = synth
    path, body = SYNTH[case]
    answered = await client.post(base + path.format(work=record["id"]), **sent(body | {"operation_id": operation()}, BAD[bad]))
    assert answered.status_code == 422, answered.text


@pytest.mark.parametrize("bad", BAD)
async def test_of_a_synths_name_and_memory(synth, bad):
    client, base, _record = synth
    answers = [
        await client.patch(base, **sent({"generation": 1, "name": "BAD"}, BAD[bad])),
        await client.post(base + "/memory/facts", **sent({"content": "Likes BAD"}, BAD[bad])),
        await client.post(base + "/memory/import", **sent({"document": {"facts": ["BAD"]}}, BAD[bad])),
    ]
    assert [answered.status_code for answered in answers] == [422] * 3, [answered.text for answered in answers]


@pytest.mark.parametrize("bad", BAD)
@pytest.mark.parametrize("field", ["text", "choice"])
async def test_of_an_answer(synth, field, bad):
    client, base, record = synth
    asked = await client.post(f"{base}/work/{record['id']}/requests", json=ASK | {"operation_id": operation(), "choices": ["One", "Two"]})
    assert asked.status_code == 201, asked.text
    body = {"operation_id": operation(), "expected_request_revision": 1, "expected_assignment_revision": 1, field: "BAD"}
    answered = await client.post(f"/api/human-input/{asked.json()['id']}/responses", **sent(body, BAD[bad]))
    assert answered.status_code == 422, answered.text


THREAD = "11111111-1111-4111-8111-111111111111"
TASK = {"title": "Report", "prompt": "Write", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC"}
STORED = {
    "a task's title": ("POST", "/api/scheduled-tasks", TASK | {"title": "BAD"}),
    "a task's words": ("POST", "/api/scheduled-tasks", TASK | {"prompt": "BAD"}),
    "a task's stop": ("POST", "/api/scheduled-tasks", TASK | {"stop_condition": "BAD"}),
    "a task's times": ("POST", "/api/scheduled-tasks", TASK | {"schedule_spec": TASK["schedule_spec"] | {"note": "BAD"}}),
    "a change of a task": ("PATCH", "/api/scheduled-tasks/{task}", {"title": "BAD"}),
    "a project's name": ("POST", "/api/projects", {"name": "BAD"}),
    "a project's instructions": ("POST", "/api/projects", {"name": "One", "instructions": "BAD"}),
    "a change of a project": ("PATCH", "/api/projects/{project}", {"instructions": "BAD"}),
    "a conversation": ("POST", "/api/threads", {"metadata": {"note": "BAD"}}),
    "a conversation's title": ("PATCH", f"/api/threads/{THREAD}", {"title": "BAD"}),
    "a conversation's metadata": ("PATCH", f"/api/threads/{THREAD}", {"metadata": {"note": "BAD"}}),
    "a goal": ("PUT", f"/api/threads/{THREAD}/goal", {"objective": "BAD"}),
    "feedback": ("PUT", f"/api/threads/{THREAD}/runs/run-1/feedback", {"rating": 1, "comment": "BAD"}),
    "a token's name": ("POST", "/api/v1/auth/pats", {"name": "BAD", "scopes": ["threads:read"]}),
    "a remembered fact": ("POST", "/api/memory/facts", {"content": "BAD"}),
    "a branch's title": ("POST", f"/api/threads/{THREAD}/branches", {"message_id": "one", "title": "BAD"}),
    "a helper": ("POST", "/api/subagents", {"name": "one", "description": "BAD", "system_prompt": "Look"}),
    "an assistant": ("POST", "/api/agents", {"name": "one", "description": "BAD", "soul": "Look"}),
}


@pytest_asyncio.fixture
async def person(installation, monkeypatch):
    """Somebody signed in, with a conversation, a run, a project and a scheduled task of their own."""
    from langgraph.checkpoint.memory import InMemorySaver

    from app.gateway.routers import scheduled_tasks
    from deerflow.persistence.feedback import FeedbackRepository
    from deerflow.persistence.personal_access_tokens.sql import PersonalAccessTokenRepository
    from deerflow.persistence.projects import ProjectRepository
    from deerflow.persistence.run import RunRepository
    from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
    from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
    from deerflow.persistence.thread_meta import ThreadMetaRepository
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.runs.manager import RunManager

    state, sf = installation.app.state, installation.sf
    state.run_store = RunRepository(sf)
    state.run_manager = RunManager(store=state.run_store)
    state.run_event_store = MemoryRunEventStore()
    state.checkpointer, state.store = InMemorySaver(), None
    state.thread_store, state.feedback_repo, state.project_repo = ThreadMetaRepository(sf), FeedbackRepository(sf), ProjectRepository(sf)
    state.scheduled_task_repo, state.scheduled_task_run_repo = ScheduledTaskRepository(sf), ScheduledTaskRunRepository(sf)
    state.pat_repo = PersonalAccessTokenRepository(sf)
    monkeypatch.setattr(scheduled_tasks, "is_scheduler_running", lambda _request: True)
    monkeypatch.setattr(scheduled_tasks, "get_config", lambda: SimpleNamespace(scheduler=SchedulerConfig()))
    async with installation.browser() as browser:
        owner = (await set_up(browser)).json()["id"]
        browser.headers["X-CSRF-Token"] = browser.cookies["csrf_token"]
        made = [await browser.post("/api/threads", json={"thread_id": THREAD}), await browser.post("/api/projects", json={"name": "Rates"}), await browser.post("/api/scheduled-tasks", json=TASK)]
        assert [answered.status_code for answered in made] == [200, 201, 200], [answered.text for answered in made]
        await state.run_store.put("run-1", thread_id=THREAD, user_id=owner, status="success")
        yield browser, {"project": made[1].json()["id"], "task": made[2].json()["id"]}


@pytest.mark.parametrize("bad", BAD)
async def test_of_everything_else_a_person_writes(person, bad):
    browser, ids = person
    told = {}
    for case, (method, path, body) in STORED.items():
        answered = await browser.request(method, path.format(**ids), **sent(body, BAD[bad]))
        told[case] = (answered.status_code, answered.text[:80])
    assert {case: answer for case, answer in told.items() if answer[0] != 422 or "cannot be stored" not in answer[1]} == {}


async def test_other_text_is_stored_as_it_was(person):
    browser, ids = person
    text = "Prüfe 你好 \U0001f468\u200d\U0001f469 \u202b\u05d0\u202c\n\tend \\u0000"
    changed = await browser.patch(f"/api/projects/{ids['project']}", json={"instructions": text})
    assert (changed.status_code, changed.json()["instructions"]) == (200, text)
    assert (await browser.post(f"/api/projects/{ids['project']}/archive")).status_code == 200
    assert (await browser.request("PATCH", f"/api/projects/{ids['project']}", content="{", headers={"content-type": "application/json"})).status_code == 422
