"""Controlled evidence, real human accounts, conversation grants and list reads."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from _conversation_people_test_support import ADMIN, CAROL, DAVE, people_case
from _storage_spaces_test_support import ALICE, BOB
from sqlalchemy import JSON, Column, Integer, LargeBinary, MetaData, String, Table, cast, delete, event, func, select, text, update
from test_agent_instances import instances as instances
from test_agent_instances import share
from test_conversation_people import current, row

from deerflow.access import tasks
from deerflow.agent_instances import conversation_consent as consent
from deerflow.agent_instances import conversation_people, person_memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.teams import TeamRow, TeamStayRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

pytestmark = pytest.mark.asyncio
proof = Table("controlled_snapshot", MetaData(), Column("chat", String, primary_key=True), Column("version", Integer), Column("body", JSON))
EXTRA = [PrincipalRef("human", f"guest{i:02}") for i in range(34)]


async def source(session, chat):
    size = func.length(cast(proof.c.body, LargeBinary)) if session.bind.dialect.name == "sqlite" else func.octet_length(cast(proof.c.body, String))
    record = (await session.execute(select(proof).where(proof.c.chat == chat, size <= 1048576).with_for_update())).first()
    if record:
        return dict(record.body, version=record.version)


@pytest_asyncio.fixture
async def lab(instances, monkeypatch):
    case = await people_case(instances, monkeypatch, shared_with=(BOB, CAROL, DAVE, ADMIN))
    async with case.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[model.__table__ for model in (RunEventRow, MemoryClearingRow, TeamRow, TeamStayRow)])
        await conn.run_sync(proof.metadata.create_all)
        await conn.run_sync(consent.schema.create_all)
    old = case.agents.directory.human

    async def resolve(ref):
        return ResolvedPrincipal(ref) if ref in EXTRA else await old(ref)

    case.agents.directory.human = resolve
    async with case.sf() as session, session.begin():
        session.add_all(UserRow(id=p.subject_id, email=p.subject_id + "@example.org", display_name="A. Guest") for p in EXTRA)
    await share(case.agents, case.agent, *EXTRA)
    case.chat = await case.conversation(ALICE, title="restricted heading")
    assert (await case.add(ALICE, case.chat, BOB)).status_code == 201
    case.now = 1800000000.0
    case.config = {}

    def installed(*, use_runtime_override):
        assert not use_runtime_override
        return SimpleNamespace(**case.config)

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", installed)
    case.restart = lambda: consent.Additions(case.authority, source, clock=lambda: case.now)
    case.service = case.restart()
    case.body = dict(
        scope="direct-specialist",
        permissions={"alice": ["agents:read", "agents:write", "threads:write"]},
        instance=case.agent.id,
        context=["display"],
        outstanding=[],
        former={},
        directory={},
        directory_default="email",
        entries=[
            dict(key="1", kind="file", writer="bob", text="plans.csv", revision="r1"),
            dict(key="2", kind="message", writer="alice", text="Prepare the planting map", revision="r2"),
            dict(key="3", kind="reply", writer=None, text="restricted reply", revision="r3"),
        ],
    )
    async with case.sf() as session, session.begin():
        case.body["incarnation"] = (await session.get(ThreadMetaRow, case.chat)).incarnation
        people = await session.scalars(select(UserRow).where(UserRow.id.in_(("alice", "bob", "administrator"))))
        case.body["writer_accounts"] = {person.id: person.created_at.isoformat() for person in people}
        await session.execute(proof.insert().values(chat=case.chat, version=1, body=case.body))

    async def change(**kwargs):
        case.body.update(kwargs)
        async with case.sf() as session, session.begin():
            await session.execute(update(proof).values(version=proof.c.version + 1, body=case.body))

    case.publish = change
    return case


@pytest.mark.parametrize("damage", [{"name": ""}, {"creator_id": ""}])
async def test_damaged_identity(lab, damage):
    a, b = await waiting(lab)
    await lab.change(**damage)
    assert not await lab.authority.allowed(actor=ALICE, thread_id=lab.chat)
    assert (await lab.service.decide(BOB, b, "agree")).state == "obsolete"
    assert await current(lab, lab.chat) == {"alice", "bob"}
    with pytest.raises(consent.Unavailable):
        await start_review(lab.service, ALICE, lab.chat, ["carol"])


async def test_provider_permissions(lab):
    rights = lab.body["permissions"]
    for permission in rights["alice"]:
        await lab.publish(permissions={"alice": [role for role in rights["alice"] if role != permission]})
        with pytest.raises(consent.Unavailable):
            await start_review(lab.service, ALICE, lab.chat, ["carol"])
        await lab.publish(permissions=rights)
    a, b = await waiting(lab)
    await lab.publish(permissions={})
    assert (await lab.service.decide(BOB, b, "agree")).state == "obsolete"
    await lab.publish(permissions=rights)
    a, b = await waiting(lab)
    await lab.publish(permissions={})
    await lab.publish(permissions=rights)
    assert (await lab.service.status(ALICE, a)).state == "obsolete"
    assert await current(lab, lab.chat) == {"alice", "bob"}


@pytest.mark.parametrize("user", ["alice", "bob", "carol"])
async def test_identity_disablement(lab, user):
    a, b = await waiting(lab)
    async with lab.sf.begin() as db:
        db.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=user, disabled_at=datetime.now(UTC)))
    with pytest.raises(consent.Unavailable):
        await start_review(lab.service, ALICE, lab.chat, ["carol"])
    assert (await lab.service.decide(BOB, b, "agree")).state in ("obsolete", "unknown")
    assert await current(lab, lab.chat) == {"alice", "bob"}


async def test_exact_review_retry(lab):
    s = lab.service
    op = await s.issue(ALICE, lab.chat)
    first = await s.review(ALICE, lab.chat, ["carol"], operation=op)
    assert await lab.restart().review(ALICE, lab.chat, ["carol"], operation=op) == first
    replacement = await s.issue(ALICE, lab.chat)
    changed = await s.review(ALICE, lab.chat, ["dave"], operation=replacement, replace=first.handle)
    assert await lab.restart().review(ALICE, lab.chat, ["dave"], operation=replacement, replace=first.handle) == changed
    for actor, selection, old in ((ALICE, ["carol"], first.handle), (ALICE, ["dave"], None), (BOB, ["dave"], first.handle)):
        with pytest.raises(consent.Unavailable):
            await s.review(actor, lab.chat, selection, operation=replacement, replace=old)
    assert (await s.review(ALICE, lab.chat, ["carol"], operation=op)).state == "obsolete"
    await s.decide(ALICE, changed.handle, "submit")
    assert (await lab.restart().review(ALICE, lab.chat, ["dave"], operation=replacement, replace=first.handle)).state == "waiting"
    lab.now += 259200 + consent.RETENTION
    await s.cleanup()
    with pytest.raises(consent.Unavailable):
        await s.review(ALICE, lab.chat, ["carol"], operation=op)


async def test_expired_replacement(lab):
    first, _ = await waiting(lab)
    lab.now += 259200
    await start_review(lab.service, ALICE, lab.chat, ["dave"], replace=first)
    view = await lab.service.status(ALICE, first)
    assert view.state == "expired" and view.missing == ("bob@example.com",)


@pytest.mark.parametrize("reason", ["replace", "history", "capacity"])
async def test_early_retirement(lab, monkeypatch, reason):
    lab.config["action_review_wait_seconds"] = 100 * consent.RETENTION
    first, writer = await waiting(lab)
    lab.now += 3600
    if reason == "replace":
        replacement = await start_review(lab.service, ALICE, lab.chat, ["dave"], replace=first)
        await lab.service.decide(ALICE, replacement.handle, "submit")
    elif reason == "history":
        await lab.publish(entries=lab.body["entries"][:2])
    else:
        with monkeypatch.context() as limited:
            limited.setattr(consent, "MAX_PEOPLE", 3)
            assert (await lab.service.status(ALICE, first)).state == "unknown"
    assert (await lab.service.status(ALICE, first)).state == "obsolete"
    lab.now += consent.RETENTION - 1
    assert await lab.service.cleanup() == 0
    assert (await lab.restart().status(BOB, writer)).state == "obsolete"
    lab.now += 1
    assert await lab.restart().cleanup() == 1
    assert (await lab.service.status(ALICE, first)).state == "unknown"
    assert (await lab.service.decide(BOB, writer, "agree")).state == "unknown"
    if reason == "replace":
        assert (await lab.service.status(ALICE, replacement.handle)).state == "waiting"


async def test_draft_retirement_cannot_extend_original_cutoff(lab):
    draft = await start_review(lab.service, ALICE, lab.chat, ["carol"])
    lab.now += consent.RETENTION - 1
    assert (await lab.service.decide(ALICE, draft.handle, "cancel")).state == "withdrawn"
    lab.now += 1
    assert await lab.service.cleanup() == 1


async def test_missing_recipient_retirement(lab):
    lab.config["action_review_wait_seconds"] = 100 * consent.RETENTION
    first, _ = await waiting(lab)
    async with lab.sf.begin() as db:
        await db.execute(delete(UserRow).where(UserRow.id == "carol"))
    assert (await lab.service.status(ALICE, first)).state == "unknown"
    lab.now += consent.RETENTION
    assert await lab.service.cleanup() == 1


async def test_cleanup_rechecks_cutoff(lab):
    first, _ = await waiting(lab)
    lab.now += 259200 + consent.RETENTION
    if lab.sf.kw["bind"].dialect.name == "sqlite":
        # SQLite reserves the writer before selecting candidates.
        async with lab.sf.begin() as db:
            await db.execute(update(consent.AdditionRow).values(purge=lab.now + 300))
            worker = asyncio.create_task(lab.service.cleanup())
            await asyncio.sleep(0)
            assert not worker.done()
        assert await worker == 0
        assert (await lab.service.status(ALICE, first)).state == "expired"
        return
    blocked = []

    def removing(conn, cursor, statement, *args):
        if statement.startswith("DELETE FROM chat_additions"):
            blocked.append(conn.connection.driver_connection.get_server_pid())

    engine = lab.sf.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", removing)
    try:
        async with lab.sf.begin() as db:
            await db.execute(update(consent.AdditionRow).values(purge=lab.now + 300))
            worker = asyncio.create_task(lab.service.cleanup())
            async with asyncio.timeout(10):
                while not blocked or not await db.scalar(text("SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"), {"pid": blocked[0]}):
                    await asyncio.sleep(0.01)
        assert await worker == 0
        assert (await lab.service.status(ALICE, first)).state == "expired"
    finally:
        event.remove(engine, "before_cursor_execute", removing)


async def test_read_ceiling(lab):
    await lab.publish(entries=[dict(lab.body["entries"][0], text="x" * 1048576)])
    async with lab.sf() as db:
        assert await source(db, lab.chat) is None


async def start_review(service, actor, chat, selection, **options):
    operation = await service.issue(actor, chat)
    return await service.review(actor, chat, selection, operation=operation, **options)


async def waiting(lab, ids=("carol", "dave")):
    s = lab.service
    draft = await start_review(s, ALICE, lab.chat, ids)
    pending = await s.decide(ALICE, draft.handle, "submit")
    assert pending.state == "waiting" and pending.missing == ("bob@example.com",)
    (other,) = await s.inbox(BOB)
    return pending.handle, other


async def test_review_boundaries_and_membership(lab):
    case = lab
    s = case.service
    assert (await case.add(ALICE, case.chat, ADMIN)).status_code == 201
    prior = await row(case, case.chat, BOB)
    assert (await case.leave(BOB, case.chat)).status_code == 204
    await case.publish(former={"bob": 1}, directory={"bob": {"guest00": "G001", "guest01": "G002"}})
    selected = EXTRA[:2] + [BOB]
    await case.conversation(ALICE, kind="assignment")
    async with case.sf() as db, db.begin():
        work = await db.scalar(select(AgentWorkRow))
        work.open_to_everyone = False
        db.add(TeamRow(id="unit", name="Blue"))
        await db.flush()
        db.add_all(TeamStayRow(team_id="unit", user_id=p.subject_id, joined_at=datetime.now(UTC), role="member") for p in selected)
        db.add(RunEventRow(thread_id=case.chat, run_id="entry", category="message", event_type="llm.ai.response", seq=3))
    draft = await start_review(s, ALICE, case.chat, ["dave"])
    review = await start_review(s, ALICE, case.chat, [p.subject_id for p in selected], replace=draft.handle)
    assert (await s.decide(ALICE, draft.handle, "submit")).state == "obsolete"
    assert review.total == 3 and [p.identifier for p in review.people] == ["bob@example.com", "guest00@example.org", "guest01@example.org"]
    assert review.writable and review.includes_later and review.replies_may_repeat_private_details
    assert [e.text for e in review.history] == ["plans.csv", "Prepare the planting map", "restricted reply"]
    pending = await s.decide(ALICE, review.handle, "submit")
    assert pending.missing == ("bob@example.com",) and await s.inbox(ADMIN) == ()
    (other,) = await s.inbox(BOB)
    permitted = await s.status(BOB, other)
    assert permitted.includes_later and [e.revision for e in permitted.history] == ["r1"]
    assert [p.identifier for p in permitted.people] == ["bob@example.com", "G001", "G002"]
    assert "restricted" not in repr(permitted) and "guest00@example" not in repr(permitted)
    assert not await case.listed(BOB)
    assert (await s.status(BOB, pending.handle)).state == "unknown"
    assert (await s.decide(ADMIN, other, "agree")).state == "unknown"
    assert await current(case, case.chat) == {"alice", "administrator"}
    assert (await s.decide(BOB, other, "agree")).state == "completed"
    async with case.sf() as db, db.begin():
        db.add(TeamStayRow(team_id="unit", user_id="dave", joined_at=datetime.now(UTC), role="member"))
        assert await db.scalar(person_memory.may_use(case.chat, case.agent.id, "alice")) is None
        assert await tasks.may_read(db, work.id, "alice")
        for person in selected:
            assert not await tasks.may_read(db, work.id, person.subject_id)
        assert not await db.scalar(select(TeamStayRow).where(TeamStayRow.user_id == "alice"))
    assert await case.listed(DAVE) == []
    for p in selected:
        assert case.chat in await case.listed(p)
        assert await case.authority.allowed(actor=p, thread_id=case.chat)
        fresh = await row(case, case.chat, p)
        assert fresh.participation_id and fresh.participation_id != prior.participation_id
        assert fresh.seen_message_seq == 3 and not (fresh.archived or fresh.pinned or fresh.colleague_version)
    assert (await s.status(BOB, other)).history == ()
    assert (await case.leave(BOB, case.chat)).status_code == 204
    assert (await case.restart().decide(BOB, other, "agree")).state == "completed"
    assert not await case.listed(BOB)


async def test_lost_replies_and_expiry(lab):
    s = lab.service
    lab.body["entries"][1]["text"] = "Schedule a violin tuning"
    await lab.publish()
    first, other = await waiting(lab)
    lab.config["action_review_wait_seconds"] = 10
    s = lab.restart()
    assert (await s.decide(ALICE, first, "submit")).deadline == lab.now + 259200
    for _ in range(3):
        assert (await s.status(BOB, other)).state == "waiting"
    lab.now += 10
    assert (await s.decide(BOB, other, "agree")).state == "completed"
    original = await row(lab, lab.chat, CAROL)
    assert (await lab.restart().decide(ALICE, first, "submit")).state == "completed"
    assert (await lab.restart().decide(BOB, other, "agree")).state == "completed"
    assert (await row(lab, lab.chat, CAROL)).participation_id == original.participation_id
    assert (await lab.leave(CAROL, lab.chat)).status_code == 204
    assert (await lab.restart().decide(BOB, other, "agree")).state == "completed"
    assert not await lab.listed(CAROL)
    fresh, writer = await waiting(lab, ("carol",))
    lab.config.clear()
    lab.now += 10
    assert (await lab.restart().decide(BOB, writer, "agree")).state == "expired"
    assert (await s.status(ALICE, fresh)).missing == ("bob@example.com",)
    assert not await lab.listed(CAROL)


async def test_sole_writer_and_limits(lab):
    s = lab.service
    await lab.publish(entries=lab.body["entries"][1:])
    for people in ([], ["carol", "carol"], ["carol", "alice"], ["bob"], ["dave", "unknown"], ["team:unit"], "carol", ["guest*"], [p.subject_id for p in EXTRA]):
        with pytest.raises(consent.Unavailable):
            await start_review(s, ALICE, lab.chat, people)
    with pytest.raises(consent.Unavailable):
        await start_review(s, ADMIN, lab.chat, ["carol"])
    selected = [p.subject_id for p in EXTRA[:32] if p != EXTRA[10]]
    draft = await start_review(s, ALICE, lab.chat, selected)
    assert len(draft.filtered("guest11")) == 1 and draft.total == 31
    assert (await s.decide(ALICE, draft.handle, "submit")).state == "completed"
    assert await current(lab, lab.chat) == {"alice", "bob", *selected}
    assert not await lab.listed(EXTRA[10])


@pytest.mark.parametrize("paused", [True, False])
async def test_actual_read_and_execution(lab, paused):
    s = lab.service
    old = await start_review(s, ALICE, lab.chat, ["dave"])
    if paused:
        await lab.change(status="suspended")
    else:
        await lab.ownerless()
        await share(lab.agents, lab.agent, ALICE)
    assert (await s.decide(ALICE, old.handle, "submit")).state == "obsolete"
    a, b = await waiting(lab, ("dave",))
    assert (await s.status(ALICE, a)).writable is not paused
    assert (await s.decide(BOB, b, "agree")).state == "completed"
    assert lab.chat in await lab.listed(DAVE)
    if paused:
        with pytest.raises(AgentDenied):
            await lab.authority.execution(actor=DAVE, thread_id=lab.chat)
        await lab.change(status="active")
    assert (await lab.authority.execution(actor=DAVE, thread_id=lab.chat)).requester == DAVE


async def test_source_and_scope_required(lab):
    from deerflow.persistence.run.model import BRANCH_BEING_MADE, RunRow

    s = lab.service

    async def denied():
        with pytest.raises(consent.Unavailable):
            await start_review(s, ALICE, lab.chat, ["carol", "dave"])

    lab.turned_off.add(BOB)
    await denied()
    lab.turned_off.clear()
    original = lab.body.copy()
    for invalid in (
        dict(context=[]),
        dict(context=["private"]),
        dict(scope="team"),
        dict(scope="direct"),
        dict(incarnation="other"),
        dict(outstanding=["prepared"]),
        dict(entries=[dict(original["entries"][0], writer=None)]),
        dict(directory={"bob": {"carol": "same", "dave": "SAME "}}),
        dict(directory={"bob": {"carol": None}}),
        dict(entries=[original["entries"][0]] * 513),
    ):
        await lab.publish(**invalid)
        await denied()
        await lab.publish(**original)
    await lab.change(sharing="private")
    await denied()
    await lab.change(sharing="shared")
    async with lab.sf() as db, db.begin():
        db.add(RunRow(run_id="building", thread_id=lab.chat, metadata_json={BRANCH_BEING_MADE: True}, operation_kind="branch"))
    await denied()
    async with lab.sf() as db, db.begin():
        await db.execute(delete(RunRow))
    await lab.leave(BOB, lab.chat)
    await denied()
    for kind in ("assignment", "telegram"):
        chat = await lab.conversation(ALICE, kind=kind)
        async with lab.sf() as db, db.begin():
            thread = await db.get(ThreadMetaRow, chat)
            await db.execute(proof.insert().values(chat=chat, version=1, body=dict(original, incarnation=thread.incarnation, entries=[])))
        with pytest.raises(consent.Unavailable):
            await start_review(s, ALICE, chat, ["carol"])
    with pytest.raises(consent.Unavailable):
        await start_review(consent.Additions(lab.authority, None), ALICE, lab.chat, ["carol"])


async def test_decisions(lab):
    s = lab.service
    a, b = await waiting(lab)
    with pytest.raises(consent.Unavailable):
        await s.decide(BOB, b, "yes")
    assert (await s.decide(BOB, b, "decline")).state == "refused"
    assert (await lab.restart().decide(BOB, b, "decline")).state == "refused"
    with pytest.raises(consent.Unavailable):
        await s.decide(BOB, b, "agree")
    assert (await s.status(ALICE, a)).state == "refused"
    a, b = await waiting(lab)
    assert (await s.decide(ALICE, a, "cancel")).state == "withdrawn"
    assert (await s.decide(BOB, b, "agree")).state == "withdrawn"
    assert (await lab.add(ALICE, lab.chat, ADMIN)).status_code == 201
    await lab.publish(entries=[*lab.body["entries"], dict(key="4", writer="administrator", kind="message", text="Ready", revision="r4")])
    for _ in range(2):
        view = await start_review(s, ALICE, lab.chat, ["carol"])
        assert (await s.decide(ALICE, view.handle, "submit")).missing == ("administrator@example.com", "bob@example.com")
        (writer,) = await s.inbox(BOB)
        assert (await s.decide(BOB, writer, "agree")).agreed
        assert (await lab.restart().decide(BOB, writer, "agree")).agreed
        assert (await s.status(ALICE, view.handle)).missing == ("administrator@example.com",)
        (other,) = await s.inbox(ADMIN)
        assert (await s.decide(BOB, writer, "withdraw")).state == "withdrawn"
        assert (await s.decide(ADMIN, other, "agree")).state == "withdrawn"
    assert not await lab.listed(CAROL)


async def revoke(lab):
    async with lab.sf() as db, db.begin():
        await db.get(AgentInstanceRow, lab.agent.id, with_for_update=True)
        await db.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == "dave"))


async def test_invalidations(lab):
    s = lab.service
    original = lab.body["entries"]
    for changed in ([dict(original[0], revision="r4"), *original[1:]], [dict(original[0], key="new"), *original[1:]], [*original, dict(original[2], key="4")], [*original[:2], dict(original[2], text="edited")]):
        a, b = await waiting(lab)
        await lab.publish(entries=changed)
        assert (await s.decide(BOB, b, "agree")).state == "obsolete"
        await lab.publish(entries=original)
        assert (await s.status(ALICE, a)).state == "obsolete"
    a, b = await waiting(lab)
    await lab.publish(context=["lookup"])
    await lab.publish(context=["display"])
    assert (await s.status(ALICE, a)).state == "obsolete"
    a, b = await waiting(lab)
    await revoke(lab)
    await share(lab.agents, lab.agent, DAVE)
    assert (await s.status(ALICE, a)).state == "obsolete"
    a, b = await waiting(lab)
    async with lab.sf() as db, db.begin():
        (await db.get(UserRow, "bob")).disabled = True
    assert (await s.status(ALICE, a)).state == "obsolete"
    async with lab.sf() as db, db.begin():
        (await db.get(UserRow, "bob")).disabled = False
    a, b = await waiting(lab)
    async with lab.sf() as db, db.begin():
        await db.execute(delete(proof))
    assert (await s.decide(BOB, b, "agree")).state == "obsolete"
    assert await current(lab, lab.chat) == {"alice", "bob"}


async def test_atomic_and_late(lab, monkeypatch):
    s = lab.service
    a, b = await waiting(lab)
    normal = conversation_people.admit_person

    async def fail(db, *args, **kwargs):
        await normal(db, *args, **kwargs)
        await db.flush()
        assert await current(lab, lab.chat) == {"alice", "bob"}
        raise RuntimeError("write interrupted")

    monkeypatch.setattr(conversation_people, "admit_person", fail)
    with pytest.raises(RuntimeError):
        await s.decide(BOB, b, "agree")
    assert (await lab.restart().status(ALICE, a)).missing == ("bob@example.com",)
    assert await current(lab, lab.chat) == {"alice", "bob"}

    async def late(db, *args, **kwargs):
        await normal(db, *args, **kwargs)
        lab.now += 259200

    monkeypatch.setattr(conversation_people, "admit_person", late)
    expired = await s.decide(BOB, b, "agree")
    assert expired.state == "expired"
    assert await current(lab, lab.chat) == {"alice", "bob"}
    lab.now = expired.deadline + consent.RETENTION
    assert await s.cleanup() == 1


async def test_lifetime_and_rollback(lab, caplog):
    s = lab.service
    for value in (None, 0, True, "6", 2**56):
        draft = await start_review(s, ALICE, lab.chat, ["dave"])
        lab.config["action_review_wait_seconds"] = value
        with pytest.raises(ValueError):
            await s.decide(ALICE, draft.handle, "submit")
        assert (await s.status(ALICE, draft.handle)).state == "draft"
    lab.config.clear()
    a, b = await waiting(lab)
    async with lab.sf() as db, db.begin():
        for table in consent.schema.tables.values():
            stored = str((await db.execute(select(table))).all())
            assert not any(v in stored for v in ("plans.csv", "restricted", "@example.com", "planting"))
        await consent.forget_account(db, "bob")
        await db.execute(delete(UserRow).where(UserRow.id == "bob"))
    async with lab.sf() as db, db.begin():
        db.add(UserRow(id="bob", email="fresh@example.org"))
    assert (await s.decide(BOB, b, "agree")).state == "unknown"
    assert (await s.status(ALICE, a)).state == "unknown"
    with pytest.raises(consent.Unavailable):
        await start_review(s, ALICE, lab.chat, ["carol"])
    assert all(marker not in caplog.text for marker in ("plans.csv", "restricted reply", a, b))


async def test_cleanup_and_recreation(lab, caplog):
    s = lab.service
    a, b = await waiting(lab)
    lab.now += 259200 + consent.RETENTION
    assert await s.cleanup() == 1
    assert (await lab.restart().decide(ALICE, a, "submit")).state == "unknown"
    a, b = await waiting(lab)
    async with lab.sf() as db, db.begin():
        await db.delete(await db.get(ThreadMetaRow, lab.chat))
    async with lab.sf() as db, db.begin():
        db.add(ThreadMetaRow(thread_id=lab.chat, incarnation=uuid4().hex))
    assert (await lab.restart().decide(BOB, b, "agree")).state == "unknown"
    async with lab.sf.kw["bind"].begin() as conn:
        await conn.run_sync(consent.schema.drop_all)
    assert (await lab.add(ALICE, lab.chat, CAROL)).status_code == 201
    assert all(marker not in caplog.text for marker in ("plans.csv", "restricted reply", a, b))


@pytest.mark.parametrize("rival", ["agree", "withdraw", "addition", "access", "edit", "file"])
async def test_competing_at_the_last_insert(lab, monkeypatch, rival):
    a, b = await waiting(lab)
    service = lab.restart()
    entered, release = asyncio.Event(), asyncio.Event()
    normal = conversation_people.admit_person

    async def pause(db, *args, **kwargs):
        result = await normal(db, *args, **kwargs)
        await db.flush()
        if not entered.is_set():
            entered.set()
            await asyncio.wait_for(release.wait(), 15)
        return result

    monkeypatch.setattr(conversation_people, "admit_person", pause)
    first = asyncio.create_task(lab.service.decide(BOB, b, "agree"))
    await asyncio.wait_for(entered.wait(), 15)
    if rival == "agree":
        other = service.decide(BOB, b, "agree")
    elif rival == "withdraw":
        other = service.decide(ALICE, a, "withdraw")
    elif rival == "addition":
        other = conversation_people.add(lab.authority, actor=ALICE, thread_id=lab.chat, instance_id=lab.agent.id, person_id="carol")
    elif rival == "access":
        other = revoke(lab)
    else:
        lab.body["entries"][0 if rival == "file" else 1]["revision"] = "replacement"
        other = lab.publish()
    second = asyncio.create_task(other)
    try:
        assert await current(lab, lab.chat) == {"alice", "bob"}
        assert not second.done()
    finally:
        release.set()
    assert (await first).state == "completed"
    if rival == "addition":
        with pytest.raises(conversation_people.PeopleRefusal):
            await second
    elif rival in ("agree", "withdraw"):
        assert (await second).state == "completed"
    else:
        await second
    assert await current(lab, lab.chat) == {"alice", "bob", "carol", "dave"}
    assert await lab.authority.allowed(actor=DAVE, thread_id=lab.chat) == (rival != "access")
    assert (await service.status(ALICE, a)).state == "completed"


@pytest.mark.parametrize("change", ["access", "history", "file", "work", "newcomer"])
async def test_change_wins(lab, change):
    a, b = await waiting(lab)
    async with lab.sf() as db, db.begin():
        await lab.agents._reserve_writer(db)
        await db.get(ThreadMetaRow, lab.chat, with_for_update=True)
        if change == "access":
            await db.get(AgentInstanceRow, lab.agent.id, with_for_update=True)
            await db.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == "dave"))
        elif change == "newcomer":
            person = await conversation_people.check_person(lab.authority, db, lab.chat, lab.agent.id, "administrator")
            await conversation_people.admit_person(db, person, ALICE, sql_history=True)
        else:
            if change == "work":
                lab.body["outstanding"] = ["old-context"]
            else:
                lab.body["entries"][0 if change == "file" else 1]["revision"] = "v2"
            await db.execute(update(proof).values(body=lab.body, version=2))
        task = asyncio.create_task(lab.restart().decide(BOB, b, "agree"))
        await asyncio.sleep(0)
        assert not task.done()
    assert (await task).state == "obsolete"
    assert await current(lab, lab.chat) == ({"alice", "bob", "administrator"} if change == "newcomer" else {"alice", "bob"})
    assert (await lab.service.status(ALICE, a)).history == ()


async def test_two_reviews_one_winner(lab):
    first, b = await waiting(lab)
    s = lab.restart()
    draft = await start_review(s, ALICE, lab.chat, ["administrator"])
    second = await s.decide(ALICE, draft.handle, "submit")
    (other,) = set(await s.inbox(BOB)) - {b}
    results = await asyncio.gather(s.decide(BOB, b, "agree"), lab.service.decide(BOB, other, "agree"))
    assert {item.state for item in results} == {"completed", "obsolete"}
    winner = await s.status(ALICE, first)
    loser = await s.status(ALICE, second.handle)
    assert winner.state != loser.state
    expected = {"alice", "bob", "carol", "dave"} if winner.state == "completed" else {"alice", "bob", "administrator"}
    assert await current(lab, lab.chat) == expected


async def test_withdrawal_wins(lab, monkeypatch):
    a, b = await waiting(lab)
    entered, release = asyncio.Event(), asyncio.Event()
    normal = lab.service._act

    async def pause(*args):
        await normal(*args)
        entered.set()
        await asyncio.wait_for(release.wait(), 15)

    monkeypatch.setattr(lab.service, "_act", pause)
    first = asyncio.create_task(lab.service.decide(ALICE, a, "withdraw"))
    await asyncio.wait_for(entered.wait(), 15)
    second = asyncio.create_task(lab.restart().decide(BOB, b, "agree"))
    await asyncio.sleep(0)
    release.set()
    assert (await first).state == (await second).state == "withdrawn"
    assert await current(lab, lab.chat) == {"alice", "bob"}


async def test_no_registration_or_hidden_details(lab):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    assert not set(consent.schema.tables).intersection(Base.metadata.tables)
    for folder in (root / "app", root / "packages" / "harness" / "deerflow"):
        assert not any("conversation_consent" in file.read_text(encoding="utf-8") for file in folder.rglob("*.py") if file.stem != "conversation_consent")
    s = lab.service
    await lab.publish(directory={"alice": {"bob": None}})
    draft = await start_review(s, ALICE, lab.chat, ["carol"])
    view = await s.decide(ALICE, draft.handle, "submit")
    assert view.missing == () and view.opens == ("messages", "replies", "files")
    assert (await s.status(CAROL, draft.handle)).state == "unknown"
    assert not await lab.listed(CAROL)
    assert await lab.app.state.run_event_store.list_messages(lab.chat) == []
    assert not any("consent" in route.path for route in lab.app.routes if "participants" in route.path)
    assert (await s.decide(ALICE, draft.handle, "submit")).state == "waiting"
    lab.config["action_review_wait_seconds"] = None
    assert (await s.decide(ALICE, draft.handle, "submit")).deadline == view.deadline
    async with lab.sf() as db, db.begin():
        await db.execute(delete(UserRow).where(UserRow.id == "bob"))
    assert (await s.status(ALICE, draft.handle)).state == "unknown"


async def test_duration_only(lab):
    s = lab.service
    for duration in (10, 11):
        lab.config["action_review_wait_seconds"] = duration
        a, b = await waiting(lab)
        lab.now += 10
        state = (await lab.restart().decide(BOB, b, "agree")).state
        assert state == ("expired" if duration == 10 else "completed")
        assert (await s.status(ALICE, a)).state == state
        assert await lab.authority.allowed(actor=CAROL, thread_id=lab.chat) == (duration == 11)
