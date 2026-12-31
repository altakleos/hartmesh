"""A run into a full Home is refused when it is admitted, warm workspace or not."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import EveryHomeMoved
from test_agent_execution_runtime import execution as make_execution
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_gateway_work_admission import request_for
from test_resident_registry import registry as registry
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

import app.gateway.routers  # noqa: F401  # first, as the Gateway does: the routers import agent_conversations
from app.gateway.agent_conversations import resident_run_admission
from deerflow.agent_instances.contract import AgentDenied, ResidentFilesBusy, ResidentFilesFull, ResidentStartFailed
from deerflow.agent_instances.resident_preparation import require_free_room
from deerflow.spaces.provision import SPACE_MIN_FREE_BYTES, SPACE_MIN_FREE_INODES
from deerflow.spaces.service import SpaceOperationPending

ENOUGH = {"available_bytes": SPACE_MIN_FREE_BYTES, "available_inodes": SPACE_MIN_FREE_INODES}
BELOW = [{**ENOUGH, "available_bytes": SPACE_MIN_FREE_BYTES - 1}, {**ENOUGH, "available_inodes": SPACE_MIN_FREE_INODES - 1}]


def _reply(residents, quota):
    files = SimpleNamespace(quota=quota, moved_homes=EveryHomeMoved())
    authority = SimpleNamespace(instances=SimpleNamespace(residents=residents, files=files, execution_probe=None), admit=AsyncMock())
    return replace(make_execution(), authority=authority)


def _warm(registry):
    """A workspace that is already running, which no creation check looks at."""
    residents, _provider, records, _clock = registry()
    entered = make_execution().instance
    entry = residents.entry(entered)
    entry.attachment_id = "attached"
    residents.slots.add(entered.home_id)
    return residents, records


@pytest.mark.anyio
@pytest.mark.parametrize("quota", BELOW)
async def test_a_reply_into_a_full_home_is_refused_before_anything_is_written(registry, quota):
    residents, records = _warm(registry)
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(return_value=None))
    execution = _reply(residents, AsyncMock(return_value=quota))
    slots, reservations = set(residents.slots), dict(residents.reservations)
    with pytest.raises(ResidentFilesFull) as refused:
        async with resident_run_admission(execution, manager, idempotency_key="key", run_id="candidate"):
            pytest.fail("A refused reply must not reach its durable admission")
    assert refused.value.reason == "files-full" and refused.value.status == 409
    assert not residents.entry(execution.instance).lock.locked()
    assert residents.slots == slots and residents.reservations == reservations and not records


@pytest.mark.anyio
@pytest.mark.parametrize(
    "owner,reader,said",
    [
        ("owner", "owner", "Delete files on Analyst's Files tab, or delete a conversation only you are in."),
        ("owner", "requester", "Delete files of a conversation you are in, or a conversation only you are in, or ask owner to remove files from the library."),
        (None, "requester", "Delete files of a conversation you are in, or a conversation only you are in."),
    ],
    ids=["owner", "anyone-else", "anyone-else-without-an-owner"],
)
async def test_a_full_home_says_what_frees_room_in_its_readers_form(registry, owner, reader, said):
    """Each form names only what its reader can open or delete, and none names the earlier files."""
    residents, _records = _warm(registry)
    execution = _reply(residents, AsyncMock(return_value=BELOW[0]))
    ownerless = {} if owner else {"previous_owner_id": "owner", "ownerless_since": datetime.now(UTC), "ownerless_reason": "account-off"}
    execution = replace(execution, instance=replace(execution.instance, owner_id=owner, **ownerless), requester=replace(execution.requester, subject_id=reader))
    with pytest.raises(ResidentFilesFull) as refused:
        await require_free_room(execution.authority.instances.files, execution.instance, reader)
    assert str(refused.value) == f"Analyst's storage is full, so Analyst cannot start. {said}"
    assert refused.value.detail == str(refused.value) and refused.value.extra["owner_id"] == owner
    assert "before" not in str(refused.value).lower() and not any("upgrade" in key for key in refused.value.extra)
    if owner != reader:
        assert "Files tab" not in str(refused.value)


@pytest.mark.anyio
async def test_a_reply_is_admitted_at_both_thresholds_and_reads_as_the_agent(registry):
    residents, _records = _warm(registry)
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(return_value=None))
    quota = AsyncMock(return_value=ENOUGH)
    execution = _reply(residents, quota)
    async with resident_run_admission(execution, manager, idempotency_key="key", run_id="candidate") as record:
        assert record is None
        assert residents.entry(execution.instance).users == {"candidate"}
    assert not residents.entry(execution.instance).users
    quota.assert_awaited_once_with(actor=execution.instance.principal, space_id=execution.instance.home_id)


@pytest.mark.anyio
async def test_a_recorded_retry_keeps_its_run_whatever_room_is_left(registry):
    residents, _records = _warm(registry)
    existing = SimpleNamespace(run_id="run")
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(return_value=existing))
    quota = AsyncMock(side_effect=AssertionError("A retry is not a new run"))
    async with resident_run_admission(_reply(residents, quota), manager, idempotency_key="key", run_id="candidate") as record:
        assert record is existing


@pytest.mark.anyio
@pytest.mark.parametrize(
    "error,refusal",
    [(SpaceOperationPending("pending"), ResidentFilesBusy), (RuntimeError("unreadable"), ResidentStartFailed), (OSError("unreadable"), ResidentStartFailed), (AgentDenied("gone"), AgentDenied)],
)
async def test_a_quota_that_cannot_be_read_answers_as_the_creation_check_does(registry, error, refusal):
    residents, _records = _warm(registry)
    with pytest.raises(refusal):
        execution = _reply(residents, AsyncMock(side_effect=error))
        await require_free_room(execution.authority.instances.files, execution.instance)


@pytest.mark.asyncio
@pytest.mark.parametrize("quota", BELOW)
async def test_an_assignment_into_a_full_home_writes_no_attempt_and_takes_no_place(execution, registry, monkeypatch, quota):
    from app.gateway.work_execution import activate_work_run

    service, admitted, row, _sf = execution
    residents, _provider, _records, _clock = registry()
    service.agents.residents = residents
    monkeypatch.setattr(service.agents.files, "quota", AsyncMock(return_value=quota))
    monkeypatch.setattr("app.gateway.services.start_run", AsyncMock(side_effect=AssertionError("A refused assignment must not launch")))
    with pytest.raises(ResidentFilesFull):
        await activate_work_run(request_for(service), service, admitted, row["id"], activation(admitted, row))
    assert not residents.reservations and not residents.entry(admitted.instance).lock.locked()
    service.agents.residents = None
    current = await service.work.get(actor=admitted.requester, instance_id=admitted.instance.id, work_id=row["id"])
    assert current["attempt"] is None and current["revision"] == row["revision"]


@pytest.mark.asyncio
async def test_an_assignment_with_room_starts_and_its_exact_replay_is_not_checked_again(execution, registry, monkeypatch):
    from app.gateway.work_execution import activate_work_run
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow

    service, admitted, row, sf = execution
    residents, _provider, _records, _clock = registry()
    service.agents.residents = residents
    quota = AsyncMock(return_value=ENOUGH)
    monkeypatch.setattr(service.agents.files, "quota", quota)

    async def launch(_body, _thread, _request, **kwargs):
        return run_record(admitted, kwargs["work_attempt"], status="running")

    monkeypatch.setattr("app.gateway.services.start_run", launch)
    body = activation(admitted, row)
    first = await activate_work_run(request_for(service), service, admitted, row["id"], body)
    quota.return_value = BELOW[0]
    async with sf() as session, session.begin():
        (await session.get(AgentWorkAttemptRow, first.attempt_id)).status = "failed"
    again = await activate_work_run(request_for(service), service, admitted, row["id"], body)
    assert again.attempt_id == first.attempt_id
    quota.assert_awaited_once()


@pytest.mark.anyio
async def test_the_check_is_made_under_the_homes_admission_lock(registry):
    residents, _records = _warm(registry)
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(return_value=None))
    seen = []

    async def quota(**_kwargs):
        seen.append(residents.entry(make_execution().instance).lock.locked())
        await asyncio.sleep(0)
        return ENOUGH

    async with resident_run_admission(_reply(residents, quota), manager, idempotency_key=None, run_id="candidate"):
        pass
    assert seen == [True]


@pytest.mark.anyio
async def test_early_admission_holds_one_use_through_launch_or_releases_on_refusal(registry):
    from test_resident_registry import running

    from deerflow.agent_instances.contract import ResidentRunLimit

    residents, provider, records, _ = registry(max_runs_per_synth_sandbox=1)
    execution = _reply(residents, AsyncMock(return_value=ENOUGH))
    agent = execution.instance
    running(records, "plain", agent)
    acquire = provider.admit_external_async

    async def take(*args, **kwargs):
        assert residents.entry(agent).users == {"early"}
        with pytest.raises(ResidentRunLimit):
            residents.claim_use(agent, "plain")
        await acquire(*args, **kwargs)

    provider.admit_external_async = take
    with pytest.raises(AgentDenied):
        async with resident_run_admission(execution, residents.run_manager, idempotency_key=None, run_id="early"):
            raise AgentDenied("refused")
    assert not residents.entry(agent).users and not residents.slots
    async with resident_run_admission(execution, residents.run_manager, idempotency_key=None, run_id="early"):
        running(records, "early", agent)
    residents.claim_use(agent, "early")
    assert residents.external_slots() == 1
    with pytest.raises(ResidentRunLimit):
        residents.require_room(agent, work=True)
    await residents.run_ended(agent.id, agent.home_id, "early", None, False)
    assert not residents.slots and residents.in_flight(agent.id) == ("plain",)
