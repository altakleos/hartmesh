"""Wherever a person's text is stored, a NUL in it is dropped and half a surrogate is refused."""

import json
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import set_up, sign_in
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import delegate
from test_agent_work_records import work as work

from app.gateway.auth.login_throttle import set_login_throttle_store
from app.gateway.storable_text import unstorable_handler
from deerflow.config import synth_start
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.scheduler_config import SchedulerConfig

pytestmark = pytest.mark.asyncio
BAD = {"nul": "No\x00te", "half a surrogate": "No\ud800te"}


def sent(body, bad):
    """The body with the character in it, as JSON a client may write."""
    return {"content": json.dumps(body).replace("BAD", json.dumps(bad)[1:-1]), "headers": {"content-type": "application/json"}}


@pytest.fixture(autouse=True)
def configured(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(
        "sandbox:\n  use: deerflow.sandbox.local:LocalSandboxProvider\nagents_api:\n  enabled: true\nmodels:\n  - {name: m, use: 'langchain_openai:ChatOpenAI', model: m, api_key: synthetic, base_url: http://127.0.0.1:9}\n", encoding="utf-8"
    )
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    yield
    set_login_throttle_store(None)
    reset_app_config()


@pytest_asyncio.fixture
async def synth(work, monkeypatch):
    from app.gateway.routers import agent_instances, agent_work, human_input

    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    service, instance, _sf = work
    app = request_app(service.agents, permissions=("agents:read", "agents:write", "runs:create", "memory:read", "memory:write", "threads:read", "threads:write"))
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
    body = body | {"operation_id": operation()}
    answered = await client.post(base + path.format(work=record["id"]), **sent(body, BAD[bad]))
    if bad == "half a surrogate":
        assert (answered.status_code, "cannot be stored" in answered.text) == (422, True), answered.text
        return
    assert answered.status_code < 300, answered.text
    assert "u0000" not in answered.text and ("Note" in answered.text or case == "a note")
    # The act is compared with the one that was kept: sent again, it is the same.
    again = await client.post(base + path.format(work=record["id"]), **sent(body, BAD[bad]))
    assert again.status_code < 300, again.text


@pytest.mark.parametrize("bad", BAD)
async def test_of_a_synths_name_and_memory(synth, bad):
    client, base, _record = synth
    answers = [
        await client.patch(base, **sent({"generation": 1, "name": "BAD"}, BAD[bad])),
        await client.post(base + "/memory/facts", **sent({"content": "Likes BAD"}, BAD[bad])),
        await client.post(base + "/memory/import", **sent({"document": {"facts": ["BAD"]}}, BAD[bad])),
    ]
    refused = [answered.status_code == 422 and "cannot be stored" in answered.text for answered in answers]
    assert refused == [bad == "half a surrogate"] * 3, [answered.text for answered in answers]


ANSWER = {"expected_request_revision": 1, "expected_assignment_revision": 1}


@pytest.mark.parametrize("field", ["text", "choice"])
async def test_of_an_answer(synth, field):
    client, base, record = synth
    asked = await client.post(f"{base}/work/{record['id']}/requests", json=ASK | {"operation_id": operation(), "choices": ["One", "Two"]})
    assert asked.status_code == 201, asked.text
    path = f"/api/human-input/{asked.json()['id']}/responses"
    refused = await client.post(path, **sent(ANSWER | {"operation_id": operation(), field: "BAD"}, BAD["half a surrogate"]))
    assert (refused.status_code, f'"{field}\\"' in refused.text) == (422, True), refused.text
    answered = await client.post(path, **sent(ANSWER | {"operation_id": operation(), field: "OBADe"}, "\x00n"))
    assert answered.status_code < 300, answered.text


async def test_a_choice_stored_with_a_nul_can_be_chosen(synth, work):
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow

    client, base, record = synth
    asked = (await client.post(f"{base}/work/{record['id']}/requests", json=ASK | {"operation_id": operation(), "choices": ["One", "Two"]})).json()
    async with work[2].begin() as session:
        (await session.get(HumanInputRequestRow, asked["id"])).choices = ["O\x00ne", "Two"]
    answered = await client.post(f"/api/human-input/{asked['id']}/responses", json=ANSWER | {"operation_id": operation(), "choice": "O\x00ne"})
    assert answered.status_code < 300, answered.text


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
        told[case] = (answered.status_code, answered.text[:200])
        assert "u0000" not in answered.text, case
    if bad == "nul":
        # The text was read, but there is no such message to branch from.
        assert {case: answer[0] for case, answer in told.items() if answer[0] >= 300} == {"a branch's title": 409}
    else:
        assert {case: answer for case, answer in told.items() if answer[0] != 422 or "cannot be stored" not in answer[1]} == {}


async def test_of_the_names_of_fields(person):
    browser, _ids = person
    path = f"/api/threads/{THREAD}"
    refused = await browser.patch(path, **sent({"metadata": {"deep": [{"BAD": 1}]}}, BAD["half a surrogate"]))
    assert (refused.status_code, refused.json()["detail"]) == (422, 'The text in "deep" holds a character that cannot be stored. Remove it and try again.')
    kept = await browser.patch(path, **sent({"metadata": {"deep": [{"BAD": 1}]}}, BAD["nul"]))
    assert (kept.status_code, kept.json()["metadata"]["deep"]) == (200, [{"Note": 1}]), kept.text


async def test_a_required_text_of_nothing_else_is_missing(person):
    browser, _ids = person
    answered = await browser.post("/api/projects", json={"name": "\x00"})
    assert (answered.status_code, answered.json()["detail"][0]["type"]) == (422, "string_too_short")


async def test_exported_memory_with_a_nul_can_be_imported(person):
    browser, _ids = person
    document = (await browser.get("/api/memory/export")).json()
    fact = {"content": "Likes \x00tea", "category": "preference", "confidence": 0.9, "createdAt": "2026-01-01T00:00:00Z", "source": "chat"}
    document["facts"] = [fact | {"id": "one"}, fact | {"id": "two", "content": "Lives by the sea"}]
    imported = await browser.post("/api/memory/import", json=document)
    assert imported.status_code == 200, imported.text
    assert [fact["content"] for fact in (await browser.get("/api/memory")).json()["facts"]] == ["Likes tea", "Lives by the sea"]


async def test_a_stored_nul_does_not_hold_up_another_change(person, installation):
    """The forms send every text back, and the project's with what they were shown before."""
    from deerflow.persistence.projects.model import ProjectRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    browser, ids = person
    old = "Wri\x00te"
    async with installation.sf.begin() as session:
        if session.bind.dialect.name == "sqlite":
            (await session.get(ScheduledTaskRow, ids["task"])).prompt = old
            (await session.get(ProjectRow, ids["project"])).instructions = old
        else:
            # PostgreSQL never held one there; a form of another place can still send it.
            (await session.get(ProjectRow, ids["project"])).instructions = "Write"
    task = await browser.patch(f"/api/scheduled-tasks/{ids['task']}", json={"title": "Weekly", "prompt": old})
    assert (task.status_code, task.json()["title"], task.json()["prompt"]) == (200, "Weekly", "Write"), task.text
    changed = {"name": "Prices", "instructions": old, "expected_instructions": old}
    project = await browser.patch(f"/api/projects/{ids['project']}", json=changed)
    assert (project.status_code, project.json()["name"], project.json()["instructions"]) == (200, "Prices", "Write"), project.text


async def test_other_text_is_stored_as_it_was(person):
    browser, ids = person
    text = "Prüfe 你好 \U0001f468\u200d\U0001f469 \u202b\u05d0\u202c\n\tend \\u0000"
    changed = await browser.patch(f"/api/projects/{ids['project']}", json={"instructions": text})
    assert (changed.status_code, changed.json()["instructions"]) == (200, text)
    assert (await browser.post(f"/api/projects/{ids['project']}/archive")).status_code == 200
    assert (await browser.request("PATCH", f"/api/projects/{ids['project']}", content="{", headers={"content-type": "application/json"})).status_code == 422


# Every route that cleans text, with a body that names each field of it.
NEW, NAME = "{new}", "{name}"
SPACE = {"kind": "space_file", "space_id": "a" * 32, "path": "notes/one.md"}
CRON = {"cron": "0 9 * * 1"}
AGENT = {
    "description": "Looks",
    "display_name": "One",
    "model": "m",
    "tool_groups": ["web"],
    "mcp_plugins": ["one"],
    "skills": ["one"],
    "allowed_subagents": ["general-purpose"],
    "knowledge_scope": {"version": 1, "mode": "selected", "dataset_ids": ["one"]},
    "work_policy": {"default_priority": "low", "responsibilities": [{"key": "one", "label": "One"}]},
    "reasoning_effort": "low",
    "soul": "Look",
}
HELPER = {"display_name": "One", "description": "Looks", "system_prompt": "Look", "tools": ["bash"], "disallowed_tools": ["task"], "skills": ["one"], "model": "inherit", "reasoning_effort": "low"}
SUMMARY = {"summary": "Writes", "updatedAt": "2026-01-01T00:00:00Z"}
FACT = {
    "id": "one",
    "content": "Likes tea",
    "category": "preference",
    "categoryExtension": "drink",
    "topics": ["tea"],
    "createdAt": "2026-01-01T00:00:00Z",
    "updatedAt": "2026-01-01T00:00:00Z",
    "consolidatedAt": "2026-01-01T00:00:00Z",
    "consolidatedFrom": ["zero"],
    "confidence": 0.9,
    "source": "chat",
    "sourceError": "none",
    "status": "active",
    "scope": {"kind": "user"},
}
MEMORY = {
    "version": "1.0",
    "lastUpdated": "2026-01-01T00:00:00Z",
    "user": {"workContext": SUMMARY, "personalContext": SUMMARY, "topOfMind": SUMMARY},
    "history": {"recentMonths": SUMMARY, "earlierContext": SUMMARY, "longTermBackground": SUMMARY},
    "facts": [FACT],
}
TASK_FIELDS = {
    "plain": {},
    "for an assistant": {"assistant_id": "lead_agent"},
    "mode": {"context_mode": "fresh_thread_per_run"},
    "in a conversation": {"context_mode": "reuse_thread", "thread_id": THREAD},
    "a goal": {"goal_objective": "Done"},
    "a stop": {"stop_condition": "Done"},
    "an end": {"end_at": "2099-01-01T00:00:00Z"},
    "a group": {"notification_group_connection_id": "one"},
}
EVERY_PERSONAL = {
    "conversation": ("POST", "/api/threads", {"thread_id": NEW, "assistant_id": "lead_agent", "metadata": {"note": "One"}}),
    "conversation in a project": ("POST", "/api/threads", {"project_id": "{project}"}),
    "branch": ("POST", "/api/threads/" + THREAD + "/branches", {"message_id": "one", "message_ids": ["one"], "title": "Branch"}),
    "conversation change": ("PATCH", "/api/threads/" + THREAD, {"title": "One", "metadata": {"note": "One"}}),
    "conversation state": ("POST", "/api/threads/" + THREAD + "/state", {"values": {"title": "One"}, "as_node": "note"}),
    "search": ("POST", "/api/threads/search", {"query": "One"}),
    "goal": ("PUT", "/api/threads/" + THREAD + "/goal", {"objective": "Done"}),
    "preview": ("POST", "/api/scheduled-tasks/preview-cron", {"cron": "0 9 * * 1", "timezone": "UTC", "start_at": "2099-01-01T00:00:00Z"}),
    "notice": ("POST", "/api/scheduled-tasks/{task}/notice/read", {"notice_id": "a" * 32}),
    **{f"task {name}": ("POST", "/api/scheduled-tasks", TASK | fields) for name, fields in TASK_FIELDS.items()},
    **{f"task change {name}": ("PATCH", "/api/scheduled-tasks/{task}", TASK | fields) for name, fields in TASK_FIELDS.items()},
    "resume": ("POST", "/api/scheduled-tasks/{task}/resume", {"end_at": "2099-01-01T00:00:00Z"}),
    "project": ("POST", "/api/projects", {"name": "One", "instructions": "Look", "presentation": {"color": "red"}}),
    "project change": ("PATCH", "/api/projects/{own}", {"name": "Two", "instructions": "Look", "expected_instructions": "", "presentation": {"color": "red"}}),
    "promotion": ("POST", "/api/projects/{project}/memory/one/promote", {"expected_instructions": "Look"}),
    "rule": ("PUT", "/api/projects/{project}/memory/one/lifecycle", {"operation": "track", "effective_on": "2026-01-01"}),
    "rule retired": (
        "PUT",
        "/api/projects/{project}/memory/one/lifecycle",
        {"operation": "retire", "effective_on": "2026-01-01", "source_thread_id": THREAD, "source_message_seq": 1, "source_quote": "Old", "successor_fact_id": "two", "successor_text": "New"},
    ),
    "assistant": ("POST", "/api/agents", {"name": NAME, **AGENT}),
    "assistant plain": ("POST", "/api/agents", {"name": NAME, "description": "Looks", "soul": "Look"}),
    "assistant change": ("PUT", "/api/agents/kept", AGENT),
    "assistant change plain": ("PUT", "/api/agents/kept", {"description": "Looks", "soul": "Look"}),
    "package": ("POST", "/api/agents/import", {"format": "deerflow.custom-agent", "version": 1, "agent": {"name": NAME, **AGENT}}),
    "profile": ("PUT", "/api/user-profile", {"content": "Likes tea"}),
    "helper": ("POST", "/api/subagents", {"name": NAME, **HELPER}),
    "helper change": ("PUT", "/api/subagents/kept", HELPER),
    "token": ("POST", "/api/v1/auth/pats", {"name": "One", "scopes": ["threads:read"]}),
    "fact": ("POST", "/api/memory/facts", {"content": NAME, "category": "preference"}),
    "fact change": ("PATCH", "/api/memory/facts/{fact}", {"content": "Likes tea", "category": "preference"}),
    "memory": ("POST", "/api/memory/import", MEMORY),
    "feedback": ("PUT", "/api/threads/" + THREAD + "/runs/run-1/feedback", {"rating": 1, "comment": "Good"}),
    "feedback added": ("POST", "/api/threads/" + THREAD + "/runs/run-1/feedback", {"rating": 1, "comment": "Good", "message_id": "one"}),
}

SYNTH_PATH = "/api/agent-instances/{instance}"
REVISIONS = {"operation_id": NEW, "expected_revision": 1, "expected_assignment_revision": 1}
ASSIGNMENT = {"objective": "Look", "success_criteria": "One", "priority": "low", "due_at": "2099-01-01T00:00:00Z"}
ASKED = {"operation_id": NEW, "expected_request_revision": 1, "expected_assignment_revision": 1}
EVERY_SYNTH = {
    "sharing": ("POST", "/api/agent-instances/sharing", {"instance_ids": ["{instance}"], "add": ["bob"], "remove": ["carol"]}),
    "owners": ("POST", "/api/agent-instances/company/owner", {"operation_id": NEW, "instance_ids": ["{instance}"], "owner_id": "bob"}),
    "notices": ("POST", "/api/agent-instances/notices/seen", {"loaded_at": "2026-01-01T00:00:00Z"}),
    "synth": ("POST", "/api/agent-instances", {"creation_id": NEW, "name": "Analyst", "sharing": "private", "brief": "Look", "settings": {"description": "Looks", "model": "m", "skills": ["one"]}}),
    "synth plain": ("POST", "/api/agent-instances", {"creation_id": NEW, "name": "Analyst", "sharing": "private", "brief": "Look"}),
    "synth name": ("PATCH", SYNTH_PATH, {"generation": 1, "name": "Two"}),
    "synth conversation": ("POST", SYNTH_PATH + "/conversations", {"creation_id": NEW}),
    "participant": ("POST", SYNTH_PATH + "/conversations/{thread}/participants", {"user_id": "bob"}),
    "suspension": ("POST", SYNTH_PATH + "/lifecycle", {"operation_id": NEW, "generation": 1, "action": "suspend"}),
    "adoption": ("POST", SYNTH_PATH + "/lifecycle", {"operation_id": NEW, "generation": 1, "action": "adopt", "brief": "Look", "settings": {"description": "Looks"}}),
    "abandon": ("POST", SYNTH_PATH + "/lifecycle/abandon", {"operation_id": NEW, "generation": 1}),
    "hand over": ("POST", SYNTH_PATH + "/owner", {"operation_id": NEW, "owner_id": "bob"}),
    "synth memory": ("POST", SYNTH_PATH + "/memory/import", {"document": MEMORY}),
    "synth fact": ("POST", SYNTH_PATH + "/memory/facts", {"content": NAME, "category": "preference"}),
    # A text of its own each time: an edit into the text of another fact is refused.
    "synth fact change": ("PATCH", SYNTH_PATH + "/memory/facts/{fact}", {"content": NAME, "category": "preference"}),
    "assignment": ("POST", SYNTH_PATH + "/work", {"operation_id": NEW, **ASSIGNMENT}),
    "assignment responsibility": ("POST", SYNTH_PATH + "/work", {"operation_id": NEW, **ASSIGNMENT, "responsibility": "one"}),
    "assignment sources": ("POST", SYNTH_PATH + "/work", {"operation_id": NEW, **ASSIGNMENT, "sources": [SPACE]}),
    "work sources": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "edit", **REVISIONS, "responsibility": "one", "sources": [SPACE]}),
    "assignment plain": ("POST", SYNTH_PATH + "/work", {"operation_id": NEW, "objective": "Look", "success_criteria": "One"}),
    "assignment with files": ("POST", SYNTH_PATH + "/work", {"operation_id": NEW, "objective": "Look", "success_criteria": "One", "conversation_files": {"thread_id": "one", "paths": ["mnt/user-data/outputs/one"]}}),
    "work edit": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "edit", **REVISIONS, **ASSIGNMENT}),
    "work words": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "edit", **REVISIONS, "objective": "Look"}),
    "work note": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "cancel", **REVISIONS, "note": "Done"}),
    "work accept": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "accept", **REVISIONS, "outcome_id": "a" * 32, "evidence_revision": 1, "basis": "outcome_statement"}),
    "work answer": (
        "POST",
        SYNTH_PATH + "/work/{work}/commands",
        {"action": "input", **REVISIONS, "request_basis": {"id": "a" * 32, "revision": 1, "request_revision": 1, "response_ids": ["a" * 32]}},
    ),
    "work blocker": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "reconcile_mandate", **REVISIONS, "blocker_id": "a" * 32, "blocker_revision": 1, "note": "Done"}),
    "work attempt": ("POST", SYNTH_PATH + "/work/{work}/commands", {"action": "reconcile_attempt", **REVISIONS, "attempt_id": "a" * 32, "containment_operation_id": "a" * 32, "note": "Done"}),
    "activation": ("POST", SYNTH_PATH + "/work/{work}/activate", REVISIONS),
    "question": ("POST", SYNTH_PATH + "/work/{work}/requests", ASK | {"operation_id": NEW, "choices": ["One"]}),
    "question sources": ("POST", SYNTH_PATH + "/work/{work}/requests", ASK | {"operation_id": NEW, "sources": [SPACE]}),
    "answer": ("POST", "/api/human-input/{request}/responses", ASKED | {"disposition": "supplied", "text": "One"}),
    "answer sources": ("POST", "/api/human-input/{request}/responses", ASKED | {"disposition": "supplied", "text": "One", "sources": [SPACE]}),
    "chosen": ("POST", "/api/human-input/{request}/responses", ASKED | {"disposition": "supplied", "choice": "One"}),
    "withdrawal": ("POST", "/api/human-input/{request}/commands", {"operation_id": NEW, "expected_revision": 1, "expected_request_revision": 1, "action": "withdraw", "note": "Done", "response_ids": ["a" * 32]}),
}


def texts(value, path=()):
    """Where each text of a body is."""
    if isinstance(value, str):
        yield path
    elif isinstance(value, dict):
        for name, part in value.items():
            yield from texts(part, (*path, name))
    elif isinstance(value, list):
        for place, part in enumerate(value):
            yield from texts(part, (*path, place))


def filled(value, ids, spoiled, path=()):
    """The body with its references filled in, and a NUL inside the text at ``spoiled``."""
    if isinstance(value, dict):
        return {name: filled(part, ids, spoiled, (*path, name)) for name, part in value.items()}
    if isinstance(value, list):
        return [filled(part, ids, spoiled, (*path, place)) for place, part in enumerate(value)]
    if not isinstance(value, str):
        return value
    value = operation() if value == NEW else "n" + operation() if value == NAME else value.format(**ids) if "{" in value else value
    return value[:1] + "\x00" + value[1:] if path == spoiled else value


async def answers(client, make, cases):
    """The status and the text of each answer: once as written, then with a NUL in one text after another."""
    told = {}
    for case, (method, path, body) in cases.items():
        for spoiled in [None, *texts(body)]:
            ids = await make(path + str(body))
            answered = await client.request(method, path.format(**ids), json=filled(body, ids, spoiled))
            told[case, "" if spoiled is None else ".".join(map(str, spoiled))] = (answered.status_code, answered.text)
    return told


@pytest_asyncio.fixture
async def every_personal(person, installation, monkeypatch):
    # One task for every text of every task body.
    installation.app.state.scheduled_task_repo.max_active_tasks_per_user = 1000
    browser, ids = person
    fact = (await browser.post("/api/memory/facts", json={"content": "Kept"})).json()["facts"][-1]["id"]
    made = [await browser.post("/api/agents", json={"name": "kept", "soul": "Look"}), await browser.post("/api/subagents", json={"name": "kept", "description": "Looks", "system_prompt": "Look"})]
    assert [answered.status_code for answered in made] == [201, 201], [answered.text for answered in made]

    async def make(uses):
        own = (await browser.post("/api/projects", json={"name": "Own"})).json()["id"] if "{own}" in uses else None
        return ids | {"fact": fact, "own": own}

    return browser, make


@pytest_asyncio.fixture
async def every_synth(synth, work, instances, tmp_path, monkeypatch):
    from test_agent_instance_memory import backend, setup_memory

    client, _base, record = synth
    service, instance, _sf = work
    service.agents.memory_service = (await setup_memory(instances))[-1]
    base = backend(tmp_path)
    monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: base)

    async def make(uses):
        ids = {"instance": instance.id, "work": record["id"], "thread": THREAD, "fact": "one", "request": "a" * 32}
        if "{fact}" in uses:
            made = await client.post(f"/api/agent-instances/{instance.id}/memory/facts", json={"content": "Kept"})
            assert made.status_code < 300, made.text
            ids["fact"] = made.json()["fact_id"]
        if "{work}" in uses or "{request}" in uses:
            own = await delegate(service, instance)
            ids["work"] = own["id"]
            if "{request}" in uses:
                asked = await client.post(f"/api/agent-instances/{instance.id}/work/{own['id']}/requests", json=ASK | {"operation_id": operation(), "choices": ["One"]})
                ids["request"] = asked.json()["id"]
        return ids

    return client, make


# What the release before the clean-up answered to a NUL in a text that its own rules refused.
# A route that cleans such a text would act on another one than was sent.
REFUSED = {
    "conversation": {"thread_id": 422, "assistant_id": 422},
    "conversation in a project": {"project_id": 404},
    "preview": {"cron": 422, "timezone": 422, "start_at": 422},
    "notice": {"notice_id": 422},
    "task plain": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422},
    "task for an assistant": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "assistant_id": 422},
    "task mode": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "context_mode": 422},
    "task in a conversation": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "context_mode": 422, "thread_id": 422},
    "task a goal": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422},
    "task a stop": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422},
    "task an end": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "end_at": 422},
    "task change plain": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422},
    "task change for an assistant": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "assistant_id": 422},
    "task change mode": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "context_mode": 422},
    "task change in a conversation": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "context_mode": 422, "thread_id": 422},
    "task change a stop": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422},
    "task change an end": {"schedule_type": 422, "schedule_spec.cron": 422, "timezone": 422, "end_at": 422},
    "resume": {"end_at": 422},
    "rule": {"operation": 422, "effective_on": 422},
    "assistant": {"name": 422, "display_name": 422, "model": 422, "knowledge_scope.mode": 422, "work_policy.default_priority": 422, "reasoning_effort": 422},
    "assistant plain": {"name": 422},
    "assistant change": {"display_name": 422, "model": 422, "knowledge_scope.mode": 422, "work_policy.default_priority": 422, "reasoning_effort": 422},
    "package": {"format": 422, "agent.name": 422, "agent.display_name": 422, "agent.model": 422, "agent.knowledge_scope.mode": 422, "agent.work_policy.default_priority": 422, "agent.reasoning_effort": 422},
    "helper": {"name": 422, "model": 422},
    "helper change": {"model": 422},
    "token": {"scopes.0": 400},
    "memory": {"facts.0.id": 400, "facts.0.status": 400},
    "notices": {"loaded_at": 422},
    "synth": {"creation_id": 422, "name": 400, "sharing": 422, "brief": 422, "settings.skills.0": 409},
    "synth plain": {"creation_id": 422, "name": 400, "sharing": 422, "brief": 422},
    "synth name": {"name": 400},
    "synth conversation": {"creation_id": 422},
    "participant": {"user_id": 422},
    "synth memory": {"document.facts.0.id": 400, "document.facts.0.status": 400},
    "assignment": {"operation_id": 422, "priority": 422, "due_at": 422},
    "assignment responsibility": {"operation_id": 422, "priority": 422, "due_at": 422},
    "assignment sources": {"operation_id": 422, "priority": 422, "due_at": 422, "sources.0.kind": 422, "sources.0.space_id": 422, "sources.0.path": 422},
    "work sources": {"action": 422, "operation_id": 422, "sources.0.kind": 422, "sources.0.space_id": 422, "sources.0.path": 422},
    "assignment plain": {"operation_id": 422},
    "assignment with files": {"operation_id": 422, "conversation_files.thread_id": 422, "conversation_files.paths.0": 422},
    "work edit": {"action": 422, "operation_id": 422, "priority": 422, "due_at": 422},
    "work words": {"action": 422, "operation_id": 422},
    "work note": {"action": 422, "operation_id": 422},
    "work attempt": {"action": 422, "operation_id": 422, "attempt_id": 422, "containment_operation_id": 422},
    "activation": {"operation_id": 422},
    "question": {"purpose": 422, "operation_id": 422},
    "question sources": {"purpose": 422, "operation_id": 422, "sources.0.kind": 422, "sources.0.space_id": 422, "sources.0.path": 422},
    "answer": {"operation_id": 422, "disposition": 422},
    "answer sources": {"operation_id": 422, "disposition": 422, "sources.0.kind": 422, "sources.0.space_id": 422, "sources.0.path": 422},
    "chosen": {"operation_id": 422, "disposition": 422},
    "withdrawal": {"operation_id": 422, "action": 422, "response_ids.0": 422},
    "sharing": {"instance_ids.0": 422},
    "owners": {"operation_id": 422, "instance_ids.0": 422, "owner_id": 422},
    "suspension": {"operation_id": 422, "action": 422},
    "adoption": {"operation_id": 422, "action": 422, "brief": 422},
    "abandon": {"operation_id": 422},
    "hand over": {"operation_id": 422},
}


async def still_refused(client, make, cases, refused=REFUSED):
    told = await answers(client, make, cases)
    expected = {(case, field): status for case in cases for field, status in refused.get(case, {}).items()}
    assert {key: told[key][0] for key in expected} == expected
    # And none makes a request fail that works as it was written.
    assert {key: status for key, (status, _text) in told.items() if status >= 500 and told[key[0], ""][0] < 500} == {}


async def test_a_text_that_was_refused_is_still_refused(every_personal):
    await still_refused(*every_personal, EVERY_PERSONAL)


async def test_a_synths_text_that_was_refused_is_still_refused(every_synth):
    # These change who may do what, so they come after the others.
    last = ["sharing", "owners", "suspension", "adoption", "abandon", "hand over"]
    cases = {name: case for name, case in EVERY_SYNTH.items() if name not in last} | {name: EVERY_SYNTH[name] for name in last}
    await still_refused(*every_synth, cases)


def routes(of):
    for route in of:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from routes(route.original_router.routes)


async def test_the_table_has_every_route_that_cleans_text(installation):
    # Those of a synth's tasks are tried in test_timed_task_acts.py and test_make_and_start.py.
    tasks = [("POST", "/api/synth-tasks"), ("PATCH", "/api/synth-tasks/task"), ("POST", "/api/agent-instances/instance/work/start")]
    sent = tasks + [(method, path.replace("{", "").replace("}", "")) for method, path, _body in (EVERY_PERSONAL | EVERY_SYNTH).values()]
    cleaning = [route for route in routes(installation.app.routes) if any(hasattr(part.call, "free_fields") for part in route.dependant.dependencies)]
    assert cleaning
    missing = [(route.path, route.methods) for route in cleaning if route.body_field and not any(method in route.methods and route.path_regex.match(path) for method, path in sent)]
    # Their bodies have no free text, or an ID or a key alone. A task's switch takes yes or no: test_task_switch.py sends it a text.
    # A choice is one of two words, and the card's names are refused, see below.
    chosen = [path for path, _methods in missing if path.removeprefix("/api/agent-instances/{instance_id}/") in (*CHOICES, *CARD)]
    assert len(chosen) == len(CHOICES) + len(CARD)
    # Conversation pages take a count and an opaque continuation key.
    without_text = ["leave", "memory", "open-to-everyone", "open-to-everyone", "opened", "opened", "page", "pause", "read", "resume", "run", "stop", "withdraw"]
    assert sorted(path.rsplit("/", 1)[-1] for path, _methods in missing if path not in chosen) == without_text


CARD = {"job/conversation": "thread_id", "job/files/{number}": "name"}
CHOICES = ("connections/{connection_id}", "my-connections/{service_id}/choice", "connections/{connection_id}/choice")


async def test_what_a_new_synth_and_a_choice_bring_is_refused_with_a_nul(person, monkeypatch):
    """These are there only once ``synth_start`` is open. None of it is free text, so nothing is cleaned."""
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    browser, _ids = person
    for path in CHOICES:
        for sent in ("wi\x00th", "with\ud800"):
            answered = await browser.put("/api/agent-instances/" + "f" * 32 + "/" + path.format(connection_id="one", service_id="one"), content=json.dumps({"choice": sent}), headers={"content-type": "application/json"})
            assert answered.status_code == 422, (path, answered.text)
    for path, field in CARD.items():
        for sent in ("wi\x00th", "with\ud800"):
            answered = await browser.put("/api/agent-instances/" + "f" * 32 + "/" + path.format(number=0), content=json.dumps({field: sent}), headers={"content-type": "application/json"})
            assert answered.status_code == 422, (path, answered.text)
    synth = {"creation_id": operation(), "name": "Analyst", "sharing": "private", "brief": "Look"}
    for more in (
        {"needs": [{"file": "A m\x00ap", "for": "message"}]},
        {"needs": [{"time": "Mon\x00day"}]},
        {"needs": [{"service": "ma\x00il"}]},
        {"job": {"id": "ma\x00ps", "digest": "a" * 64}},
        {"sharing": "shared", "copy_of": "f" * 31 + "\x00"},
    ):
        answered = await browser.post("/api/agent-instances", json=synth | more)
        assert answered.status_code == 422, (more, answered.text)


async def test_a_type_written_in_capitals_is_json_too(person):
    browser, ids = person
    changed = await browser.patch(f"/api/projects/{ids['project']}", content=json.dumps({"instructions": "No\x00te"}), headers={"content-type": "Application/JSON"})
    assert (changed.status_code, changed.json()["instructions"]) == (200, "Note"), changed.text


async def test_a_route_without_a_body_does_not_read_one(person):
    browser, ids = person
    deep = "[" * 100_000 + "]" * 100_000
    answered = await browser.post(f"/api/projects/{ids['project']}/archive", content=deep, headers={"content-type": "application/json"})
    assert answered.status_code == 200, answered.text


async def test_half_a_surrogate_in_an_address_is_an_unknown_name(person):
    """The server reads it as the sign for an unreadable character, which can be stored."""
    browser, _ids = person
    assert (await browser.get("/api/projects/a%ED%A0%80b")).status_code == 404
    assert (await browser.get("/api/console/runs?status=a%ED%A0%80b")).status_code == 200


@pytest.mark.parametrize("sent_as", ["email", "password"])
async def test_signing_in_with_a_nul_is_a_wrong_sign_in_and_counted(person, installation, sent_as):
    browser, _ids = person
    email, password = ("no\x00body@example.com", "wrong") if sent_as == "email" else ("nobody@example.com", "wr\x00ong")
    async with installation.browser() as stranger:
        ordinary = await sign_in(stranger, "somebody@example.com", "wrong")
        for _ in range(get_app_config().auth.local.effective_account_max_attempts):
            answered = await sign_in(stranger, email, password)
            assert (answered.status_code, answered.json()) == (401, ordinary.json())
    locked = (await browser.get("/api/v1/auth/lockouts")).json()["lockouts"]
    assert [row["label"] for row in locked if row["kind"] == "account"] == [email]


async def test_another_failure_of_the_database_goes_on_as_it_was():
    with pytest.raises(OperationalError):
        await unstorable_handler(None, OperationalError("SELECT 1", ("a\x00b",), OSError("connection lost")))


async def test_a_synchronous_connection_refuses_it_in_its_own_way(database_options):
    if database_options["backend"] == "sqlite":
        pytest.skip("SQLite holds a NUL")
    url = make_url(database_options["url"]).set(drivername="postgresql+psycopg")
    if ssl := url.query.get("ssl"):  # asyncpg's name for what psycopg calls sslmode
        url = url.difference_update_query(["ssl"]).update_query_dict({"sslmode": ssl})
    engine = create_engine(url)
    try:
        with engine.connect() as connection, pytest.raises(DBAPIError) as refused:
            connection.execute(text("SELECT id FROM projects WHERE id = :id"), {"id": "a\x00b"})
    finally:
        engine.dispose()
    assert (await unstorable_handler(None, refused.value)).status_code == 404


async def test_words_to_search_for_lose_it(person):
    browser, _ids = person
    assert (await browser.patch(f"/api/threads/{THREAD}", json={"title": "Rates of May"})).status_code == 200
    found = await browser.post("/api/threads/search", json={"query": "of\x00 May"})
    assert (found.status_code, [thread["thread_id"] for thread in found.json()]) == (200, [THREAD]), found.text
