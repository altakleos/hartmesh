"""A message about a task goes out only while whoever gets it may read the task, and a button of an earlier one is no way round."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, event, select
from sqlalchemy.orm import aliased
from test_telegram_work_actions import given_by_casey
from test_telegram_work_file_exports import prepare
from test_telegram_work_file_exports import work_exports as work_exports
from test_telegram_work_preview_recovery import dispatch, install
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.notification_authority import authorize_notification
from app.telegram_bots.notifications import aware
from app.telegram_bots.producer import SOURCE_LOOKS, DeliveryClaimRetired, ProductSourceRetired
from app.telegram_bots.work_event_intents import WorkEventIntents
from app.telegram_bots.work_question_readers import QuestionReaders
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import SpaceDenied

pytestmark = pytest.mark.asyncio


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)


async def casey(e, *, opened=True, off=False):
    """The task is casey's, who uses the synth; the reader of the chat owns the synth."""
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id="casey", email="casey@example.com", display_name="Casey Lind", system_role="user"))
    await given_by_casey(e)
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentWorkRow, e.work["id"])).open_to_everyone = opened
        if off:
            writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="casey", disabled_at=datetime.now(UTC)))


async def takes_away(e, change):
    async with e.db.sessions.begin() as writer:
        if change == "closed":
            (await writer.get(AgentWorkRow, e.work["id"])).open_to_everyone = False
        elif change == "account on again":
            await writer.execute(delete(DisabledIdentityRow).where(DisabledIdentityRow.subject == "casey"))


def during_the_last_check(monkeypatch, sources, act):
    """``act`` happens after the message was prepared and before its last read."""
    original, done = sources.qualify_navigation, []

    async def prepared(*args, **kwargs):
        projection = await original(*args, **kwargs)
        done.append(True)
        await act()
        return projection

    monkeypatch.setattr(sources, "qualify_navigation", prepared)
    return done


def sent(e):
    return [call for call in e.channel.bot.request.calls if call.endpoint in {"sendMessage", "editMessageText", "sendDocument"}]


@pytest.mark.parametrize("change", ["closed", "account on again", None])
async def test_a_question_that_was_prepared_stays_unsent_once_its_reader_may_not_read_the_task(work_delivery, ready, monkeypatch, change):
    e = work_delivery
    await casey(e, opened=change != "account on again", off=change == "account on again")
    install(e)
    sources = e.channel._services.work_request_sources
    done = during_the_last_check(monkeypatch, sources, lambda: takes_away(e, change))
    # The queue holds what was read before the task was casey's: read it again as it is now.
    async with e.db.sessions.begin() as writer:
        for row in await writer.scalars(select(TelegramOutboxRow)):
            row.state = "sent"
    e.identity = await e.plans.plan(e.link, request_id=e.request["id"], dedupe_key="ev:again")
    await dispatch(e, 801)
    assert done
    assert bool(sent(e)) is (change is None), e.dispatch_errors
    if change != "closed":
        return
    for _look in range(1, SOURCE_LOOKS):
        await dispatch(e, 802)
    async with e.db.sessions() as reader:
        ended = await reader.get(TelegramOutboxRow, e.identity)
    assert ended.state == "skipped" and sent(e) == [], "the sender ends it by itself"
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentWorkRow, e.work["id"])).open_to_everyone = True
        asked = await writer.get(HumanInputRequestRow, e.request["id"])
        asked.creator_id = "casey"
        for told in [*await writer.scalars(select(AgentWorkEventRow).where(AgentWorkEventRow.action == "request_input")), *await writer.scalars(select(HumanInputEventRow))]:
            told.actor_id = "casey"
            if isinstance(told, HumanInputEventRow):
                told.receipt = {**told.receipt, "actor_id": "casey"}
        link = await writer.get(TelegramBotLinkRow, e.link.id)
        link.work_baseline_generation, link.connected_at = link.binding_generation, asked.created_at
        for row in await writer.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.id != ended.id)):
            await writer.delete(row)
    readers = QuestionReaders(links=e.db.links, ask=WorkEventIntents(links=e.db.links, human=e.human).ask, clock=lambda: aware(asked.created_at))
    assert (await readers.tick(), await readers.tick()) == (1, 0), "whoever reads the task again is asked"


@pytest.mark.parametrize("about", ["one", "all"])
@pytest.mark.parametrize("change", ["closed", "renamed", "account off", None])
async def test_who_reads_a_task_and_is_named_for_it_counts_as_something_that_moved(work_delivery, ready, about, change):
    from app.telegram_bots.source_state import source_state

    e = work_delivery
    await casey(e)
    item = SimpleNamespace(work_id=e.work["id"] if about == "one" else None)

    async def state():
        async with e.db.sessions() as reader:
            return await source_state(reader, e.link, item)

    async def moved():
        before = await state()
        async with e.db.sessions.begin() as writer:
            if change == "renamed":
                (await writer.get(UserRow, "casey")).display_name = "Casey Lindt"
            elif change == "account off":
                writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="casey", disabled_at=datetime.now(UTC)))
        if change == "closed":
            await takes_away(e, change)
        return before != await state()

    assert await moved() is (change is not None)


@pytest.mark.parametrize("switch", [True, False])
async def test_that_a_question_could_not_be_shown_is_said_once(work_delivery, monkeypatch, switch):
    e = work_delivery
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", switch)
    install(e)
    refused = {"ok": False, "error_code": 400, "description": "Bad Request: message text is empty"}
    for number in range(3):
        if number:
            e.identity = await e.plans.plan(e.link, request_id=e.request["id"], dedupe_key=f"ev:again-{number}")
        async with e.db.sessions.begin() as writer:
            for row in await writer.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.id != e.identity, TelegramOutboxRow.state == "pending")):
                row.state = "sent"
        e.clock.advance(10)
        e.channel.bot.request.enqueue("sendMessage", status=400, body=refused)
        await e.sender.tick()
        await e.sender.drain()
        async with e.db.sessions() as reader:
            assert (await reader.get(TelegramOutboxRow, e.identity)).state == "failed", e.dispatch_errors
    async with e.db.sessions() as reader:
        notices = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.dedupe_key.startswith("delivery-failed:"))))
    assert len(notices) == (1 if switch else 3)


def summaries(e):
    from app.telegram_bots.summary_sources import SummaryReader

    return SummaryReader(work=e.human.work, authority=e.live.authority, links=e.db.links)


async def summary(e):
    now = e.sender.outbox.clock()
    return await summaries(e).read(e.link, as_of=now, since=now - timedelta(days=1))


@pytest.mark.parametrize("change", ["closed", "account on again"])
async def test_a_summary_that_was_prepared_stays_unsent_once_its_reader_may_not_read_a_task_in_it(work_delivery, ready, change):
    e = work_delivery
    await casey(e, opened=change == "closed", off=change != "closed")
    source = await summary(e)
    assert e.request["id"] in {entry["request_id"] for entry in source.sections["waiting"]}
    await source.authorize()
    await takes_away(e, change)
    with pytest.raises((ProductSourceRetired, AgentDenied)):
        await source.authorize()
    assert not any((await summary(e)).sections.values())


async def test_a_summary_names_results_and_failures_to_whoever_has_the_task(work_delivery, ready):
    e = work_delivery
    await casey(e)
    now = e.sender.outbox.clock()
    async with e.db.sessions.begin() as writer:
        old = await writer.get(AgentWorkRow, e.work["id"])
        fields = {column.name: getattr(old, column.name) for column in old.__table__.columns}
        for giver in ("casey", e.link.owner_user_id):
            for status in ("completed", "open"):
                change = {"id": f"{giver[:4]}-{status}", "creator_id": giver, "giver_id": None, "objective": f"{giver} {status}", "status": status, "blocker": None}
                basis, attempt = uuid4().hex, uuid4().hex
                if status == "completed":
                    outcome = {"id": basis, "attempt_id": attempt, "assignment_revision": old.assignment_revision, "statement": "Done.", "sources": [], "evidence_revision": 1}
                    change |= {"review_required": False, "review_state": "reported", "outcome_id": basis, "outcome_assignment_revision": old.assignment_revision, "outcome": outcome}
                work = AgentWorkRow(**{**fields, **change, "created_at": now - timedelta(hours=1)})
                writer.add(work)
                await writer.flush()
                ended = "succeeded" if status == "completed" else "failed"
                writer.add(
                    AgentWorkAttemptRow(
                        id=attempt,
                        work_id=work.id,
                        activation_id=uuid4().hex,
                        requester_id=giver,
                        assignment_revision=work.assignment_revision,
                        instance_generation=1,
                        definition_revision=work.definition_revision,
                        status=ended,
                        request={},
                        settled_at=now - timedelta(minutes=5),
                        created_at=now - timedelta(minutes=30),
                    )
                )
    sections = (await summary(e)).sections
    mine = e.link.owner_user_id
    assert [entry["objective"] for entry in sections["finished"]] == [f"{mine} completed"]
    assert [entry["objective"] for entry in sections["interrupted"]] == [f"{mine} open"]


async def test_each_task_names_the_person_who_has_that_one(work_delivery, ready):
    """Also in a query that reads the assignment under its own name, where a query inside it would read any."""
    from app.telegram_bots.task_relations import holder_name

    e = work_delivery
    await casey(e)
    async with e.db.sessions.begin() as writer:
        old = await writer.get(AgentWorkRow, e.work["id"])
        fields = {column.name: getattr(old, column.name) for column in old.__table__.columns}
        writer.add(AgentWorkRow(**{**fields, "id": "own", "creator_id": e.link.owner_user_id, "giver_id": None}))
    other = aliased(AgentWorkRow)
    async with e.db.sessions() as reader:
        for work in (AgentWorkRow, other):
            query = select(work.id, holder_name(work.id, e.link.owner_user_id, None)).join(AgentInstanceRow, AgentInstanceRow.id == work.instance_id)
            assert dict((await reader.execute(query.where(work.id.in_(["own", old.id])))).tuples().all()) == {"own": None, old.id: "Casey Lind"}


async def test_the_last_read_of_a_summary_does_not_grow_with_its_tasks(work_delivery, ready):
    e = work_delivery
    await casey(e)

    async def statements():
        source, seen = await summary(e), []

        def count(_connection, _cursor, statement, *_rest):
            seen.append(statement)

        event.listen(e.db.engine.sync_engine, "before_cursor_execute", count)
        try:
            await source.authorize()
        finally:
            event.remove(e.db.engine.sync_engine, "before_cursor_execute", count)
        return len(seen)

    one = await statements()
    async with e.db.sessions.begin() as writer:
        old = await writer.get(AgentWorkRow, e.work["id"])
        fields = {column.name: getattr(old, column.name) for column in old.__table__.columns}
        for number in range(4):
            writer.add(AgentWorkRow(**{**fields, "id": f"more-{number}"}))
    assert await statements() == one


async def test_a_task_that_closes_while_its_message_is_renewed_ends_the_message(work_delivery, ready, monkeypatch):
    """A renewal reads its source once more when it finds it gone; that is no way to a message after all, nor to trying for ever."""
    from test_telegram_status_updates import progress, shown

    e = work_delivery
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    _root, e.work, execution, scope, _run, worker, clock, updates = await shown(e)
    await casey(e)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    change = await progress(e, execution, scope, worker, "Checked the first guide.")
    clock.advance(30)
    assert await updates.materialize(e.link, change)
    await progress(e, execution, scope, worker, "Checked both guides.")
    refresh, closes = updates.refresh, []

    async def closed(*args):
        if not closes:
            closes.append(True)
            await takes_away(e, "closed")
        return await refresh(*args)

    monkeypatch.setattr(updates, "refresh", closed)
    before = len(sent(e))
    for _ in range(3):
        await e.sender.tick()
        await e.sender.drain()
        clock.advance(2)
    assert closes and len(sent(e)) == before
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramOutboxRow, change)).state == "skipped", e.dispatch_errors


@pytest.mark.parametrize("class_,change,ends", [("question", "closed", True), ("question", None, False), ("result", None, True), ("result", "account off", False), ("reminder", None, True)])
async def test_a_message_that_was_never_prepared_ends_once_it_is_not_for_its_reader(work_delivery, ready, class_, change, ends):
    from app.telegram_bots.notification_disposition import retire_anothers_task
    from app.telegram_bots.producer import _item

    e = work_delivery
    await casey(e, opened=change != "closed", off=change == "account off")
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramOutboxRow, e.identity)
        row.class_, row.parts = class_, []
    async with e.db.sessions() as reader:
        item = _item(await reader.get(TelegramOutboxRow, e.identity))
    outbox = e.channel._services.outbox
    assert await retire_anothers_task(outbox, e.link, item, available=lambda: False) is False
    assert await retire_anothers_task(outbox, e.link, item, available=lambda: True) is ends
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, e.identity)
        assert (row.state, row.skip_reason) == (("skipped", "no-access") if ends else ("pending", None))


@pytest.mark.parametrize("closed", [None, "its own", "another"])
async def test_a_file_of_a_result_leaves_only_while_its_reader_may_read_the_task_it_lies_in(work_exports, ready, closed):
    e = work_exports
    async with e.db.sessions() as reader:
        slot = await reader.scalar(select(SpaceBackingRow.slot_id).where(SpaceBackingRow.space_id == e.home.id))
    notes = e.files.catalog.verified[slot].data_path / f"assignments/{e.work['id']}/notes.txt"
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_bytes(b"notes")
    await casey(e)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(AgentWorkRow, e.result["id"])
        row.outcome = {**row.outcome, "sources": [{"kind": "space_file", "space_id": e.home.id, "path": f"assignments/{e.work['id']}/notes.txt"}]}
        row.open_to_everyone = True
    access = await prepare(e)
    if closed is None:
        assert await access.read(max_bytes=50) == b"notes"
        return
    if closed == "another":
        await takes_away(e, "closed")
    else:
        async with e.db.sessions.begin() as writer:
            row = await writer.get(AgentWorkRow, e.result["id"])
            row.creator_id, row.open_to_everyone = "casey", False
    with pytest.raises((AgentDenied, SpaceDenied)):
        await access.read(max_bytes=50)
    assert not e.native_reads


async def test_a_notification_about_a_task_without_a_source_of_its_own_asks_the_same(work_delivery, ready):
    e = work_delivery
    await casey(e)
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)).quiet_enabled = False
        row = await writer.get(TelegramOutboxRow, e.identity)
        row.state, row.claim_owner, row.claim_id = "sending", "worker", "claim"
        row.parts = [{**row.parts[0], "state": "sending"}, *row.parts[1:]]
        part_id = row.parts[0]["part_id"]
    outbox = e.channel._services.outbox
    host = SimpleNamespace(authority=e.live.authority, links=e.db.links, settings=e.db.settings, outbox=outbox, config=e.db.links.config)
    captured = await outbox.capture_sending_part(link_id=e.link.id, outbox_id=e.identity, part_id=part_id, claim_owner="worker", claim_id="claim", token_revision=e.link.token_revision)
    assert captured.item.work_id == e.work["id"]
    await authorize_notification(host, captured, silent=False, now=outbox.clock())
    await takes_away(e, "closed")
    with pytest.raises(DeliveryClaimRetired):
        await authorize_notification(host, captured, silent=False, now=outbox.clock())


async def test_a_question_that_waited_in_the_queue_when_its_task_became_a_colleagues_goes_out_as_it_is_now(work_delivery, ready):
    e = work_delivery
    await casey(e)
    install(e)
    for update in (801, 802):
        await dispatch(e, update)
    (call,) = sent(e)
    lines = call.parameters["text"].splitlines()
    assert lines[1] == f"{e.request['instance_name']}, working for Casey Lind" and lines[2].endswith(f"asks: {e.request['question']}")
