"""The audience of a file depends on how the reader reached it."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_agent_conversations import conversations as setup_threads
from test_agent_instances import instances as instances

from deerflow.access import conversations, files
from deerflow.persistence.base import Base
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_shares.model import ShareArtifactRow, ThreadShareRow
from deerflow.persistence.thread_shares.sql import ThreadShareRepository
from deerflow.spaces.contract import HostActor, Permission, PrincipalRef


def test_owner_filters_preserve_missing_fields_and_required_fields():
    assert conversations.record_of({}, None)
    assert not conversations.record_of({}, "reader")
    assert conversations.stamped_for({"user_id": "reader"}, "reader")
    assert not conversations.stamped_for({"user_id": "other"}, "reader")
    with pytest.raises(KeyError):
        conversations.stamped_for({}, "reader")
    assert conversations.started_with({"id": "one", "requester_id": "reader"}, "reader", "one")
    assert not conversations.started_with({"id": "one", "requester_id": "reader"}, "reader", "two")
    assert not conversations.started_with({"id": "one", "requester_id": "other"}, "reader", "one")


def test_admitted_event_may_omit_the_owner_but_must_match_when_present():
    event = {"thread_id": "chat", "run_id": "run"}
    assert conversations.event_for(event, "chat", "run", "me")
    assert not conversations.event_for(event, "other", "run", "me")
    assert not conversations.event_for(event, "chat", "other", "me")
    for owner in ("me", None, "other"):
        assert conversations.event_for(dict(event, user_id=owner), "chat", "run", "me") == (owner == "me")


def test_artifact_delivery_accepts_only_the_current_or_trusted_owner():
    def trusted(request):
        return "channel"

    request = SimpleNamespace(state=SimpleNamespace(auth=SimpleNamespace(user=SimpleNamespace(id=3))))
    assert conversations.artifact_owner(request, None, lambda _: pytest.fail("unowned"))
    assert conversations.artifact_owner(request, "3", trusted)
    assert conversations.artifact_owner(request, "channel", trusted)
    assert not conversations.artifact_owner(request, "other", trusted)


def test_queued_upload_must_match_the_requester_and_live_target():
    access = SimpleNamespace(prepared=SimpleNamespace(mounts=SimpleNamespace(user_id="me")))
    assert files.chat_target("me", None, "me")
    assert files.chat_target("me", access, "me")
    assert not files.chat_target("other", access, "me")
    assert not files.chat_target("me", access, "other")
    access.prepared.mounts.user_id = "other"
    assert not files.chat_target("me", access, "me")
    execution = SimpleNamespace(requester=SimpleNamespace(subject_id="me"), thread_incarnation="chat", instance=SimpleNamespace(home_id="home", generation=1), home_generation=2)
    assert files.home_target(execution, ("chat", "home", 1, 2), "me")
    assert not files.home_target(execution, ("chat", "home", 1, 2), "other")
    assert not files.home_target(execution, ("chat", "home", 1, 3), "me")


def test_library_saver_and_company_publisher_are_separate():
    row = SimpleNamespace(saved_by="saver", published_by="publisher")
    assert files.saved_by(row, "saver")
    assert not files.saved_by(row, "publisher")
    assert not files.saved_by(None, "saver")
    assert files.published_by(row, "publisher")
    assert not files.published_by(row, "saver")
    assert files.same_publisher({"published_by": "one"}, {"published_by": "one"})
    assert not files.same_publisher({"published_by": "two"}, {"published_by": "one"})


def test_copying_to_more_people_requires_both_authority_and_confirmation():
    request = {"acknowledge_disclosure": False}
    assert files.may_copy({"a", "b"}, {"b"}, Permission.READ, request)
    assert not files.may_copy({"a"}, {"a", "b"}, Permission.ADMIN, request)
    request["acknowledge_disclosure"] = True
    assert not files.may_copy({"a"}, {"a", "b"}, Permission.READ | Permission.EXPORT, request)
    assert files.may_copy({"a"}, {"a", "b"}, Permission.ADMIN, request)
    assert not files.may_extend(Permission.READ, Permission.READ | Permission.EXPORT, False)
    assert files.may_extend(Permission.READ, Permission.READ | Permission.WRITE, False)
    assert files.may_extend(Permission.READ, Permission.READ | Permission.EXPORT, True)


def test_regular_import_rechecks_the_original_owner_and_incarnation():
    row = SimpleNamespace(user_id="owner", incarnation="current")
    assert conversations.same_source(row, ("owner", "current"))
    assert not conversations.same_source(row, ("other", "current"))
    assert not conversations.same_source(row, ("owner", "older"))
    assert not conversations.same_source(None, ("owner", "current"))
    assert conversations.has_others(["owner", "guest"], "owner")
    assert not conversations.has_others(["owner"], "owner")


@pytest.mark.asyncio
async def test_a_home_is_closed_to_a_person_and_a_host_grant_only_reaches_its_space():
    lookup = AsyncMock(return_value={"home"})
    actor = PrincipalRef("human", "reader")
    host = HostActor(actor.kind, actor.subject_id, "home", AsyncMock(return_value=Permission.READ))
    assert await files.closed_homes(None, ["home"], actor, lookup) == {"home"}
    assert not await files.closed_homes(None, ["home"], host, lookup)
    lookup.assert_awaited_once_with(None, ["home"])
    assert not await files.host_permissions(None, "elsewhere", host)
    assert await files.host_permissions(None, "home", host) == Permission.READ
    host.rights.assert_awaited_once_with(None)


@pytest.mark.asyncio
async def test_shared_text_and_artifact_recheck_the_same_token_and_source(instances):
    _, _, threads, sf = await setup_threads(instances)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[ThreadShareRow.__table__, ShareArtifactRow.__table__])
    shares = ThreadShareRepository(sf)
    original = await threads.create("source", user_id="publisher")
    copy = await shares.create(
        thread_id="source",
        owner_id="publisher",
        incarnation=original["incarnation"],
        checkpoint_id="checkpoint",
        seq=1,
        snapshot={"title": "Forecast"},
        artifacts=[{"path": "report", "mime_type": "text/plain", "content": b"frozen"}],
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )

    async def visible(expected, token=copy["token"]):
        text = await shares.get_public(token)
        file = await shares.get_artifact(token, "report")
        if expected:
            assert text["snapshot"] == {"title": "Forecast"} and file["content"] == b"frozen"
        else:
            assert text is None and file is None

    await visible(False, "unknown")
    assert not await shares.revoke("source", copy["share_id"], "reader")
    await visible(True)
    for owner, generation, allowed in [("other", original["incarnation"], False), ("publisher", "replacement", False), ("publisher", None, False), ("publisher", original["incarnation"], True)]:
        async with sf() as session, session.begin():
            row = await session.get(ThreadMetaRow, "source")
            row.user_id, row.incarnation = owner, generation
        await visible(allowed)
    async with sf() as session, session.begin():
        (await session.get(ThreadShareRow, copy["share_id"])).expires_at = datetime.now(UTC) - timedelta(days=1)
    await visible(False)
    async with sf() as session, session.begin():
        (await session.get(ThreadShareRow, copy["share_id"])).expires_at = datetime.now(UTC) + timedelta(days=1)
    await visible(True)
    assert await shares.revoke("source", copy["share_id"], "publisher")
    await visible(False)
