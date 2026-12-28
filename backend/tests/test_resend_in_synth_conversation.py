"""Send again in a synth's conversation, where the attached files are in the synth's storage and no run is active."""

import asyncio
import errno
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import BOB, operation
from _synth_files_test_support import CAROL, DAVE, UNAVAILABLE, make_surface
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import Field
from sqlalchemy import delete
from support.run_config import run_model
from test_agent_instances import instances as instances
from test_run_worker_delivery import _make_bridge

from app.gateway import deps, services
from app.gateway.routers import thread_runs
from deerflow.agent_instances import runtime
from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware
from deerflow.agents.middlewares.uploads_middleware import UploadsMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.runtime import RunStatus
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.filesystem import ConfinedFilesystem
from deerflow.utils import file_io

GONE = {"detail": "Attachment unavailable"}
NAMES = ("hive-notes.txt", "frame-count.txt")


class Model(FakeMessagesListChatModel):
    """Fails while ``down``, and keeps what it was asked."""

    down: list = Field(default_factory=lambda: [True])
    asked: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    async def _agenerate(self, messages, *args, **kwargs):
        self.asked.append(messages)
        if self.down[0]:
            raise RuntimeError("no model answers")
        return await super()._agenerate(messages, *args, **kwargs)


class Conversation:
    """A synth conversation with an agent that answers, or does not, as ``model`` says."""

    def __init__(self, surface, thread, model):
        self.surface, self.thread, self.model, self.files = surface, thread, model, []
        self.runs = f"/api/threads/{thread}/runs"

    async def attach(self, name, content):
        response = await self.surface.attach(BOB, self.thread, name, content)
        assert response.status_code == 201, response.text
        self.files.append({"filename": name, "size": len(content), "path": response.json()["sandbox_path"], "status": "uploaded"})

    async def send(self, **extra):
        message = {"type": "human", "content": [{"type": "text", "text": "Which hives need feeding?"}], "additional_kwargs": {"files": self.files, **extra}}
        response = await self.surface.call(BOB, "POST", self.runs, json={"input": {"messages": [message]}})
        if response.status_code != 200:
            return response, None
        record = await self.surface.app.state.run_manager.get(response.json()["run_id"])
        await record.task
        assert record.status == (RunStatus.error if self.model.down[0] else RunStatus.success), record.error
        return response, record

    async def unanswered(self):
        """Send while no model answers; the id of the notice the person gets."""
        await self.send()
        state = await self.state()
        notice = state["messages"][-1]
        assert notice.additional_kwargs["error_type"] == "model_failure"
        self.model.down[0] = False
        return notice.id

    async def state(self):
        graph = services.resolve_agent_factory()()
        graph.checkpointer = self.surface.app.state.checkpointer
        return (await graph.aget_state({"configurable": {"thread_id": self.thread}})).values

    async def prepare(self, notice, person=BOB):
        return await self.surface.call(person, "POST", f"{self.runs}/resend/prepare", json={"message_id": notice})

    async def started(self):
        return len(await self.surface.app.state.run_store.list_by_thread(self.thread, user_id=None))


@pytest.fixture
def model():
    return Model(responses=[AIMessage("Hives two and five.")])


@pytest.fixture
def conversation(instances, monkeypatch, model):
    config = AppConfig.model_validate({"models": [run_model()], "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})

    async def prepare_environment(execution, **kwargs):
        return runtime.InstanceSandboxProvider(execution, SimpleNamespace(id="a" * 32, close=lambda: None), app_config=config, skill_revision="e" * 64)

    def factory(**kwargs):
        return create_agent(model, tools=[], middleware=[UploadsMiddleware(), ModelSwitchMiddleware(app_config=config)], state_schema=ThreadState)

    async def make(*sizes):
        surface = await make_surface(instances, monkeypatch)
        state = surface.app.state
        state.checkpointer, state.store, state.stream_bridge = InMemorySaver(), InMemoryStore(), _make_bridge()
        state.checkpoint_channel_mode, state.run_events_config, state.scheduled_task_service = "full", None, None
        monkeypatch.setattr(deps, "get_config", lambda: config)
        monkeypatch.setattr(runtime, "prepare_environment", prepare_environment)
        monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: factory)
        chat = Conversation(surface, await surface.chat(BOB, CAROL), model)
        for index, name in enumerate(NAMES):
            await chat.attach(name, b"x" * (sizes[index] if index < len(sizes) else 5))
        return chat

    set_app_config(config)
    yield make
    reset_app_config()


@pytest.mark.asyncio
async def test_a_message_with_files_is_sent_again(conversation, model):
    chat = await conversation()
    notice = await chat.unanswered()
    assert not await chat.surface.app.state.run_manager.has_inflight(chat.thread)

    prepared = await chat.prepare(notice)
    assert prepared.status_code == 200, prepared.text
    assert prepared.json() == {"text": "Which hives need feeding?", "files": chat.files, "knowledge_scope": None}

    response, record = await chat.send(resend_of=notice)
    assert response.status_code == 200, response.text
    state = await chat.state()
    assert [file["path"] for file in state["uploaded_files"]] == [file["path"] for file in chat.files]
    asked = str(model.asked[-1][-1].content)
    assert all(file["path"] in asked for file in chat.files)


@pytest.mark.asyncio
async def test_a_message_without_files_is_still_sent_again(conversation):
    chat = await conversation()
    chat.files = []
    notice = await chat.unanswered()
    assert (await chat.prepare(notice)).json()["files"] == []
    response, _ = await chat.send(resend_of=notice)
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before-preparing", "before-the-message"])
@pytest.mark.parametrize("change", ["gone", "other-size", "folder", "link"])
async def test_a_file_that_is_no_longer_the_same_refuses_the_whole_message(conversation, instances, change, when):
    # A folder's own size depends on the file system, so measure one and store that size.
    probe = next(iter(instances[3].verified.values())).data_path / "probe"
    probe.mkdir()
    size = probe.stat().st_size
    probe.rmdir()
    chat = await conversation(5, size)
    notice = await chat.unanswered()
    if when == "before-the-message":
        assert (await chat.prepare(notice)).status_code == 200
    target = await chat.surface.root() / f"conversations/{chat.thread}/uploads/{NAMES[1]}"
    target.unlink()
    if change == "other-size":
        target.write_bytes(b"x" * (size + 1))
    elif change == "folder":
        target.mkdir()
        assert target.stat().st_size == size
    elif change == "link":
        other = target.with_name("copy.txt")
        other.write_bytes(b"x" * size)
        target.symlink_to(other.name)
        assert target.stat().st_size == size
    before = await chat.started()

    if when == "before-preparing":
        response = await chat.prepare(notice)
    else:
        response, _ = await chat.send(resend_of=notice)

    assert (response.status_code, response.json()) == (409, GONE)
    assert await chat.started() == before


@pytest.mark.asyncio
async def test_somebody_who_may_not_use_the_conversation_learns_nothing(conversation):
    chat = await conversation()
    notice = await chat.unanswered()
    refused = await chat.prepare(notice, person=DAVE)
    assert refused.status_code == 404
    async with chat.surface.sf() as session, session.begin():
        await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == BOB.subject_id))
    ended = await chat.prepare(notice)
    assert ended.status_code == 404
    assert "hive-notes" not in refused.text + ended.text


async def _end_access(chat):
    async with chat.surface.sf() as session, session.begin():
        await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == BOB.subject_id))


async def _leave(chat):
    from test_agent_conversations import join

    await join(chat.surface.sf, {"thread_id": chat.thread}, BOB, left=True)


async def _move_storage(chat):
    async with chat.surface.sf() as session, session.begin():
        (await session.get(SpaceRow, chat.surface.agent.home_id)).generation += 1


async def _retire_synth(chat):
    await chat.surface.set(status="deleted")


async def _take_the_synths_grant(chat):
    async with chat.surface.sf() as session, session.begin():
        await session.execute(delete(SpaceGrantRow).where(SpaceGrantRow.space_id == chat.surface.agent.home_id))


def _before_the_files_are_read(chat, monkeypatch, happen):
    """Do ``happen`` once the person has been let in, just ahead of the look at the files."""
    files = chat.surface.agents.files
    original = files.entry_stats

    async def entry_stats(**kwargs):
        await happen(chat)
        return await original(**kwargs)

    monkeypatch.setattr(files, "entry_stats", entry_stats)


@pytest.mark.asyncio
@pytest.mark.parametrize("happen", [_end_access, _leave, _move_storage, _retire_synth, _take_the_synths_grant])
@pytest.mark.parametrize("call", ["prepare", "message"])
async def test_access_lost_before_the_files_are_read(conversation, monkeypatch, happen, call):
    chat = await conversation()
    notice = await chat.unanswered()
    # A missing file must not show through: the answer is that of lost access.
    (await chat.surface.root() / f"conversations/{chat.thread}/uploads/{NAMES[0]}").unlink()
    _before_the_files_are_read(chat, monkeypatch, happen)
    before = await chat.started()

    response = await chat.prepare(notice) if call == "prepare" else (await chat.send(resend_of=notice))[0]

    assert (response.status_code, response.json()) == (404, UNAVAILABLE)
    assert await chat.started() == before


def _while_the_person_is_let_in(chat, monkeypatch, happen):
    """Do ``happen`` between building what the check reads with and its admission, and only for the check of the files."""
    authority = chat.surface.authority
    admission, current = authority.context_admission, thread_runs._current_uploads
    checking = []

    async def current_uploads(*args):
        checking.append(True)
        try:
            return await current(*args)
        finally:
            checking.clear()

    async def context_admission(execution):
        if checking:
            await happen(chat)
        return await admission(execution)

    monkeypatch.setattr(thread_runs, "_current_uploads", current_uploads)
    monkeypatch.setattr(authority, "context_admission", context_admission)


@pytest.mark.asyncio
@pytest.mark.parametrize("happen", [_move_storage, _retire_synth, _take_the_synths_grant])
@pytest.mark.parametrize("call", ["prepare", "message"])
async def test_access_lost_while_the_person_is_let_in(conversation, monkeypatch, happen, call):
    chat = await conversation()
    notice = await chat.unanswered()
    _while_the_person_is_let_in(chat, monkeypatch, happen)
    before = await chat.started()

    response = await chat.prepare(notice) if call == "prepare" else (await chat.send(resend_of=notice))[0]

    assert (response.status_code, response.json()) == (404, UNAVAILABLE)
    assert await chat.started() == before


@pytest.mark.asyncio
async def test_storage_that_cannot_be_read_is_neither_a_missing_file_nor_lost_access(conversation, instances, monkeypatch):
    chat = await conversation()
    notice = await chat.unanswered()

    async def unmounted(chat):
        def verify(*args, **kwargs):
            raise BackingUnavailable("The provider backing is unavailable")

        monkeypatch.setattr(instances[3], "verify", verify)

    _before_the_files_are_read(chat, monkeypatch, unmounted)
    response = await chat.prepare(notice)
    assert (response.status_code, response.json()) == (501, {"detail": "File access is unavailable on this host."})


@pytest.mark.asyncio
async def test_storage_that_is_being_changed_says_so(conversation, monkeypatch):
    chat = await conversation()
    notice = await chat.unanswered()

    async def restoring(chat):
        await chat.surface.pending({"action": "restore"}, key=operation())

    _before_the_files_are_read(chat, monkeypatch, restoring)
    response = await chat.prepare(notice)
    assert (response.status_code, response.json()["reason"]) == (409, "storage-busy")


@pytest.mark.asyncio
async def test_a_read_fault_stays_a_fault(conversation, monkeypatch):
    chat = await conversation()
    notice = await chat.unanswered()

    def fails(self, path):
        raise OSError(errno.EIO, "read failed", path)

    monkeypatch.setattr(ConfinedFilesystem, "entry_stat", fails)
    with pytest.raises(OSError, match="read failed"):
        await chat.prepare(notice)


@pytest.mark.asyncio
async def test_the_check_holds_no_file_thread_while_it_waits(conversation, monkeypatch):
    chat = await conversation()
    notice = await chat.unanswered()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="file-io")
    monkeypatch.setattr(file_io, "_FILE_IO_EXECUTOR", pool)
    directory = chat.surface.agents.directory
    known = directory.human

    async def lookup(reference):
        await file_io.run_file_io(lambda: None)
        return await known(reference)

    directory.human = chat.surface.agents.files.registry._resolver._human = lookup
    try:
        response = await asyncio.wait_for(chat.prepare(notice), 20)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    assert response.status_code == 200, response.text
    assert [file["filename"] for file in response.json()["files"]] == list(NAMES)
