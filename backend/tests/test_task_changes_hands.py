"""Who has a closed task when its giver's account goes off, comes back or is deleted, when only the access goes, and when the synth is handed over.

The accounts change with the operator's own commands. Toni owns the synth, Casey
gave it the task, Ana can use it as well, and Bo is asked to take it over.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_instances import instances as instances
from test_agent_work_records import submit_fixture
from test_agent_work_records import work as work
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as bare_world  # noqa: F401 (fixture)
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_task_in_hand import Task
from test_timed_piece_ends import RESULT
from test_timed_piece_ends import works as works
from test_timed_task_acts import TASKS
from test_timed_task_acts import ask as ask
from test_timed_task_owners import accounts as accounts
from test_timed_task_owners import give_to
from test_work_execution import execution as execution

from app.gateway.auth.models import User
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.sharing import change_person
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
NOBODY = (None, None)


class Hands:
    """One closed task of Casey's that waits for an answer or for a review."""

    def __init__(self, accounts, synth, people, work, record):
        self.accounts, self.world, self.synth, self.people, self.work, self.record = accounts, accounts.world, synth, people, work, record
        self.task = Task(SimpleNamespace(rows=self.rows, service=SimpleNamespace(work=work)), record["id"])

    async def rows(self, table, *where):
        async with self.world.sf() as session:
            return list(await session.scalars(select(table).where(*where)))

    def of(self, name):
        return PrincipalRef("human", self.people[name])

    async def account(self, command, name):
        await self.world.command.run(command, account_id=self.people[name])

    async def reads(self, name):
        """Whether this person reads it, and what they are told of why it is theirs."""
        try:
            return True, (await self.work.get(actor=self.of(name), instance_id=self.synth.id, work_id=self.task.id))["mine"]
        except AgentDenied:
            return False, None

    async def who(self):
        """Everybody who reads it, each with why it is in their hands; those whose account is off are not asked."""
        found = {}
        for name in self.people:
            read, why = await self.reads(name)
            if read:
                found[name] = why
        return found

    async def begin(self, waits):
        if waits == "question":
            await self.task.asks(by=self.of("casey"))
        else:
            self.outcome = await submit_fixture(self.world.sf, self.record)

    async def settles(self, name, waits):
        """This person does what it waits for."""
        if waits == "question":
            assert await self.task.waits(self.of(name))
            assert (await self.task.answer(self.of(name)))["state"] == "answered"
        else:
            accepted = dict(outcome_id=self.outcome, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
            assert (await self.task.command(self.of(name), "accept", **accepted))["status"] == "completed"

    async def refuses(self, name, waits):
        with pytest.raises(AgentDenied):
            await self.settles(name, waits) if waits == "review" else await self.task.answer(self.of(name))


@pytest_asyncio.fixture
async def hands(accounts):
    world = accounts.world
    people = {"toni": world.owner, "casey": world.peer}
    for name in ("ana", "bo"):
        people[name] = str((await world.repo.create_user(User(email=f"{name}@example.com", password_hash="fixture"))).id)
    synth = await world.synth("shared", people["casey"], people["ana"], people["bo"])
    work = AgentWork(world.service)
    record = await work.delegate(actor=PrincipalRef("human", people["casey"]), instance_id=synth.id, request=DelegateWork(operation_id=operation(), objective="Compare", success_criteria="List the gaps"))
    return Hands(accounts, synth, people, work, record)


@pytest.fixture(params=["question", "review"])
def waits(request):
    return request.param


# ── The giver has left ────────────────────────────────────────────────────


async def test_the_owner_has_it_while_the_givers_account_is_off(hands, waits):
    await hands.begin(waits)
    assert await hands.who() == {"casey": "giver"}
    await hands.refuses("toni", waits)

    await hands.account("disable", "casey")
    assert await hands.who() == {"toni": "account-off"}
    await hands.refuses("ana", waits)
    await hands.settles("toni", waits)


async def test_turned_on_again_it_goes_back(hands, waits):
    await hands.begin(waits)
    await hands.account("disable", "casey")
    await hands.account("enable", "casey")
    assert await hands.who() == {"casey": "giver"}
    await hands.refuses("toni", waits)
    await hands.settles("casey", waits)


async def test_a_deleted_giver_leaves_it_to_the_owner_for_good(hands, waits):
    await hands.begin(waits)
    await hands.account("disable", "casey")
    await hands.account("release-seat", "casey")
    assert await hands.who() == {"toni": "account-deleted"}
    await hands.settles("toni", waits)
    # And to whoever owns the synth after them.
    await hands.accounts.assign(hands.synth, hands.people["bo"])
    assert await hands.who() == {"bo": "account-deleted"}


async def test_without_an_owner_it_waits_for_the_next_one(hands, waits):
    await hands.begin(waits)
    await hands.account("disable", "toni")
    assert await hands.who() == {"casey": "giver"}, "the giver needs no owner"
    await hands.account("disable", "casey")
    assert await hands.who() == {}
    await hands.refuses("ana", waits)

    await hands.accounts.assign(hands.synth, hands.people["bo"])
    assert await hands.who() == {"bo": "account-off"}
    await hands.settles("bo", waits)


async def test_the_owner_who_comes_back_finds_it_too(hands, waits):
    await hands.begin(waits)
    for name in ("toni", "casey"):
        await hands.account("disable", name)
    await hands.account("enable", "toni")
    assert await hands.who() == {"toni": "account-off"}
    await hands.settles("toni", waits)


# ── Only the access was taken away ────────────────────────────────────────


async def test_nobody_takes_the_place_of_a_giver_who_only_lost_the_access(hands, waits):
    await hands.begin(waits)
    agents, toni = hands.world.service, hands.of("toni")
    await change_person(agents, actor=toni, instance_id=hands.synth.id, user_id=hands.people["casey"], share=False)
    assert await hands.who() == {}
    for name in ("toni", "ana", "casey"):
        await hands.refuses(name, waits)
    await change_person(agents, actor=toni, instance_id=hands.synth.id, user_id=hands.people["casey"], share=True)
    assert await hands.who() == {"casey": "giver"}
    await hands.settles("casey", waits)


async def test_an_open_one_stays_open_for_the_others(hands, waits):
    await hands.begin(waits)
    async with hands.world.sf() as session, session.begin():
        (await session.get(AgentWorkRow, hands.task.id)).open_to_everyone = True
    await change_person(hands.world.service, actor=hands.of("toni"), instance_id=hands.synth.id, user_id=hands.people["casey"], share=False)
    assert await hands.who() == {"toni": None, "ana": None, "bo": None}


# ── Handing over ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("opened", [False, True])
async def test_a_task_without_a_set_time_stays_with_whoever_gave_it(hands, waits, opened):
    await hands.begin(waits)
    own = await hands.work.delegate(actor=hands.of("toni"), instance_id=hands.synth.id, request=DelegateWork(operation_id=operation(), objective="Sort", success_criteria="By date"))
    async with hands.world.sf() as session, session.begin():
        for work_id in (hands.task.id, own["id"]):
            (await session.get(AgentWorkRow, work_id)).open_to_everyone = opened
    await give_to(SimpleNamespace(service=SimpleNamespace(agents=hands.world.service)), hands.synth, hands.people["bo"], by=hands.of("toni"))

    others = {name: None for name in hands.people} if opened else {}
    assert await hands.who() == {**others, "casey": "giver"}
    first, hands.task.id = hands.task.id, own["id"]
    assert await hands.who() == {**others, "toni": "giver"}, "the former owner's own"
    hands.task.id = first
    await hands.settles("casey", waits)


@pytest.mark.usefixtures("open_tasks")
@pytest.mark.parametrize("opened", [False, True])
async def test_a_task_with_a_set_time_goes_with_all_its_results(company, works, ask, opened):
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, sharing="shared")
    await company.give()
    await company.write(ScheduledTaskDetailsRow, ScheduledTaskDetailsRow.task_id == "weekly", open_to_everyone=opened)
    for number in range(2):
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", next_run_at=datetime.now(UTC) - timedelta(minutes=1))
        await company.poll()
        await works[number].report(**RESULT)
        await works[number].end()
        await company.poll()
    pieces = [piece for _time, piece in await company.history()]
    assert [piece.outcome for piece in pieces] == ["result", "result"]
    paths = [f"{TASKS}/weekly", *(f"/api/agent-instances/{company.instance.id}/work/{piece.work_id}" for piece in pieces)]

    async def reads(person):
        return [(await ask("GET", path, by=person)).status_code == 200 for path in paths]

    assert (await reads(ALICE), await reads(BOB)) == ([True] * 3, [opened] * 3)
    await give_to(company, company.instance, "bob")
    assert (await reads(BOB), await reads(ALICE)) == ([True] * 3, [opened] * 3)
    told = [(await ask("GET", path, by=BOB)).json() for path in paths]
    assert {(one["open_to_everyone"], one["mine"]) for one in told} == {(opened, "giver")}
