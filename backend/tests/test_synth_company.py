"""What an administrator sees of the company's synths, and the owners he gives them."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from sqlalchemy import select
from test_agent_conversation_http import app_for
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from app.gateway.refusals import refusal_handler
from deerflow.agent_instances.contract import AgentDenied, Refusal
from deerflow.agent_instances.human_input import HumanInput
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
PREFIX = "/api/agent-instances"
UNAVAILABLE = {"detail": "This synth is not available.", "reason": "unavailable"}


class Browser:
    """The routes as one person's browser reaches them; ``world.person`` is an administrator."""

    def __init__(self, world, monkeypatch, person):  # noqa: F811 (shared fixture)
        self.app = app_for(world.service, world.authority, None, monkeypatch, actor=PrincipalRef("human", person))
        self.app.add_exception_handler(Refusal, refusal_handler)

    async def call(self, method, path, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test", cookies={"access_token": "fixture", "csrf_token": "fixture"}) as client:
            return await client.request(method, PREFIX + path, headers={"X-CSRF-Token": "fixture"}, **kwargs)

    async def company(self, **params):
        response = await self.call("GET", "/company", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def give(self, owner_id, *instance_ids, operation_id=None):
        response = await self.call("POST", "/company/owner", json={"operation_id": operation_id or operation(), "instance_ids": list(instance_ids), "owner_id": owner_id})
        assert response.status_code == 200, response.text
        return response.json()["results"]


@pytest_asyncio.fixture
async def admin(world, monkeypatch):  # noqa: F811 (shared fixture)
    """An administrator who owns nothing and is shared nothing."""
    account = await world.repo.create_user(User(email="admin@example.com", password_hash="fixture", system_role="admin"))
    browser = Browser(world, monkeypatch, str(account.id))
    browser.id = str(account.id)
    return browser


def refused(agent, reason):
    return {"instance_id": agent.id, "outcome": "refused", "reason": reason}


def done(agent):
    return {"instance_id": agent.id, "outcome": "done"}


async def test_the_company_answer_lists_shared_synths_and_never_a_private_one(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    """Of a private synth only its owner's count says anything, also while its owner is off and when the administrator owns it."""
    from deerflow.config import agents_api_config
    from deerflow.config.agents_api_config import AgentsApiConfig

    monkeypatch.setattr(agents_api_config, "_agents_api_config", AgentsApiConfig(enabled=True, synths=10, synths_per_user=5))
    used, unused, private = await world.synth("shared", world.peer), await world.synth("shared", owner=world.peer), await world.synth("private")
    own = await world.bare("private", owner=admin.id)
    unfinished = await world.bare("shared", owner=world.peer)
    answer = await admin.company()
    assert answer["ownerless"] == []
    assert answer["shared"] == sorted([{"id": used.id, "name": used.name, "owner_id": world.owner}, {"id": unused.id, "name": unused.name, "owner_id": world.peer}], key=lambda item: (item["name"], item["id"]))
    assert answer["counts"]["people"] == sorted(
        [{"user_id": admin.id, "owned": 1, "account_off": False}, {"user_id": world.owner, "owned": 2, "account_off": False}, {"user_id": world.peer, "owned": 2, "account_off": False}], key=lambda item: item["user_id"]
    )
    assert (answer["counts"]["in_use"], answer["counts"]["ownerless"], answer["counts"]["allowed"], answer["counts"]["per_user"]) == (5, 0, 10, 5)

    await world.disable()
    answer = await admin.company()
    row = await world.row(used)
    [found] = answer["ownerless"]
    since = datetime.fromisoformat(found.pop("ownerless_since"))
    assert since.utcoffset() == timedelta(0) and since == (row.ownerless_since if row.ownerless_since.tzinfo else row.ownerless_since.replace(tzinfo=UTC))
    assert found == {"id": used.id, "name": used.name, "status": "active", "shared_count": 1, "previous_owner_id": world.owner, "ownerless_reason": "account-off"}
    assert answer["shared"] == [{"id": unused.id, "name": unused.name, "owner_id": world.peer}]
    # The private synth still counts toward the company and toward its owner, who is marked as off.
    assert answer["counts"]["in_use"] == 5 and answer["counts"]["ownerless"] == 1
    assert {"user_id": world.owner, "owned": 1, "account_off": True} in answer["counts"]["people"]
    for hidden in (private, own, unfinished):
        assert hidden.id not in json.dumps(answer)


async def test_an_ownerless_synth_shared_with_nobody_is_listed_and_so_is_a_shared_one_everybody_was_removed_from(world, admin):  # noqa: F811 (shared fixture)
    waiting, emptied = await world.synth(), await world.synth("shared", world.peer, owner=admin.id)
    first = (await admin.company())["shared"]
    async with world.sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (emptied.id, world.peer)))
    assert (await admin.company())["shared"] == first
    async with world.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, emptied.id)).status = "suspended"
    assert (await admin.company())["shared"] == first
    await world.disable()
    answer = await admin.company()
    assert [(item["id"], item["shared_count"]) for item in answer["ownerless"]] == [(waiting.id, 0)]
    assert answer["shared"] == [{"id": emptied.id, "name": emptied.name, "owner_id": admin.id}]
    # One deleted or never finished is on neither list.
    async with world.sf() as session, session.begin():
        for agent in (waiting, emptied):
            (await session.get(AgentInstanceRow, agent.id)).status = "deleted"
    answer = await admin.company()
    assert (answer["ownerless"], answer["shared"], answer["counts"]["in_use"], answer["counts"]["ownerless"], answer["counts"]["people"]) == ([], [], 0, 0, [])


async def test_only_the_list_of_ownerless_synths_is_paged(world, admin):  # noqa: F811 (shared fixture)
    first, second, kept = await world.synth(), await world.synth(), await world.synth("shared", owner=world.peer)
    await world.disable()
    async with world.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, first.id)).ownerless_since = datetime.now(UTC) - timedelta(days=1)
    pages = [await admin.company(limit=1, offset=offset) for offset in (0, 1, 2)]
    assert [[item["id"] for item in page["ownerless"]] for page in pages] == [[first.id], [second.id], []]
    assert all(page["counts"]["ownerless"] == 2 and [item["id"] for item in page["shared"]] == [kept.id] for page in pages)
    for bad in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
        assert (await admin.call("GET", "/company", params=bad)).status_code == 422


async def test_a_person_who_is_no_administrator_is_refused_whatever_they_name(world, monkeypatch):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", world.peer)
    browser = Browser(world, monkeypatch, world.peer)
    expected = {"detail": "Only an administrator can do this.", "reason": "not-administrator"}
    for response in (
        await browser.call("GET", "/company"),
        await browser.call("POST", "/company/owner", json={"operation_id": operation(), "instance_ids": [shared.id], "owner_id": world.peer}),
        await browser.call("POST", "/company/owner", json={"operation_id": operation(), "instance_ids": [operation()], "owner_id": world.peer}),
    ):
        assert response.status_code == 403 and response.json() == expected
    assert await world.owners(shared) == (world.owner, None, None)


async def test_a_synth_the_administrator_may_not_act_on_answers_as_an_unknown_one(world, admin):  # noqa: F811 (shared fixture)
    """A private one answers the same whoever is named, its owner included, and gets no sharing row."""
    private, deleted = await world.synth("private"), await world.synth("shared", world.peer)
    unfinished, unknown = await world.bare("shared"), operation()
    async with world.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, deleted.id)).status = "deleted"
        # A pending operation is not told either.
    await world.pending(private, world.owner)
    ids = (private.id, deleted.id, unfinished.id, unknown)
    for named in (world.peer, world.owner, admin.id, "nobody"):
        results = await admin.give(named, *ids)
        assert results == [{"instance_id": item, "outcome": "refused", "reason": "unavailable"} for item in ids]
    async with world.sf() as session:
        assert not (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == private.id))).all()
        assert not (await session.scalars(select(AgentLifecycleRow).where(AgentLifecycleRow.phase == "complete"))).all()
    assert await world.owners(private) == (world.owner, None, None)


async def test_one_operation_assigns_an_ownerless_synth_and_changes_the_owner_of_a_shared_one(world, admin):  # noqa: F811 (shared fixture)
    """In request order; a refusal undoes nothing of another; no answer carries a name or says that a synth has an owner."""
    third = str((await world.repo.create_user(User(email="third@example.com", password_hash="fixture"))).id)
    ownerless, owned, private = await world.synth("shared", world.peer), await world.synth("shared", world.peer, owner=third), await world.synth("private", owner=third)
    await world.disable()
    before = datetime.now(UTC) - timedelta(seconds=1)
    results = await admin.give(world.peer, owned.id, private.id, ownerless.id)
    assert results == [done(owned), refused(private, "unavailable"), done(ownerless)]
    for agent, how, previous in ((ownerless, "assigned", world.owner), (owned, "changed", third)):
        row = await world.row(agent)
        assert (row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason) == (world.peer, None, None, None)
        assert (row.owner_set_how, row.owner_set_by, row.owner_seen_at) == (how, admin.id, None)
        assert row.owner_since.replace(tzinfo=UTC) >= before and row.generation == agent.generation and row.status == "active"
        async with world.sf() as session:
            # The person named holds no row; the owner before holds one, told by nobody because he needs no telling.
            [grant] = (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == agent.id))).all()
            assert (grant.user_id, grant.shared_by) == (previous, admin.id) and grant.seen_at == grant.shared_at
            [recorded] = (await session.scalars(select(AgentLifecycleRow).where(AgentLifecycleRow.instance_id == agent.id))).all()
            home = await session.get(SpaceRow, agent.home_id)
        assert (recorded.phase, recorded.actor_id, recorded.generation, recorded.home_id, recorded.home_generation, recorded.attachment_ids, recorded.prior_status, recorded.resolved_by) == (
            "complete",
            admin.id,
            agent.generation,
            agent.home_id,
            home.generation,
            [],
            "active",
            None,
        )
        assert recorded.request == {"action": "assign-owner", "owner_id": world.peer, "previous_owner_id": None if how == "assigned" else third}
    counts = (await admin.company())["counts"]
    assert counts["in_use"] == 3 and counts["ownerless"] == 0


async def test_naming_the_current_owner_naming_nobody_and_a_pending_operation_are_refused(world, admin):  # noqa: F811 (shared fixture)
    shared, pending = await world.synth("shared", owner=world.peer), await world.synth("shared", owner=world.peer)
    await world.pending(pending, world.peer)
    released = await world.repo.create_user(User(email="released@example.com", password_hash="fixture"))
    async with world.sf() as session, session.begin():
        (await session.get(UserRow, str(released.id))).released_at = datetime.now(UTC)
    await world.disable()
    assert await admin.give(world.peer, shared.id, pending.id) == [refused(shared, "same-owner"), refused(pending, "same-owner")]
    for named in (world.owner, str(released.id), "nobody", "default"):
        assert await admin.give(named, shared.id) == [refused(shared, "person-unavailable")]
    assert await admin.give(admin.id, pending.id, shared.id) == [refused(pending, "lifecycle-pending"), done(shared)]
    assert await world.owners(pending) == (world.peer, None, None)
    assert "not-ownerless" not in json.dumps(await admin.give(world.peer, shared.id, pending.id))


async def test_an_account_that_is_only_inert_can_be_named(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", owner=world.peer)
    sso = await world.repo.create_user(User(email="sso-admin@example.com", oauth_provider="sso", oauth_id="sso-admin", oauth_issuer="https://identity.example.com", system_role="admin"))
    monkeypatch.setattr("app.gateway.auth.mode.sign_on_only", lambda: True)
    browser = Browser(world, monkeypatch, str(sso.id))
    assert await browser.give(world.owner, shared.id) == [done(shared)]
    assert await world.owners(shared) == (world.owner, None, None)


async def test_a_retry_answers_done_and_changes_nothing(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    shared, key = await world.synth("shared", world.peer), operation()
    assert await admin.give(world.peer, shared.id, operation_id=key) == [done(shared)]
    first = await world.row(shared)
    assert await admin.give(world.peer, shared.id, operation_id=key) == [done(shared)]
    again = await world.row(shared)
    assert (again.owner_since, again.updated_at) == (first.owner_since, first.updated_at)
    # It is the caller's own retry: to another administrator the same id says nothing.
    other = Browser(world, monkeypatch, world.owner)
    assert await other.give(world.peer, shared.id, operation_id=key) == [refused(shared, "same-owner")]


async def test_the_same_operation_naming_another_person_is_another_request_and_changes_nothing(world, admin):  # noqa: F811 (shared fixture)
    third = str((await world.repo.create_user(User(email="third@example.com", password_hash="fixture"))).id)
    shared, key = await world.synth("shared", world.peer), operation()
    assert await admin.give(world.peer, shared.id, operation_id=key) == [done(shared)]
    answer = await admin.call("POST", "/company/owner", json={"operation_id": key, "instance_ids": [shared.id], "owner_id": third})
    assert answer.status_code == 409 and answer.json()["detail"] == "Operation identity belongs to another request"
    assert await world.owners(shared) == (world.peer, None, None)


async def test_the_company_answer_is_of_one_moment_while_a_synth_loses_its_owner(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    """A synth whose owner is turned off while the answer is read is on one list, and the counts agree with the lists."""
    from sqlalchemy.ext.asyncio import AsyncSession

    shared = await world.synth("shared", world.peer)
    original, waiting = AsyncSession.execute, [True]

    async def execute(self, statement, *args, **kwargs):
        result = await original(self, statement, *args, **kwargs)
        # Right after the first read of the synths, the owner's account is turned off.
        if waiting[0] and str(statement).lstrip().upper().startswith("SELECT") and "agent_instances" in str(statement):
            waiting[0] = False
            await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
        return result

    monkeypatch.setattr(AsyncSession, "execute", execute)
    answer = await admin.company()
    monkeypatch.setattr(AsyncSession, "execute", original)
    lists = [item["id"] for item in answer["ownerless"]] + [item["id"] for item in answer["shared"]]
    assert lists.count(shared.id) == 1
    assert answer["counts"]["ownerless"] == len(answer["ownerless"])
    assert (await world.owners(shared))[0] is None


async def test_a_synth_whose_last_person_is_removed_after_the_list_was_read_is_still_changed(world, admin):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", world.peer)
    assert [item["id"] for item in (await admin.company())["shared"]] == [shared.id]
    async with world.sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (shared.id, world.peer)))
    assert await admin.give(admin.id, shared.id) == [done(shared)]
    assert await world.owners(shared) == (admin.id, None, None)
    assert (await world.row(shared)).sharing == "shared"


async def test_an_administrator_who_names_himself_has_seen_it_and_one_who_owned_it_keeps_access(world, admin):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", world.peer)
    assert await admin.give(admin.id, shared.id) == [done(shared)]
    row = await world.row(shared)
    assert (row.owner_set_how, row.owner_set_by) == ("changed", admin.id) and row.owner_seen_at == row.owner_since
    assert await admin.give(world.owner, shared.id) == [done(shared)]
    async with world.sf() as session:
        grants = {row.user_id: row.shared_by for row in await session.scalars(select(AgentInstanceGrantRow))}
    assert grants == {world.peer: world.owner, admin.id: admin.id}


async def test_a_previous_owner_whose_seat_is_released_gets_no_access(world, admin):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", world.peer)
    await world.disable()
    await world.release()
    assert await admin.give(world.peer, shared.id) == [done(shared)]
    async with world.sf() as session:
        assert not (await session.scalars(select(AgentInstanceGrantRow))).all()


async def test_a_previous_owner_keeps_reading_and_a_reply_that_is_running_for_them_goes_on(world, admin):  # noqa: F811 (shared fixture)
    shared, owner = await world.synth("shared", world.peer), PrincipalRef("human", world.owner)
    chat = await world.authority.create(actor=owner, instance_id=shared.id, creation_id=operation())
    execution = await world.authority.execution(actor=owner, thread_id=chat["thread_id"])
    assert await admin.give(world.peer, shared.id) == [done(shared)]
    assert await world.authority.allowed(actor=owner, thread_id=chat["thread_id"])
    await execution.validate()


async def test_an_open_question_goes_to_the_new_owner(world, admin):  # noqa: F811 (shared fixture)
    shared = await world.synth("shared", world.peer)
    assert await admin.give(world.peer, shared.id) == [done(shared)]
    questions = HumanInput(SimpleNamespace(agents=world.service, _sf=world.sf))
    async with world.sf() as session:
        row = await session.get(AgentInstanceRow, shared.id)
        assert await questions._eligible(session, row, world.peer, owner=True)
        assert not await questions._eligible(session, row, world.owner, owner=True)


async def test_the_person_named_goes_over_the_limit_and_keeps_every_synth(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    from deerflow.config import agents_api_config
    from deerflow.config.agents_api_config import AgentsApiConfig

    monkeypatch.setattr(agents_api_config, "_agents_api_config", AgentsApiConfig(enabled=True, synths=10, synths_per_user=5))
    own = [await world.bare("private", owner=world.peer) for _ in range(5)]
    first, second, third = await world.synth(), await world.synth(), await world.synth()
    assert await admin.give(world.peer, first.id) == [done(first)]
    await world.disable()
    assert await admin.give(world.peer, second.id, third.id) == [done(second), done(third)]
    counts = (await admin.company())["counts"]
    assert {"user_id": world.peer, "owned": 8, "account_off": False} in counts["people"] and counts["in_use"] == 8 and counts["per_user"] == 5
    assert [await world.row(agent) is not None for agent in own] == [True] * 5


async def test_an_administrator_opens_changes_and_deletes_no_synth_he_has_no_access_to(world, admin):  # noqa: F811 (shared fixture)
    shared, private = await world.synth("shared", world.peer), await world.synth("private")
    for agent in (shared, private):
        for method, path, body in (
            ("GET", f"/{agent.id}", None),
            ("GET", f"/{agent.id}/definition", None),
            ("GET", f"/{agent.id}/conversations", None),
            ("PATCH", f"/{agent.id}", {"generation": agent.generation, "name": "Mine"}),
            ("POST", f"/{agent.id}/lifecycle", {"operation_id": operation(), "generation": agent.generation, "action": "delete"}),
        ):
            response = await admin.call(method, path, **({"json": body} if body else {}))
            assert (response.status_code, response.json()) == (404, UNAVAILABLE), (path, response.text)
        with pytest.raises(AgentDenied):
            await world.service.get(actor=PrincipalRef("human", admin.id), instance_id=agent.id)


@pytest.mark.parametrize(
    "change",
    [{"instance_ids": []}, {"instance_ids": ["0" * 32] * 101}, {"instance_ids": ["x"]}, {"operation_id": "x"}, {"owner_id": ""}, {"owner_id": "a\x00b"}, {"extra": 1}],
    ids=["no synth", "too many", "not an id", "not an operation", "nobody", "not a person", "unknown field"],
)
async def test_a_request_outside_its_bounds_is_refused_whole(world, admin, change):  # noqa: F811 (shared fixture)
    body = {"operation_id": operation(), "instance_ids": [operation()], "owner_id": world.peer, **change}
    assert (await admin.call("POST", "/company/owner", json=body)).status_code == 422


async def test_a_person_is_told_of_the_synths_they_have_not_seen_and_an_administrator_of_those_without_an_owner(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    """A share or an owner recorded after the list was read stays new."""
    shared, mine = await world.synth("shared", world.peer), await world.synth()
    peer = Browser(world, monkeypatch, world.peer)

    async def notices(browser):
        response = await browser.call("GET", "/notices")
        assert response.status_code == 200, response.text
        return response.json()

    assert await notices(peer) == {"new_for_me": 1, "ownerless": None}
    admin_again = Browser(world, monkeypatch, admin.id)
    assert await notices(admin_again) == {"new_for_me": 0, "ownerless": 0}
    peer = Browser(world, monkeypatch, world.peer)
    read_at = datetime.now(UTC)
    admin_again = Browser(world, monkeypatch, admin.id)
    assert await admin_again.give(world.peer, mine.id) == [done(mine)]
    peer = Browser(world, monkeypatch, world.peer)
    assert await notices(peer) == {"new_for_me": 2, "ownerless": None}
    assert (await peer.call("POST", "/notices/seen", json={"loaded_at": read_at.isoformat()})).status_code == 204
    assert await notices(peer) == {"new_for_me": 1, "ownerless": None}
    async with world.sf() as session:
        assert (await session.get(AgentInstanceGrantRow, (shared.id, world.peer))).seen_at is not None
        assert (await session.get(AgentInstanceRow, mine.id)).owner_seen_at is None
    assert (await peer.call("POST", "/notices/seen", json={"loaded_at": (datetime.now(UTC) + timedelta(hours=2)).astimezone().isoformat()})).status_code == 204
    assert await notices(peer) == {"new_for_me": 0, "ownerless": None}
    for bad in ({}, {"loaded_at": "2026-01-01T00:00:00"}, {"loaded_at": "x"}):
        assert (await peer.call("POST", "/notices/seen", json=bad)).status_code == 422
    await world.disable()
    admin_again = Browser(world, monkeypatch, admin.id)
    assert await notices(admin_again) == {"new_for_me": 0, "ownerless": 1}
    assert await world.repo.is_identity_disabled(LOCAL_ACCOUNT_ISSUER, world.owner)


async def test_the_features_answer_says_who_may_give_owners(world, admin):  # noqa: F811 (shared fixture)
    from app.gateway.routers.features import _administrator

    assert await _administrator(world.app, admin.id) is True
    for person in (world.peer, "nobody", None):
        assert await _administrator(world.app, person) is False
    await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, admin.id, actor=OPERATOR)
    assert await _administrator(world.app, admin.id) is False
