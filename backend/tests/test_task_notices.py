"""What a chat app is told of a run that worked on a synth's task: the task's rule is asked when it is queued, and again before it is sent."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from test_runtime_im_notifications import _make_run
from test_runtime_im_notifications import env as env

from app.scheduler.notification_delivery import NotificationDeliveryWorker
from deerflow.agent_instances import task_access
from deerflow.persistence.notification_deliveries.model import NotificationDeliveryRow

WORK = "a" * 32


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def told(monkeypatch):
    """Who may be told of the task now, and what was asked."""

    class Told:
        person = group = True
        asked = []

        async def __call__(self, _session, user_id, *, work_id=None, run_id=None, group=False):
            self.asked.append((user_id, work_id, run_id, group))
            return self.group if group else self.person

    rule = Told()
    rule.asked = []
    monkeypatch.setattr(task_access, "may_be_told", rule)
    return rule


async def _ends(env, **metadata):
    sessions, preferences, _deliveries, service = env
    await preferences.patch("alice", {"run_completed": True, "wecom": False, "wechat": False, "qq": True, "feishu": True})
    await service.handle_run_completion(_make_run(metadata={"notification_group_connection_id": "qq-group-conn", **metadata}))
    async with sessions() as session:
        return {row.target: row.payload_json for row in await session.scalars(select(NotificationDeliveryRow))}


@pytest.mark.anyio
async def test_nothing_is_queued_for_somebody_who_does_not_read_the_task(env, told):
    told.person = told.group = False
    assert await _ends(env, agent_work_id=WORK) == {}


@pytest.mark.anyio
async def test_a_group_is_told_only_of_what_everybody_may_read(env, told):
    told.group = False
    queued = await _ends(env, agent_work_id=WORK)
    assert set(queued) == {"feishu-user", "qq-user"} and {payload["work_id"] for payload in queued.values()} == {WORK}


@pytest.mark.anyio
async def test_an_open_task_is_told_to_both(env, told):
    assert set(await _ends(env, agent_work_id=WORK)) == {"feishu-user", "qq-user", "qq-group-conn"}


@pytest.mark.anyio
async def test_a_run_of_no_task_is_told_as_before(env, told):
    told.person = told.group = False
    queued = await _ends(env)
    assert set(queued) == {"feishu-user", "qq-user", "qq-group-conn"} and told.asked == []
    assert all("work_id" not in payload for payload in queued.values())


async def _send(env, may, *, during=None):
    sent = []

    class Channel:
        is_running = True

        async def send_notification_for_owner(self, **kwargs):
            sent.append(kwargs)

    async def summary(_run_id, _user_id):
        if during is not None:
            during()
        return "Done"

    sessions, preferences, deliveries, _service = env
    await _ends(env, agent_work_id=WORK)
    (claimed, *_rest) = [row for row in await deliveries.claim_due_deliveries(now=datetime.now(UTC), limit=10) if row["provider"] == "feishu"]
    worker = NotificationDeliveryWorker(delivery_repo=deliveries, resolve_channel=lambda _: Channel(), resolve_notification_preferences=preferences.get, resolve_run_summary=summary, resolve_task_reader=may)
    await worker._deliver(claimed)
    async with sessions() as session:
        row = await session.get(NotificationDeliveryRow, claimed["id"])
        return sent, row.status, row.last_error


@pytest.mark.anyio
async def test_what_was_queued_before_the_task_was_closed_is_not_sent(env, told):
    async def may(delivery):
        assert delivery["payload"]["work_id"] == WORK
        return False

    assert await _send(env, may) == ([], "failed", "the task is not open to its recipient")


@pytest.mark.anyio
async def test_a_task_closed_while_the_notice_is_being_made_is_not_sent(env, told):
    state = {"open": True}

    async def may(_delivery):
        return state["open"]

    sent, status, _error = await _send(env, may, during=lambda: state.update(open=False))
    assert (sent, status) == ([], "failed")


@pytest.mark.anyio
async def test_when_the_rule_cannot_be_asked_the_notice_waits(env, told):
    async def may(_delivery):
        raise RuntimeError("the database is away")

    assert await _send(env, may) == ([], "pending", "could not verify who reads the task")


@pytest.mark.anyio
async def test_whoever_reads_the_task_gets_the_notice(env, told):
    async def may(_delivery):
        return True

    sent, status, _error = await _send(env, may)
    assert (len(sent), status) == (1, "sent")
