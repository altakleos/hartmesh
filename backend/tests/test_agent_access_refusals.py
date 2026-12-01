"""When one of the functions that decide refuses, every route that depends on it refuses."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from _telegram_work_test_support import work_environment
from sqlalchemy import false, select
from sqlalchemy.orm import aliased
from test_agent_access_answers import ROUTES, _telegram, answers
from test_agent_access_answers import surface as surface
from test_agent_instances import instances as instances
from test_telegram_instance_file_admission import file_admission as file_admission
from test_telegram_instance_file_exports import exports as exports
from test_telegram_instance_publication import publication as publication
from test_telegram_policy import policy_api as policy_api
from test_telegram_router import api as api

from app.telegram_bots.authority import AccessOff, AuthorityUnavailable
from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.spaces.contract import HostActor, Permission, SpaceDenied

THREADS = {
    "thread",
    "thread-state",
    "thread-history",
    "thread-rename",
    "thread-run",
    "thread-runs",
    "thread-uploads",
    "thread-delete",
    "artifact",
    "artifact-download",
    "conversation-agent",
    "attach",
    "attach-scoped",
    "attach-operation",
    "attach-copy",
}
FILES = {"folder", "selection", "text", "content", "download", "home-operation", "save-file", "save-scoped-file", "change-files", "change-scoped-files", "artifact", "artifact-download"}
MEMORY = {"memory", "memory-export", "clear-memory", "import-memory", "add-fact", "change-fact", "delete-fact"}
LIFECYCLE = {"pause", "delete", "restore", "grant", "abandon"}
MANAGING = (
    {"grants", "remove-unfinished", "copy", "give-connection", "remove-connection", "rename", "decline", "adopt", "proposals", "proposal", "command", "ask", "thread-history", "thread-rename", "thread-delete"}
    | LIFECYCLE
    | {"save-file", "save-scoped-file", "change-files", "change-scoped-files", "home-operation"}
    | (MEMORY - {"memory", "memory-export"})
)
LISTS = {"attention"}


def _refuse_access(monkeypatch):
    async def nobody(*_args, **_kwargs):
        return []

    monkeypatch.setattr(agent_access, "access", AsyncMock(return_value=None))
    monkeypatch.setattr(agent_access, "people", lambda: aliased(AgentInstanceGrantRow, select(AgentInstanceGrantRow).where(false()).subquery()))
    monkeypatch.setattr(agent_access, "everyone", nobody)


def _refuse_owner(monkeypatch):
    monkeypatch.setattr(agent_access, "manages", lambda *_args: False)
    monkeypatch.setattr(agent_access, "owner", AsyncMock(return_value=None))


def _refuse_reading(monkeypatch):
    for name, answer in (("clause", false()), ("allowed", False), ("locked_permission", False), ("_can_read", False)):
        monkeypatch.setattr(AgentConversations, name, AsyncMock(return_value=answer))


def _refuse_area(monkeypatch):
    def closed(instance, actor, **_admitted):
        return HostActor(actor.kind, actor.subject_id, instance.home_id, AsyncMock(return_value=Permission(0)))

    monkeypatch.setattr(agent_access, "area", closed)


REFUSALS = {"access": (_refuse_access, set(ROUTES)), "owner": (_refuse_owner, MANAGING), "reading": (_refuse_reading, THREADS), "area": (_refuse_area, FILES | MEMORY | LIFECYCLE)}


@pytest.mark.asyncio
@pytest.mark.parametrize("function", REFUSALS)
async def test_a_function_that_refuses_closes_each_route_that_depends_on_it(surface, monkeypatch, function):
    refuse, families = REFUSALS[function]
    refuse(monkeypatch)
    found = await answers(surface, "all")
    admitted = {name for name in families - LISTS if not (isinstance(found[name], tuple) and found[name][0] in {403, 404})}
    assert admitted == set()


@pytest.mark.asyncio
async def test_with_every_function_refusing_no_route_admits_anybody(surface, monkeypatch):
    for refuse, _families in REFUSALS.values():
        refuse(monkeypatch)
    for caller in ("chat-inspect", "all"):
        found = await answers(surface, caller)
        assert {name for name in ROUTES if name not in LISTS and not (isinstance(found[name], tuple) and found[name][0] in {403, 404})} == set()


@pytest.mark.asyncio
async def test_a_refusal_of_the_owner_function_leaves_reading_open(surface, monkeypatch):
    _refuse_owner(monkeypatch)
    found = await answers(surface, "all")
    assert found["read"] == found["folder"] == found["memory"] == found["works"] == found["thread-runs"] == 200
    assert found["delegate"] == found["attach"] == 201


@pytest.mark.asyncio
async def test_telegrams_agent_routes_refuse_with_the_functions(policy_api, monkeypatch):
    _refuse_access(monkeypatch)
    _refuse_owner(monkeypatch)
    read, write, setup = await _telegram(policy_api, "chat")
    assert (read[0], read[1]["reason"]) == (write[0], write[1]["reason"]) == (403, "manage-required")
    assert (setup[0], setup[1]["reason"]) == (404, "agent-not-found")
    body = (await policy_api.client.get("/api/telegram-bots")).json()
    assert body["policies"] == body["read_by_others"] == []


@pytest_asyncio.fixture
async def telegram_work(db, monkeypatch):
    return await work_environment(db, monkeypatch)


@pytest.mark.asyncio
async def test_telegrams_sending_and_attention_refuse_with_the_functions(telegram_work, monkeypatch):
    from app.telegram_bots.attention_authority import prepare_attention

    e = telegram_work
    host = SimpleNamespace(work=e.human.work, links=e.db.links, authority=e.live.authority)
    current = await prepare_attention(host, e.link)
    await current()
    assert await e.live.authority.instance_send_policy(e.link, require_use=True) == "allowed"
    _refuse_access(monkeypatch)
    with pytest.raises(AgentDenied):
        await e.live.authority.instance_view(e.link)
    with pytest.raises((AgentDenied, AuthorityUnavailable)):
        await e.live.authority.instance_send_policy(e.link, require_use=True)
    with pytest.raises((AgentDenied, AuthorityUnavailable)):
        await (await prepare_attention(host, e.link))()
    with pytest.raises(AgentDenied):
        await e.human.work.list(actor=e.actor, instance_id=e.instance.id)
    with pytest.raises(AgentDenied):
        await e.human.get(actor=e.actor, request_id=e.request["id"])


@pytest.mark.asyncio
async def test_telegrams_files_refuse_with_the_functions(exports, monkeypatch):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    _refuse_access(monkeypatch)
    with pytest.raises((AgentDenied, SpaceDenied, AccessOff)):
        await access.read("/mnt/user-data/outputs/result.txt", max_bytes=20)
    with pytest.raises((AgentDenied, SpaceDenied, AccessOff)):
        await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    assert not e.native_reads
