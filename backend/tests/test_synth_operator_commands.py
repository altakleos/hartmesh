"""The provider's last-resort commands on synths: an owner for one without, deletion, counts and lines."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from test_agent_operator_commands import create
from test_agent_operator_commands import operator as operator

from app.gateway import agent_instances as cli
from app.gateway import storage_spaces as ss
from app.gateway.agent_operator_contract import CommandRefused
from app.gateway.synth_owner_lines import log_owner_lines
from deerflow.config.agents_api_config import AgentsApiConfig
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.provision import KINDS

UNKNOWN = "f" * 32


def ids(operator):
    return str(operator.fixture.owner.id), str(operator.fixture.other.id)


async def turn_off(operator, user_id):
    async with operator.fixture.sf() as session, session.begin():
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=user_id, disabled_at=datetime.now(UTC)))


async def ownerless(operator, *, reason="account-off"):
    """A shared synth whose owner's account was turned off, or whose seat was released."""
    owner, _other = ids(operator)
    agent = await create(operator, sharing="shared")
    if reason == "account-off":
        await turn_off(operator, owner)
    async with operator.fixture.sf() as session, session.begin():
        if reason == "seat-released":
            (await session.get(UserRow, owner)).released_at = datetime.now(UTC)
        row = await session.get(AgentInstanceRow, agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, owner, reason, datetime.now(UTC)
    return agent


async def stored(operator, instance_id):
    async with operator.fixture.sf() as session:
        row = await session.get(AgentInstanceRow, instance_id)
        grants = {grant.user_id: grant for grant in (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == instance_id))).all()}
        history = list((await session.scalars(select(AgentLifecycleRow).where(AgentLifecycleRow.instance_id == instance_id))).all())
    return row, grants, history


# ``ai assign-owner``


@pytest.mark.asyncio
async def test_assign_owner_gives_an_ownerless_synth_an_owner_by_the_hosts_authority_and_a_repeat_is_unchanged(operator):
    """The person named owns it at once, set by nobody and not yet seen; the previous owner keeps a seen row shared by nobody."""
    owner, other = ids(operator)
    agent = await ownerless(operator)
    document = await operator.run("assign-owner", instance_id=agent.id, email="OTHER@example.com", issuer=None, subject=None)
    assert document["returncode"] == 0 and document["verdict"] == "assigned"
    assert document["owner"] == {"id": other, "email": "other@example.com", "issuer": None, "subject": None}
    assert document["previous_owner"] == {"id": owner, "email": "owner@example.com", "reason": "account-off", "kept_access": True}
    assert (document["owned"], document["per_user"]) == (1, 3)
    assert document["note"] == f"other@example.com owns synth {agent.id} now; the previous owner keeps access"
    row, grants, history = await stored(operator, agent.id)
    assert (row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since) == (other, None, None, None)
    assert (row.owner_set_how, row.owner_set_by, row.owner_seen_at, row.sharing) == ("assigned", None, None, "shared")
    assert set(grants) == {owner} and grants[owner].shared_by is None and grants[owner].seen_at is not None
    [record] = history
    assert (record.operation_id, record.actor_id, record.phase) == (document["lifecycle_operation_id"], "host:operator", "complete")
    assert record.request == {"action": "assign-owner", "owner_id": other, "previous_owner_id": None, "operator_host_id": "current-daemon"}

    again = await operator.run("assign-owner", instance_id=agent.id, email="other@example.com", issuer=None, subject=None)
    assert (again["verdict"], again["previous_owner"], again["lifecycle_operation_id"], again["owned"]) == ("unchanged", None, None, 1)
    assert len((await stored(operator, agent.id))[2]) == 1


@pytest.mark.asyncio
async def test_assign_owner_answers_unchanged_for_the_current_owner_before_asking_whether_the_synth_has_none(operator):
    """Naming the owner changes nothing; naming anybody else for a synth with an owner is refused as not ownerless."""
    owner, _other = ids(operator)
    agent = await create(operator, sharing="shared")
    same = await operator.run("assign-owner", instance_id=agent.id, email="owner@example.com", issuer=None, subject=None)
    assert (same["verdict"], same["lifecycle_operation_id"]) == ("unchanged", None)
    with pytest.raises(CommandRefused) as refused:
        await operator.run("assign-owner", instance_id=agent.id, email="other@example.com", issuer=None, subject=None)
    assert refused.value.fields == {"reason": "not-ownerless"}
    assert str(refused.value) == f"{agent.id} has an owner: its owner hands it to another person in the product, or an administrator changes its owner there"
    row, grants, history = await stored(operator, agent.id)
    assert (row.owner_id, grants, history) == (owner, {}, [])


@pytest.mark.asyncio
async def test_assign_owner_is_not_bound_by_the_per_person_key_and_says_the_person_is_above_it(operator):
    """The person keeps every synth and the note says what they cannot do until below the key."""
    _owner, other = ids(operator)
    operator.config.agents_api = AgentsApiConfig(enabled=True, synths=2, synths_per_user=1)
    theirs = await create(operator, name="Theirs", sharing="private")
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, theirs.id)).owner_id = other
    agent = await ownerless(operator)
    document = await operator.run("assign-owner", instance_id=agent.id, email="other@example.com", issuer=None, subject=None)
    assert (document["verdict"], document["owned"], document["per_user"]) == ("assigned", 2, 1)
    assert document["note"].endswith("; other@example.com now owns 2 synths, above HARTMESH_SYNTHS_PER_USER=1; they keep them all and can create one or receive one by hand-over only once they own fewer than 1")
    assert (await stored(operator, agent.id))[0].owner_id == other


@pytest.mark.asyncio
async def test_assign_owner_gives_no_access_to_a_previous_owner_whose_seat_is_released(operator):
    owner, other = ids(operator)
    agent = await ownerless(operator, reason="seat-released")
    document = await operator.run("assign-owner", instance_id=agent.id, email="other@example.com", issuer=None, subject=None)
    assert document["previous_owner"] == {"id": owner, "email": "owner@example.com", "reason": "seat-released", "kept_access": False}
    row, grants, _history = await stored(operator, agent.id)
    assert (row.owner_id, grants) == (other, {})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, message, reason",
    [
        ("unknown", f"no synth has id {UNKNOWN}", None),
        ("deleted", "{id} is deleted", None),
        ("provisioning", "{id} is not set up yet (status provisioning)", None),
        ("person-off", "the account of subject 'other@example.com' is turned off; an owner must be able to sign in", "person-unavailable"),
        ("no-person", "no account, or more than one, holds the address 'nobody@example.com'", None),
    ],
)
async def test_assign_owner_refuses_with_its_sentences_and_changes_nothing(operator, case, message, reason):
    _owner, other = ids(operator)
    agent = await ownerless(operator)
    if case in ("deleted", "provisioning"):
        async with operator.fixture.sf() as session, session.begin():
            (await session.get(AgentInstanceRow, agent.id)).status = case
    if case == "person-off":
        await turn_off(operator, other)
    target = UNKNOWN if case == "unknown" else agent.id
    with pytest.raises(CommandRefused) as refused:
        await operator.run("assign-owner", instance_id=target, email="nobody@example.com" if case == "no-person" else "other@example.com", issuer=None, subject=None)
    assert str(refused.value) == message.format(id=agent.id)
    assert refused.value.fields == ({"reason": reason} if reason else {})
    row, grants, history = await stored(operator, agent.id)
    assert (row.owner_id, grants, history) == (None, {}, [])


def _printed(capsys, argv, monkeypatch, answer=None):
    async def run(command, **options):
        if isinstance(answer, Exception):
            raise answer
        return {"command": command, "returncode": 0, "note": "done", "options": options}

    monkeypatch.setattr(cli, "_run", run)
    code = cli.main(argv)
    return code, json.loads(capsys.readouterr().out)


def test_the_cli_names_the_person_for_assign_owner_and_refuses_supervise_with_its_sentence(capsys, monkeypatch):
    synth = "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f"
    code, document = _printed(capsys, ["supervise", synth, "--email", "lee@example.com"], monkeypatch)
    assert (code, document["error"]) == (1, "supervise is no longer a command; a synth with no owner gets one with assign-owner")
    code, document = _printed(capsys, ["assign-owner", synth], monkeypatch)
    assert (code, document["error"]) == (1, "give --issuer and --subject, or --email")
    code, document = _printed(capsys, ["assign-owner", synth, "--email", "lee@example.com", "--subject", "sub-lee"], monkeypatch)
    assert (code, document["error"]) == (1, "--email cannot be combined with --issuer or --subject")
    code, document = _printed(capsys, ["assign-owner", synth, "--wait-seconds", "5", "--email", "lee@example.com"], monkeypatch)
    assert code == 1 and "--wait-seconds" in document["error"]
    code, document = _printed(capsys, ["assign-owner", synth, "--issuer", "https://login.example.com", "--subject", "sub-lee"], monkeypatch)
    assert code == 0 and document["options"] == {"instance_id": synth, "email": None, "issuer": "https://login.example.com", "subject": "sub-lee"}


@pytest.mark.parametrize("answer", [None, CommandRefused("2 runs still have an unfinished admission")])
def test_every_check_rollback_document_ends_with_the_snapshot_sentence(capsys, monkeypatch, answer):
    _code, document = _printed(capsys, ["check-rollback"], monkeypatch, answer)
    assert document["note"].endswith("; the data carries revision 0059_synths: a bundle without it cannot start on this data; restore the data-disk snapshot taken before the upgrade to synths instead")


# ``ai delete``


@pytest.mark.asyncio
async def test_delete_removes_an_ownerless_synth_and_names_its_previous_owner(operator):
    owner, _other = ids(operator)
    agent = await ownerless(operator)
    document = await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert document["verdict"] == "deleted" and "kind" not in document
    assert (document["owner"], document["previous_owner"]) == (None, {"id": owner, "email": "owner@example.com", "reason": "account-off"})
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == (await session.get(SpaceRow, agent.home_id)).status == "deleted"


@pytest.mark.asyncio
async def test_delete_removes_a_private_synth_whose_owner_is_off_without_releasing_the_seat(operator):
    owner, _other = ids(operator)
    agent = await create(operator, sharing="private")
    await turn_off(operator, owner)
    document = await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert document["verdict"] == "deleted" and "kind" not in document
    assert (document["owner"], document["previous_owner"]) == ({"id": owner, "email": "owner@example.com"}, None)
    async with operator.fixture.sf() as session:
        row = await session.get(AgentInstanceRow, agent.id)
        assert (row.status, row.owner_id, row.sharing) == ("deleted", owner, "private")
        assert (await session.get(UserRow, owner)).released_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_delete_refuses_a_synth_whose_owner_can_sign_in(operator, sharing):
    agent = await create(operator, sharing=sharing)
    with pytest.raises(CommandRefused) as refused:
        await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert refused.value.fields == {"reason": "owner-active"}
    assert str(refused.value) == f"{agent.id} has an owner who can sign in: its owner deletes it in the product"
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"


@pytest.mark.asyncio
async def test_delete_waits_for_the_owners_account_being_turned_on_and_then_refuses(operator):
    """Turning the owner on holds their key: the deletion waits for it, reads the account on, and deletes nothing."""
    if operator.fixture.sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("advisory keys are PostgreSQL's; SQLite has one writer")
    owner, _other = ids(operator)
    agent = await create(operator, sharing="private")
    await turn_off(operator, owner)
    async with operator.fixture.sf() as session:
        await session.begin()
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "agent-personal:" + owner})
        await session.delete(await session.get(DisabledIdentityRow, (LOCAL_ACCOUNT_ISSUER, owner)))
        await session.flush()
        deletion = asyncio.create_task(operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0))
        # The deletion is seen waiting for the owner's key, never finished before it.
        waiting = False
        for _ in range(300):
            assert not deletion.done(), "the deletion did not wait for the owner's key"
            async with operator.fixture.sf() as watcher:
                waiting = bool(await watcher.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted AND pid IN (SELECT pid FROM pg_stat_activity WHERE datname = current_database())")))
            if waiting:
                break
            await asyncio.sleep(0.1)
        assert waiting and not deletion.done()
        await session.commit()
    with pytest.raises(CommandRefused) as refused:
        await asyncio.wait_for(deletion, 30)
    assert refused.value.fields == {"reason": "owner-active"}
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"


# ``ai status`` and ``ai list``


@pytest.mark.asyncio
async def test_status_counts_private_and_shared_synths_and_the_people_over_the_per_person_key(operator):
    from app.gateway.gateway_observation import publish

    operator.config.agents_api = AgentsApiConfig(enabled=True, synths=2, synths_per_user=1)
    await create(operator, name="Mine", sharing="private")
    await create(operator, name="Ours", sharing="shared")
    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC) - timedelta(seconds=10))
    try:
        document = await operator.run("status")
        assert (document["instances"]["private"], document["instances"]["shared"], document["owners_over_limit"]) == (1, 1, 1)
        assert document["note"].startswith("storage ") and "; synths ready;" in document["note"]
        operator.config.agents_api = AgentsApiConfig(enabled=True, synths=2, synths_per_user=2)
        assert (await operator.run("status"))["owners_over_limit"] == 0
    finally:
        lifetime.close()


@pytest.mark.asyncio
async def test_list_shows_each_synths_sharing_in_the_synths_words(operator):
    await create(operator, name="Mine", sharing="private")
    await create(operator, name="Ours", sharing="shared")
    document = await operator.run("list", all=False)
    assert sorted(row["sharing"] for row in document["instances"]) == ["private", "shared"]
    assert document["note"] == "2 synths listed; 0 deleted and released"


@pytest.mark.asyncio
async def test_list_and_status_say_which_synths_have_their_earlier_files_moved(operator):
    """A synth created now is moved at once; one whose record is missing or unfinished is pending, and a deleted one is not counted."""
    import os

    from app.gateway.agent_operator_services import inspect_operator_volume
    from app.gateway.gateway_observation import publish
    from deerflow.persistence.spaces.files import SpaceBackingRow
    from deerflow.spaces import upgrade_record

    first = await create(operator, name="Older", sharing="shared")
    second = await create(operator, name="Newer", sharing="private")

    async def binding_of(agent):
        async with operator.fixture.sf() as session:
            return await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == agent.home_id))

    async def moved_and_pending():
        listed = {row["id"]: row["upgrade_moved"] for row in (await operator.run("list", all=True))["instances"]}
        return listed, (await operator.run("status"))["upgrade_moves_pending"]

    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC) - timedelta(seconds=10))
    try:
        assert await moved_and_pending() == ({first.id: True, second.id: True}, 0)
        volume, _used, _empty = inspect_operator_volume(operator.files, await binding_of(first), managed_home=True)
        with volume.filesystem() as filesystem:
            os.unlink(upgrade_record.NAME, dir_fd=filesystem._control_fd)
        assert await moved_and_pending() == ({first.id: False, second.id: True}, 1)
        with volume.filesystem() as filesystem:
            upgrade_record.write(filesystem, upgrade_record.new(["outputs"]), first=True)
        assert await moved_and_pending() == ({first.id: False, second.id: True}, 1)
        async with operator.fixture.sf() as session, session.begin():
            (await session.get(AgentInstanceRow, first.id)).status = "deleted"
            (await session.get(SpaceRow, first.home_id)).status = "deleted"
        assert (await moved_and_pending())[1] == 0
    finally:
        lifetime.close()


# The start-up lines


@pytest.mark.asyncio
async def test_the_gateway_names_the_synths_without_an_owner_at_every_start_and_is_silent_without_them(operator, caplog):
    caplog.set_level(logging.INFO, logger="app.gateway.storage_spaces")
    config = SimpleNamespace(synths=2, synths_per_user=3)
    await create(operator, sharing="shared")
    await log_owner_lines(operator.fixture.sf, config)
    assert "no owner" not in caplog.text
    await ownerless(operator)
    for _start in range(2):
        caplog.clear()
        await log_owner_lines(operator.fixture.sf, config)
        assert caplog.messages == ["agents: 1 synth has no owner; an administrator assigns its owner in the product, or the provider runs ai assign-owner when no administrator can sign in"]


@pytest.mark.asyncio
async def test_the_gateway_writes_one_line_for_each_person_over_the_per_person_key_and_none_at_it(operator, caplog):
    owner, other = ids(operator)
    caplog.set_level(logging.INFO, logger="app.gateway.storage_spaces")
    await create(operator, name="One", sharing="private")
    theirs = await create(operator, name="Two", sharing="private")
    await log_owner_lines(operator.fixture.sf, SimpleNamespace(synths=2, synths_per_user=1))
    assert caplog.messages == [f"agents: account {owner} owns 2 synths, above HARTMESH_SYNTHS_PER_USER=1; they keep them all and can create one or receive one by hand-over only once they own fewer than 1"]
    caplog.clear()
    await log_owner_lines(operator.fixture.sf, SimpleNamespace(synths=2, synths_per_user=2))
    assert caplog.messages == []
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, theirs.id)).owner_id = other
    await log_owner_lines(operator.fixture.sf, SimpleNamespace(synths=2, synths_per_user=0))
    assert caplog.messages == [f"agents: account {person} owns 1 synth, above HARTMESH_SYNTHS_PER_USER=0; they keep them all and can create none or receive none by hand-over while the key is 0" for person in sorted((owner, other))]


@pytest.mark.asyncio
async def test_the_start_up_lines_include_the_owner_lines(monkeypatch):
    status = ss.ExecutionStatus()
    agents = SimpleNamespace(_sf=object())
    app = SimpleNamespace(state=SimpleNamespace(agent_execution=status, agent_instances=agents, storage_spaces=SimpleNamespace(catalog=SimpleNamespace(volumes={}), assignable_slots=lambda kind, *, unverified=(): set())))
    config = SimpleNamespace(synths=2, synths_per_user=1)
    monkeypatch.setattr(ss, "storage_state", AsyncMock(return_value=SimpleNamespace(state="ready")))
    monkeypatch.setattr(ss, "get_agents_api_config", lambda: config)
    monkeypatch.setattr(ss, "execution_state", AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None)))
    lines = AsyncMock()
    monkeypatch.setattr("app.gateway.synth_owner_lines.log_owner_lines", lines)
    await ss._startup_lines(app, counts={kind: SimpleNamespace(in_use=0, allowed=1, allowed_key=1, prepared=1) for kind in KINDS})
    lines.assert_awaited_once_with(agents._sf, config)
