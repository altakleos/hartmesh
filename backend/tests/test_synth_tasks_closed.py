"""Tasks at set times are open; where the gate is closed, nobody meets anything of them.

``fixtures/synth_tasks_closed.json`` holds what the release before this work
answered. The whole answers are compared, so one added field fails. If another
change alters an answer on purpose, record again with ``RECORD_AS_BEFORE=1``
and read the difference: it must hold that change alone. Each part of the work
that reaches a released answer adds that answer here.
"""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from _storage_spaces_test_support import ALICE
from fastapi.testclient import TestClient
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import work as work
from test_features_router import _app_with_config
from test_scheduled_task_details import _gateway
from test_scheduled_task_details import stores as stores

from deerflow.agent_instances import timed_tasks

RECORDED = Path(__file__).parent / "fixtures" / "synth_tasks_closed.json"
NOW = datetime(2026, 1, 2, tzinfo=UTC)
# Every route, schema and field the work adds to the Gateway's description.
# Each part of the work adds its own here.
ACTS = {"/api/synth-tasks", "/api/synth-tasks/{task_id}", *(f"/api/synth-tasks/{{task_id}}/{act}" for act in ("pause", "resume", "run", "withdraw"))}
ATTENTION = {"/api/attention", "/api/synth-tasks/{task_id}/opened", "/api/agent-instances/{instance_id}/work/{work_id}/opened", "OpenedTask"}
READS = {"/api/synth-tasks/{task_id}/earlier", "/api/tasks/scheduled", "/api/agent-instances/{instance_id}/tasks"}
STARTS = {"/api/agent-instances/{instance_id}/work/start", "MakeAndStart"}
SWITCH = {"/api/agent-instances/{instance_id}/work/{work_id}/open-to-everyone", "/api/synth-tasks/{task_id}/open-to-everyone", "TurnSwitch", "open_to_everyone"}
OTHERS = {"/api/agent-instances/{instance_id}/others-tasks", "/api/agent-instances/{instance_id}/others-tasks/{work_id}/stop", "StopOthers"}
ADDED_NAMES = {"synth_tasks", "done_when", "MakeTask", "ChangeTask", "TaskAct", "Times"} | ACTS | READS | ATTENTION | STARTS | SWITCH | OTHERS


def _as_recorded(answers, name):
    answers = json.loads(json.dumps(answers))
    if os.getenv("RECORD_AS_BEFORE"):
        recorded = json.loads(RECORDED.read_text(encoding="utf-8")) if RECORDED.exists() else {}
        recorded[name] = answers
        RECORDED.write_text(json.dumps(recorded, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert answers == json.loads(RECORDED.read_text(encoding="utf-8"))[name]


def _settled(answers):
    """Give every id and moment the name of its first appearance."""
    seen = {}

    def named(kind):
        return lambda found: seen.setdefault(found.group(), f"<{kind} {sum(name.startswith('<' + kind) for name in seen.values()) + 1}>")

    text = re.sub(r"\b[0-9a-f]{64}\b", "<digest>", json.dumps(answers))
    text = re.sub(r"\b[0-9a-f]{32}\b", named("id"), text)
    return json.loads(re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d)", "<moment>", text))


RELEASED = timed_tasks.SYNTH_TASKS_READY


@pytest.fixture(autouse=True)
def closed(monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)


def test_this_release_opens_tasks_at_set_times():
    assert RELEASED is True


@pytest.mark.asyncio
async def test_the_released_assignment_routes_answer_as_before(work, monkeypatch):
    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers.agent_work import router
    from deerflow.config.app_config import AppConfig

    service, instance, _sf = work
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider", "replicas": 3}}))
    app = request_app(service.agents, actor=ALICE)
    app.include_router(router)
    base = f"/api/agent-instances/{instance.id}/work"
    said = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:

        async def keep(name, response):
            said[name] = [response.status_code, response.json()]
            return response.json()

        def given(number, **changes):
            return {"operation_id": f"{number:032x}", "objective": "Review the guide", "success_criteria": "List the gaps", **changes}

        without = given(1)
        del without["success_criteria"]
        await keep("made without the field", await client.post(base, json=without))
        for name, value in (("empty", ""), ("blank", " \n "), ("null", None), ("a number", 7), ("too long", "x" * 4097)):
            await keep(f"made with it {name}", await client.post(base, json=given(2, success_criteria=value)))
        record = await keep("made", await client.post(base, json=given(3, success_criteria="  List the gaps  ")))
        path = f"{base}/{record['id']}"

        def edit(number, **changes):
            return {"operation_id": f"{number:032x}", "action": "edit", "expected_revision": 1, "expected_assignment_revision": 1, **changes}

        for name, value in (("empty", ""), ("blank", " \n "), ("null", None), ("a number", 7), ("too long", "x" * 4097)):
            await keep(f"changed to {name}", await client.post(f"{path}/commands", json=edit(4, success_criteria=value)))
        await keep("changed", await client.post(f"{path}/commands", json=edit(5, success_criteria="List every gap")))
        await keep("list", await client.get(base))
        await keep("read", await client.get(path))
        await keep("history", await client.get(f"{path}/history"))
    schemas = app.openapi()["components"]["schemas"]
    said["description"] = {"paths": sorted(app.openapi()["paths"]), "DelegateWork": schemas["DelegateWork"], "WorkCommand": schemas["WorkCommand"]}
    _as_recorded(_settled(said), "assignment routes")


@pytest.mark.asyncio
async def test_the_released_routes_of_the_assistants_tasks_answer_as_before(stores, monkeypatch):
    from fastapi import FastAPI

    from app.gateway.routers import scheduled_tasks

    monkeypatch.setattr(scheduled_tasks, "is_scheduler_running", lambda _request: True)
    monkeypatch.setattr(scheduled_tasks, "get_config", lambda: SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60)))
    given = {"title": "Tea", "prompt": "Compare the prices of tea. List them.", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}, "timezone": "UTC"}
    said = {}
    async with _gateway(stores) as client:

        async def keep(name, method, path, body=None):
            response = await client.request(method, f"/api/scheduled-tasks{path}", json=body)
            said[name] = [response.status_code, response.json()]
            return response.json()

        without = {key: value for key, value in given.items() if key != "title"}
        for name, body in (("nothing", without), ("null", {**given, "title": None}), ("an empty one", {**given, "title": ""}), ("a number", {**given, "title": 7})):
            await keep(f"made with {name} as its name", "POST", "", body)
        await keep("made with a blank name", "POST", "", {**given, "title": " "})
        path = "/" + (await keep("made", "POST", "", {**given, "done_when": 7}))["id"]
        for name, value in (("null", None), ("empty", ""), ("another", "Coffee")):
            await keep(f"renamed to {name}", "PATCH", path, {"title": value, "done_when": "One page"})
        await keep("other words", "PATCH", path, {"prompt": "Send reminders. Be kind."})
        await keep("read", "GET", path)
    app = FastAPI()
    app.include_router(scheduled_tasks.router)
    schemas = app.openapi()["components"]["schemas"]
    said["description"] = {name: schemas[name] for name in ("ScheduledTaskCreateRequest", "ScheduledTaskUpdateRequest")}
    _as_recorded(_settled(said), "the assistant's tasks")


def _names(described):
    """Every key of the description: routes, schemas and fields among them."""
    if isinstance(described, dict):
        return set(described).union(*map(_names, described.values()))
    return set().union(*map(_names, described)) if isinstance(described, list) else set()


def test_the_description_of_the_gateway_names_them_only_while_the_gate_is_open(monkeypatch):
    from app.gateway.app import create_app

    closed = create_app().openapi()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    opened = create_app().openapi()

    assert [name for name in ADDED_NAMES if name in json.dumps(closed)] == []
    # What is released says "attempt" in its sentences, so only the field with this name is new.
    assert _names(opened) - _names(closed) == ADDED_NAMES | {"attempt"}


def test_the_features_say_nothing_of_them(monkeypatch):
    """The whole answer stands in ``test_features_router``; closed, it lacks one field."""
    from app.gateway.routers import features

    monkeypatch.setattr(features, "local_registration_open", lambda: False)
    with TestClient(_app_with_config(agents_api_enabled=True)) as client:
        closed = client.get("/api/features").json()
        monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
        opened = client.get("/api/features").json()
    assert "synth_tasks" not in closed
    assert opened == {**closed, "synth_tasks": True}


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_telegram_offers_the_same_commands_and_shows_the_same_cards(locale):
    from app.telegram_bots.assignment_cards import present_assignment
    from app.telegram_bots.assignment_typing import present_prompt
    from app.telegram_bots.profile import _MENUS
    from app.telegram_bots.render import render_plain
    from app.telegram_bots.work_management_cards import present_management
    from app.telegram_bots.work_news import present_news
    from app.telegram_bots.work_news_sources import WorkNewsRead
    from app.telegram_bots.work_views import present_work_detail

    draft = {"objective": "Review the <guide>", "success_criteria": "List\nthe gaps", "due_at": None, "due_text": None}
    facts = {"draft_id": "d" * 32, "draft": draft, "source": "command", "due_note": True, "can_save": True, "can_start": True, "expires_at": (NOW + timedelta(hours=24)).isoformat()}
    record = {
        "id": "a" * 32,
        "instance_id": "b" * 32,
        "creator_id": "owner",
        **draft,
        "status": "open",
        "progress": "Reading",
        "revision": 1,
        "assignment_revision": 1,
        "attempt": None,
        "execution_available": True,
        "needs_mandate_reconciliation": False,
    }

    def read(key, work):
        return WorkNewsRead("w" * 32, key, {"name": "Maya", "due": None}, True, work, "a" * 64, "b" * 64)

    def shown(view):
        return {"texts": [part["html"] for part in view.parts], "buttons": [[button.get("kind") for button in row] for row in view.keyboard]}

    basis = {"locale": locale, "public_base_url": None}
    prompt = {"intent": {"purpose": "assign_edit"}, "preview": {"draft": draft, "words": None, "due": None, "due_note": False}}
    said = {
        "commands": {kind: [[word, render_plain("menu.stop_work" if word == "stop" and kind == "instance" else f"menu.{word}", locale, name="Maya", product="Example")] for word in words] for kind, words in _MENUS.items()},
        "new card": shown(present_assignment(read("assignment.card", {**facts, "phase": "draft"}), basis, SimpleNamespace())),
        "edit card": shown(present_management(read("management.edit", {**facts, "phase": "draft"}), basis, SimpleNamespace())),
        "edit question": shown(present_prompt(read("management.prompt", prompt), basis)),
        "detail": shown(present_work_detail(record, owner_id="owner", permissions="owner", held=("agents:read", "agents:write"), locale=locale, person="Kim", date="2026-01-02")),
        "proposed": shown(present_news("work.proposed", values={"objective_full": draft["objective"], "success_criteria": draft["success_criteria"]}, locale=locale, protected=False)),
    }
    _as_recorded(said, f"telegram {locale}")
