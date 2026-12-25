"""Each person's model and thinking time for each chat, on SQLite, and on PostgreSQL with ``TEST_POSTGRES_URI``."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.base import Base
from deerflow.persistence.postgres_schema import build_asyncpg_connect_args
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_model_choices import NOTHING, Choice, Holding, ThreadModelChoiceRow, ThreadModelChoices
from deerflow.persistence.user.model import UserPreferenceRow, UserRow

THEN = datetime(2026, 1, 1, tzinfo=UTC)
LARGE = Choice("large", "ultra")


@pytest.fixture(params=["sqlite", "postgres"])
async def sessions(request, tmp_path):
    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        parts = urlsplit(uri)
        query = urlencode([(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key not in {"sslmode", "channel_binding"}])
        schema = f"model_choices_{uuid.uuid4().hex}"
        engine = create_async_engine(urlunsplit(parts._replace(scheme="postgresql+asyncpg", query=query)), connect_args=build_asyncpg_connect_args(schema))
    else:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'choices.db'}")
    async with engine.begin() as connection:
        if schema:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as session:
        for person in ("ann", "ben"):
            session.add(UserRow(id=person, email=f"{person}@example.test", system_role="user"))
        session.add_all(
            [
                ThreadMetaRow(thread_id="t-ann", user_id="ann", metadata_json={}, created_at=THEN, updated_at=THEN),
                ThreadMetaRow(thread_id="t-ann-2", user_id="ann", metadata_json={}, created_at=THEN, updated_at=THEN),
                ThreadMetaRow(thread_id="t-ben", user_id="ben", metadata_json={}, created_at=THEN, updated_at=THEN),
            ]
        )
    yield factory
    if schema:
        async with engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    await engine.dispose()


@pytest.fixture
def choices(sessions):
    return ThreadModelChoices(sessions)


async def rows(sessions):
    async with sessions() as session:
        found = (await session.execute(select(ThreadModelChoiceRow))).scalars()
        return {(row.thread_id, row.user_id): Choice(row.model_name, row.mode) for row in found}


async def add(sessions, *found):
    async with sessions.begin() as session:
        session.add_all(found)


@pytest.mark.anyio
async def test_each_person_has_their_own_in_one_chat(sessions, choices):
    assert await choices.get("t-ann", "ann") is None
    assert await choices.keep("t-ann", "ann", LARGE) is True
    assert await choices.keep("t-ann", "ben", Choice(None, "flash")) is True
    assert await choices.get("t-ann", "ann") == LARGE
    assert await choices.get("t-ann", "ben") == Choice(None, "flash")
    assert await choices.get("t-ann-2", "ann") is None

    # The last one holds. "Nothing chosen" is kept, too: it is not the same as never asked.
    await choices.keep("t-ann", "ann", NOTHING)
    assert await choices.get("t-ann", "ann") == NOTHING
    assert await choices.get("t-ann", "ben") == Choice(None, "flash")


@pytest.mark.anyio
async def test_keeping_one_changes_nothing_of_the_chat(sessions, choices):
    async def chat():
        async with sessions() as session:
            row = await session.get(ThreadMetaRow, "t-ann")
            return row.metadata_json, row.updated_at, row.status

    before = await chat()
    await choices.keep("t-ann", "ann", LARGE)
    assert await chat() == before


@pytest.mark.anyio
async def test_a_chat_that_is_gone_keeps_none(sessions, choices):
    assert await choices.keep("t-gone", "ann", LARGE) is False
    await choices.keep("t-ann", "ann", LARGE)
    await choices.keep("t-ann", "ben", LARGE)
    await choices.keep("t-ben", "ben", LARGE)
    await choices.delete_by_thread("t-ann")
    assert await rows(sessions) == {("t-ben", "ben"): LARGE}


@pytest.mark.anyio
async def test_two_at_once_leave_one(sessions, choices):
    await asyncio.gather(*(choices.keep("t-ann", "ann", Choice(name, None)) for name in ("large", "small")))
    assert await rows(sessions) in ({("t-ann", "ann"): Choice("large", None)}, {("t-ann", "ann"): Choice("small", None)})


@pytest.mark.anyio
async def test_a_branch_takes_over_what_its_maker_chose(sessions, choices):
    await choices.keep("t-ann", "ann", LARGE)
    await choices.keep("t-ann", "ben", Choice("small", None))
    await choices.copy("t-ann", "t-ann-2", "ann")
    assert await rows(sessions) == {("t-ann", "ann"): LARGE, ("t-ann", "ben"): Choice("small", None), ("t-ann-2", "ann"): LARGE}
    # Nothing to take over.
    await choices.copy("t-ben", "t-ann-2", "ben")
    assert ("t-ann-2", "ben") not in await rows(sessions)


# ── what a chat app kept with the conversation before ─────────────────────────


@pytest.mark.anyio
async def test_a_model_chosen_in_a_chat_app_holds_until_there_is_a_choice(sessions, choices):
    await add(
        sessions,
        ThreadMetaRow(thread_id="t-app", user_id="ann", metadata_json={"channel_source": {}, "channel_model_name": " large "}),
        ThreadMetaRow(thread_id="t-nobodys", user_id=None, metadata_json={"channel_model_name": "large"}),
        ThreadMetaRow(thread_id="t-odd", user_id="ann", metadata_json={"channel_model_name": 7}),
    )
    assert await choices.get("t-app", "ann") == await choices.get("t-nobodys", "ben") == Choice("large", None)
    # It was chosen by whoever the conversation belongs to.
    assert await choices.get("t-app", "ben") is None
    assert await choices.get("t-odd", "ann") is None
    await choices.keep("t-app", "ann", NOTHING)
    assert await choices.get("t-app", "ann") == NOTHING


# ── what new chats start with ─────────────────────────────────────────────────


@pytest.mark.anyio
async def test_initial_values_live_in_the_preferences(sessions, choices):
    assert await choices.for_new_chats("ann") is None
    assert await choices.keep_for_new_chats("ann", LARGE) is True
    assert (await choices.for_new_chats("ann"), await choices.for_new_chats("ben")) == (LARGE, None)
    # No chat that exists follows.
    assert await rows(sessions) == {}
    await choices.keep_for_new_chats("ann", NOTHING)
    assert await choices.for_new_chats("ann") == NOTHING
    assert await choices.keep_for_new_chats("nobody", LARGE) is False


@pytest.mark.anyio
async def test_a_setting_that_makes_no_sense_counts_as_none(sessions, choices):
    await add(sessions, UserPreferenceRow(user_id="ann", key="model_name", value=7), UserPreferenceRow(user_id="ann", key="mode", value="sideways"))
    assert await choices.for_new_chats("ann") == NOTHING


# ── a browser hands over what it kept ─────────────────────────────────────────


@pytest.fixture
async def several(sessions):
    """Chats of every kind that ann can have."""
    await add(
        sessions,
        ThreadMetaRow(thread_id="t-app", user_id="ann", metadata_json={"channel_source": {"type": "chat"}}),
        ThreadMetaRow(thread_id="t-app-chosen", user_id="ann", metadata_json={"channel_source": {}, "channel_model_name": "app"}),
        ThreadMetaRow(thread_id="t-synth", user_id="ben", metadata_json={}),
        ThreadMetaRow(thread_id="t-synth-left", user_id="ann", metadata_json={}),
        ThreadMetaRow(thread_id="t-shared", user_id=None, metadata_json={}),
        RunRow(run_id="r-1", thread_id="t-synth", user_id="ann", status="success"),
        RunRow(run_id="r-2", thread_id="t-synth", user_id="ann", status="success"),
    )
    async with sessions.begin() as session:
        # Only the binding matters here, not the synth it names.
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(text("SET LOCAL session_replication_role = replica"))
        session.add_all([AgentConversationRow(thread_id=name, instance_id="s", requester_id="ann", creation_id=name, kind="conversation") for name in ("t-synth", "t-synth-left")])


@pytest.mark.anyio
async def test_which_chats_are_theirs_and_which_have_to_be_asked_for(choices, several):
    theirs, to_ask = await choices.chats_of("ann", ["t-ben", "t-shared", "t-gone", "t-ann"])
    assert theirs == {"t-ann", "t-ann-2", "t-app", "t-app-chosen"}
    # A synth's conversation is opened by whoever may, also when somebody else began it.
    assert to_ask == {"t-ben", "t-shared", "t-synth", "t-synth-left"}


CHATS = {"t-ann", "t-ann-2", "t-app", "t-app-chosen", "t-synth"}


@pytest.mark.anyio
async def test_each_chat_gets_what_the_browser_would_have_sent(sessions, choices, several):
    await choices.keep("t-ann-2", "ann", Choice("small", None))
    await choices.hand_over("ann", CHATS, own={"t-ann": "own", "t-ann-2": "own", "t-ben": "own", "t-gone": "own", "t-app-chosen": "own"}, general=LARGE, new_chats=LARGE)
    assert await rows(sessions) == {
        ("t-ann", "ann"): Choice("own", "ultra"),
        # It has one already; so has the conversation of the chat app, where it was chosen.
        ("t-ann-2", "ann"): Choice("small", None),
        ("t-synth", "ann"): LARGE,
    }
    # What new chats start with never counted in a chat app: its answers stay as they were.
    assert await choices.get("t-app", "ann") is None
    assert await choices.get("t-app-chosen", "ann") == Choice("app", None)
    assert await choices.for_new_chats("ann") == LARGE


@pytest.mark.anyio
async def test_a_choice_for_a_chat_of_a_chat_app_is_handed_over_without_the_general_thinking_time(sessions, choices, several):
    await choices.hand_over("ann", CHATS, own={"t-app": "own"}, general=Choice(None, "flash"), new_chats=Choice(None, "flash"))
    assert (await rows(sessions))["t-app", "ann"] == Choice("own", None)


@pytest.mark.anyio
async def test_a_browser_that_kept_nothing_settles_nothing(sessions, choices, several):
    await choices.hand_over("ann", CHATS, own={}, general=NOTHING, new_chats=NOTHING)
    assert (await rows(sessions), await choices.for_new_chats("ann")) == ({}, None)
    # So a second browser, months later, still hands over what it has.
    await choices.hand_over("ann", CHATS, own={"t-ann": "own"}, general=Choice("large", None), new_chats=Choice("large", None))
    assert (await rows(sessions))["t-ann", "ann"] == Choice("own", None)
    assert await choices.for_new_chats("ann") == Choice("large", None)


@pytest.mark.anyio
async def test_a_second_browser_and_a_second_try_change_nothing_that_is_there(sessions, choices, several):
    await choices.hand_over("ann", {"t-ann"}, own={"t-ann": "own"}, general=LARGE, new_chats=LARGE)
    before = await rows(sessions)
    await choices.keep_for_new_chats("ann", NOTHING)
    await choices.hand_over("ann", {"t-ann"}, own={"t-ann": "other"}, general=Choice("other", None), new_chats=Choice("other", None))
    # Also where the person has taken the tick away since.
    assert (await rows(sessions), await choices.for_new_chats("ann")) == (before, NOTHING)


@pytest.mark.anyio
async def test_somebody_who_was_added_and_has_not_written_yet_gets_it_too(sessions, choices, several):
    async with sessions.begin() as session:
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(text("SET LOCAL session_replication_role = replica"))
        session.add_all([AgentConversationRow(thread_id=name, instance_id="s", requester_id="ben", creation_id=name, kind="conversation") for name in ("t-added", "t-no-more")])
        session.add_all([ThreadMetaRow(thread_id=name, user_id="ben", metadata_json={}) for name in ("t-added", "t-no-more")])
        session.add(AgentConversationParticipantRow(thread_id="t-added", user_id="ann", added_by="ben"))
        session.add(AgentConversationParticipantRow(thread_id="t-no-more", user_id="ann", added_by="ben", left_at=THEN))
    _, to_ask = await choices.chats_of("ann", ["never\x00", "\ud800"])
    assert to_ask == {"t-synth", "t-synth-left", "t-added"}


@pytest.mark.anyio
async def test_a_second_browser_with_other_settings_fills_only_what_is_open(sessions, choices, several):
    await choices.hand_over("ann", CHATS, own={"t-ann": "own"}, general=NOTHING, new_chats=NOTHING)
    await choices.settle("t-ann-2", "ann", NOTHING)
    await choices.hand_over("ann", CHATS, own={"t-ann": "other", "t-ann-2": "other"}, general=LARGE, new_chats=LARGE)
    found = await rows(sessions)
    # Where the first one's word is kept or a message has gone without a choice since, nothing changes.
    assert (found["t-ann", "ann"], found["t-ann-2", "ann"], found["t-synth", "ann"]) == (Choice("own", None), NOTHING, LARGE)


@pytest.mark.anyio
async def test_a_handover_is_all_or_nothing(sessions, choices, several, monkeypatch):
    async def fails(*_, **__):
        raise RuntimeError("stand-in")

    with monkeypatch.context() as patched:
        patched.setattr(choices, "_write_setting", fails)
        with pytest.raises(RuntimeError):
            await choices.hand_over("ann", CHATS, own={}, general=LARGE, new_chats=LARGE)
    assert await rows(sessions) == {}
    await choices.hand_over("ann", CHATS, own={}, general=LARGE, new_chats=LARGE)
    assert (await rows(sessions))["t-ann", "ann"] == LARGE


# ── what holds, and what a message leaves ─────────────────────────────────────


@pytest.mark.anyio
async def test_a_chat_begins_for_each_person_with_their_first_message(sessions, choices, several):
    await choices.keep_for_new_chats("ann", LARGE)
    # What started by itself is no message of theirs, and neither is a branch they made of it.
    await add(
        sessions,
        RunRow(run_id="r-4", thread_id="t-ann", user_id="ann", status="success", origin_kind="schedule"),
        RunRow(run_id="r-5", thread_id="t-ben", user_id="ann", status="success", operation_kind="branch"),
    )
    # Not there yet, or theirs without a message, or somebody else's that they were added to.
    for thread in ("t-gone", "t-ann", "t-ben"):
        assert await choices.holding(thread, "ann") == Holding(LARGE, True)
    # Past the first message: initial values no longer apply.
    assert await choices.holding("t-synth", "ann") == Holding(None, False)
    assert await choices.holding("t-synth", "ben") == Holding(None, True)
    # Their branch has a history, which no run wrote; for others it is still new.
    await add(sessions, ThreadMetaRow(thread_id="t-branch", user_id="ann", metadata_json={"deerflow_branch": True}))
    assert await choices.holding("t-branch", "ann") == Holding(None, False)
    assert await choices.holding("t-branch", "ben") == Holding(None, True)
    assert await choices.holding("t-app", "ann") == Holding(None, False)
    assert await choices.holding("t-app-chosen", "ann") == Holding(Choice("app", None), False)
    await choices.keep("t-ann", "ann", NOTHING)
    assert await choices.holding("t-ann", "ann") == Holding(NOTHING, False)


@pytest.mark.anyio
async def test_a_message_never_overwrites_a_record(sessions, choices, several):
    await choices.keep("t-ann", "ann", LARGE)
    for thread in ("t-ann", "t-ann-2", "t-app", "t-app-chosen", "t-gone"):
        await choices.settle(thread, "ann", Choice("small", None))
    assert await rows(sessions) == {("t-ann", "ann"): LARGE, ("t-ann-2", "ann"): Choice("small", None)}


@pytest.mark.anyio
async def test_a_thousand_chats_are_handed_over_at_once(sessions, choices):
    names = {f"many-{number}" for number in range(1200)}
    await add(sessions, *(ThreadMetaRow(thread_id=name, user_id="ann", metadata_json={}) for name in names))
    theirs, _ = await choices.chats_of("ann", sorted(names))
    await choices.hand_over("ann", theirs, own={}, general=LARGE, new_chats=LARGE)
    assert {thread for thread, _ in await rows(sessions)} == names | {"t-ann", "t-ann-2"}


@pytest.mark.anyio
async def test_somebody_without_an_account_row_can_hand_over_their_chats(sessions, choices):
    """Without sign-in there is a person but no account, and so no settings."""
    await add(sessions, ThreadMetaRow(thread_id="t-default", user_id="default", metadata_json={}))
    await choices.hand_over("default", {"t-default"}, own={}, general=LARGE, new_chats=LARGE)
    assert await rows(sessions) == {("t-default", "default"): LARGE}


@pytest.mark.anyio
async def test_the_list_for_the_download(sessions, choices):
    await choices.keep("t-ann", "ann", LARGE)
    await choices.keep("t-ann", "ben", LARGE)
    (found,) = await choices.of("ann")
    assert (found["thread_id"], found["model_name"], found["mode"]) == ("t-ann", "large", "ultra")
    assert found["changed_at"].tzinfo is not None
