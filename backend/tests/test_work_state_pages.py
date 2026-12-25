"""Work lists by state, including changes between page reads."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB
from test_agent_instances import instances as instances
from test_agent_instances import request_app, set_access
from test_agent_work_records import command, delegate, submit_fixture
from test_agent_work_records import work as work

from app.gateway.routers.agent_work import router
from deerflow.persistence.agent_instances.work import AgentWorkRow

pytestmark = pytest.mark.asyncio


async def seed(work, unfinished=40, finished=160):
    service, instance, sf = work
    first = await delegate(service, instance)
    now = datetime.now(UTC) - timedelta(days=1)
    ids = [first["id"]]
    async with sf.begin() as session:
        row = await session.get(AgentWorkRow, first["id"])
        row.created_at = now
        template = {col.name: getattr(row, col.name) for col in row.__table__.columns}
        for index in range(1, unfinished + finished):
            ids.append(uuid4().hex)
            clone = AgentWorkRow(**{**template, "id": ids[-1], "created_at": now + timedelta(seconds=index)})
            if index >= unfinished:
                clone.status = "cancelled"
                clone.review_state = "none"
                clone.updated_at = now + timedelta(hours=12, seconds=(index // 2))
            session.add(clone)
    return ids[:unfinished][::-1], sorted(ids[unfinished:], key=lambda key: (ids.index(key) // 2, key), reverse=True)


def client_for(work, monkeypatch, **kwargs):
    monkeypatch.setattr("app.gateway.routers.agent_instances.get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(replicas=3)))
    app = request_app(work[0].agents, **kwargs)
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def ids(page):
    return [row["id"] for row in page["work"]]


async def test_a_page_ends_before_finished_work_that_somebody_worked_on(work):
    service, instance, sf = work
    made = [await delegate(service, instance), await delegate(service, instance)]
    for one in made:
        outcome_id = await submit_fixture(sf, one)
        accept = command(one, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
        await service.command(actor=ALICE, instance_id=instance.id, work_id=one["id"], request=accept)
    first = await service.list_state(actor=ALICE, instance_id=instance.id, state="finished", limit=1)
    second = await service.list_state(actor=ALICE, instance_id=instance.id, state="finished", limit=1, cursor=first["next_cursor"])
    assert sorted(ids(first) + ids(second)) == sorted(one["id"] for one in made) and second["next_cursor"] is None


async def test_complete_lists_and_offset_compatibility(work, monkeypatch):
    opened, done = await seed(work)
    service, instance, _ = work
    path = f"/api/agent-instances/{instance.id}/work"
    async with client_for(work, monkeypatch) as client:
        legacy = (await client.get(path)).json()
        assert legacy["work"] == await service.list(actor=ALICE, instance_id=instance.id)
        assert len(ids(legacy)) == 50
        page = (await client.get(path, params={"state": "unfinished"})).json()
        assert ids(page) == opened
        assert page["next_cursor"] is None
        assert {key: page[key] for key in legacy if key != "work"} == {key: value for key, value in legacy.items() if key != "work"}
        assert len(ids((await client.get(path, params={"state": "finished"})).json())) == 50
        for limit in [0, 101]:
            assert (await client.get(path, params={"state": "unfinished", "limit": limit})).status_code == 422
        assert (await client.get(path, params={"state": "unknown"})).status_code == 422
    for size in [5, 17]:
        seen = []
        cursor = None
        while True:
            page = await service.list_state(actor=ALICE, instance_id=instance.id, state="finished", limit=20 if len(seen) >= 25 else size, cursor=cursor)
            assert page["total"] == 160
            seen.extend(ids(page))
            cursor = page["next_cursor"]
            assert bool(cursor) == (len(seen) < 160)
            if not cursor:
                break
        assert seen == done


async def test_membership_changes_between_pages(work):
    service, instance, sf = work
    opened, done = await seed(work, 120)

    async def read(state, cursor=None):
        return await service.list_state(actor=ALICE, instance_id=instance.id, state=state, limit=100 if state == "unfinished" else 5, cursor=cursor)

    current = await read("unfinished")
    history = await read("finished")
    assert ids(current) == opened[:100]
    assert ids(history) == done[:5]
    record = await service.get(actor=ALICE, instance_id=instance.id, work_id=opened[-1])
    outcome = await submit_fixture(sf, record)
    await service.command(actor=ALICE, instance_id=instance.id, work_id=record["id"], request=command(record, "accept", outcome_id=outcome, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True))
    assert ids(await read("unfinished", current["next_cursor"])) == opened[100:-1]
    fresh = await read("finished")
    assert fresh["total"] == 161 and ids(fresh)[0] == opened[-1]
    assert ids(await read("finished", history["next_cursor"])) == done[5:10]
    async with sf.begin() as session:
        for key in (done[1], done[6]):
            row = await session.get(AgentWorkRow, key)
            row.status = (await session.get(AgentWorkRow, opened[0])).status
    assert ids(await read("finished", history["next_cursor"])) == [done[5], *done[7:11]]


@pytest.mark.parametrize("state", ["finished", "unfinished"])
async def test_access_rechecked_before_using_bound_cursor(work, monkeypatch, state):
    _, instance, sf = work
    await seed(work, 4, 4)
    path = f"/api/agent-instances/{instance.id}/work"
    params = {"state": state, "limit": 2}
    async with client_for(work, monkeypatch) as owner, client_for(work, monkeypatch, actor=BOB) as shared, client_for(work, monkeypatch, permissions=()) as denied:
        first = (await owner.get(path, params=params)).json()
        other = (await shared.get(path, params=params)).json()
        assert ids(first) == ids(other)
        cursor = first["next_cursor"]
        assert (await denied.get(path, params=params)).status_code == 403
        assert (await shared.get(path, params=dict(params, cursor=cursor))).status_code == 422
        assert (await owner.get(path, params=dict(params, cursor=cursor + "x"))).status_code == 422
        assert (await owner.get(path, params={"state": "unfinished" if state == "finished" else "finished", "cursor": cursor})).status_code == 422
        await set_access(sf, instance.id, BOB, None)
        absent = await shared.get(f"/api/agent-instances/{uuid4().hex}/work")
        for extra in [{}, {"cursor": other["next_cursor"]}]:
            lost = await shared.get(path, params=params | extra)
            assert lost.status_code == absent.status_code == 404
            assert lost.json() == absent.json()


async def test_live_question_facts_and_last_action_are_shared_without_responses(work):
    from _storage_spaces_test_support import operation
    from test_work_human_input import reply

    from deerflow.agent_instances.human_input import HumanInput
    from deerflow.agent_instances.human_input_contract import CreateRequest

    service, instance, sf = work
    human = HumanInput(service)
    expected = {}
    for step in ("question", "cannot_provide", "answered", "decision", "decide", "edit"):
        row = await delegate(service, instance)
        purpose = "decision" if step in ("decision", "decide") else "information"
        req = await human.create(
            actor=ALICE,
            instance_id=instance.id,
            work_id=row["id"],
            request=CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose=purpose, question="Which colour?", reason="Printing", expected_response="A colour"),
        )
        if step in ("cannot_provide", "answered", "decide"):
            response = await human.respond(actor=ALICE, request_id=req["id"], request=reply(req, disposition="cannot_provide" if step == "cannot_provide" else "supplied"))
        if step in ("decide", "edit"):
            current = await service.get(actor=ALICE, instance_id=instance.id, work_id=row["id"])
            if step == "decide":
                basis = dict(id=req["id"], revision=response["revision"], request_revision=response["request_revision"], response_ids=[response["receipt"]["response_id"]])
                action = command(current, "decide", blocker_id=req["basis_id"], blocker_revision=req["basis_revision"], note="Green", request_basis=basis)
            else:
                action = command(current, "edit", objective="Print")
            await service.command(actor=ALICE, instance_id=instance.id, work_id=row["id"], request=action)
        expected[step] = row["id"]
    for actor in (ALICE, BOB):
        records = {r["id"]: r for r in (await service.list_state(actor=actor, instance_id=instance.id, state="unfinished"))["work"]}
        for step, key in expected.items():
            row = records[key]
            if step in ("decide", "edit"):
                assert row["last_action"] == step
                continue
            info = row["question"]
            assert set(info) == {"purpose", "asked_at", "answered_at"}
            assert info["purpose"] == ("decision" if step == "decision" else "information")
            assert info["asked_at"]
            assert bool(info["answered_at"]) == (step == "answered")


async def test_attempt_projection_and_withdrawal_while_closing(work):
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
    from deerflow.persistence.run.model import RunRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    service, instance, sf = work
    async with sf.kw["bind"].begin() as conn:
        await conn.run_sync(RunRow.__table__.create, checkfirst=True)
        await conn.run_sync(ThreadMetaRow.__table__.create, checkfirst=True)
    started = datetime.now(UTC) - timedelta(minutes=3)
    attempts = {}
    for status in ("starting", "running", "stopping", "uncertain", "cancelled", "failed", "succeeded", "closing"):
        row = await delegate(service, instance)
        if status == "closing":
            await service.command(actor=ALICE, instance_id=instance.id, work_id=row["id"], request=command(row, "cancel"))
        async with sf.begin() as session:
            attempt = AgentWorkAttemptRow(
                id=uuid4().hex,
                work_id=row["id"],
                activation_id=uuid4().hex,
                requester_id="alice",
                assignment_revision=1,
                instance_generation=1,
                definition_revision=row["definition_revision"],
                status="stopping" if status == "closing" else status,
                request={},
                created_at=started,
            )
            if status in ("failed", "cancelled", "succeeded"):
                attempt.settled_at = datetime.now(UTC)
            if status == "failed":
                attempt.run_id = uuid4().hex
                attempt.thread_id = uuid4().hex
                session.add(RunRow(run_id=attempt.run_id, thread_id=attempt.thread_id, status="error", stop_reason="busy"))
            attempts[status] = (row["id"], attempt.id)
            session.add(attempt)
    for actor in (ALICE, BOB):
        records = {r["id"]: r for r in (await service.list_state(actor=actor, instance_id=instance.id, state="unfinished"))["work"]}
        assert len(records) == 8
        for status, (key, _) in attempts.items():
            attempt = records[key]["attempt"]
            assert attempt["started_at"] == started.isoformat()
            assert attempt["did_not_start"] == (status == "failed")
            assert attempt["thread_id"] is None
            assert attempt["status"] == ("stopping" if status == "closing" else status)
    key, attempt_id = attempts["closing"]
    withdrawn = records[key]["withdrawn_at"]
    assert withdrawn
    async with sf.begin() as session:
        attempt = await session.get(AgentWorkAttemptRow, attempt_id)
        attempt.status = "cancelled"
        attempt.settled_at = datetime.now(UTC)
        (await session.get(AgentWorkRow, key)).updated_at = attempt.settled_at
    assert key not in ids(await service.list_state(actor=ALICE, instance_id=instance.id, state="unfinished"))
    done = await service.list_state(actor=ALICE, instance_id=instance.id, state="finished")
    assert ids(done) == [key]
    assert done["work"][0]["withdrawn_at"] == withdrawn


async def test_terminal_reports_changes_brief_and_reopening(work):
    from test_agent_instances import definition

    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow

    service, instance, sf = work
    examples = {}
    for kind in ("review", "reported", "changes_requested", "accepted", "reopen", "withdrawn", "brief"):
        record = await delegate(service, instance)
        examples[kind] = record["id"]

        async def apply(current, action, **fields):
            return await service.command(actor=ALICE, instance_id=instance.id, work_id=current["id"], request=command(current, action, **fields))

        if kind == "brief":
            continue
        if kind in ("reopen", "withdrawn"):
            closed = await apply(record, "cancel")
            if kind == "reopen":
                await apply(closed, "reopen", note="Continue")
            continue
        outcome = await submit_fixture(sf, record)
        async with sf.begin() as session:
            row = await session.get(AgentWorkRow, record["id"])
            attempt = await session.get(AgentWorkAttemptRow, row.outcome["attempt_id"])
            attempt.settled_at = datetime.now(UTC)
            if kind == "reported":
                row.status, row.review_state, row.review_required = "completed", "reported", False
        if kind == "accepted":
            await apply(record, "accept", outcome_id=outcome, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
        if kind == "changes_requested":
            await apply(record, "changes_requested", note="Expand coverage")
    new = definition()
    async with sf.begin() as session:
        session.add(AgentDefinitionRevisionRow(revision=new.revision, owner_id=new.owner_id, config=new.config, soul=new.soul))
        await session.flush()
        (await session.get(AgentInstanceRow, instance.id)).definition_revision = new.revision
    for actor in (ALICE, BOB):
        active, done = ({r["id"]: r for r in page["work"]} for page in [await service.list_state(actor=actor, instance_id=instance.id, state=state) for state in ("unfinished", "finished")])
        assert set(active) == {examples[k] for k in ("changes_requested", "reopen", "review", "brief")}
        assert set(done) == {examples[k] for k in ("reported", "accepted", "withdrawn")}
        assert active[examples["brief"]]["needs_mandate_reconciliation"]
        assert active[examples["review"]]["attempt"]["settled_at"]
        for kind in ("reopen", "changes_requested"):
            assert active[examples[kind]]["last_action"] == kind
        assert done[examples["withdrawn"]]["withdrawn_at"]
        assert done[examples["accepted"]]["review"]["accepted_at"]
        assert done[examples["reported"]]["attempt"]["settled_at"]


async def test_other_instance_cannot_reuse_position_and_unavailable_files_stay_hidden(work):
    from test_agent_instances import create

    from deerflow.agent_instances.work_contract import WorkSource
    from deerflow.agent_instances.work_states import InvalidPosition
    from deerflow.persistence.spaces.model import SpaceRow

    service, instance, sf = work
    another = await create(service.agents, name="Reviewer")
    await delegate(service, instance)
    await delegate(service, instance, sources=[WorkSource(space_id=instance.home_id, path="library/records.csv")])
    async with sf.begin() as session:
        (await session.get(SpaceRow, instance.home_id)).status = "deleted"
    for actor in (ALICE, BOB):
        page = await service.list_state(actor=actor, instance_id=instance.id, state="unfinished", limit=1)
        assert page["work"][0]["sources"] == [{"kind": "unavailable", "current_contents": "not_checked"}]
        if actor == ALICE:
            with pytest.raises(InvalidPosition):
                await service.list_state(actor=actor, instance_id=another.id, state="unfinished", cursor=page["next_cursor"])
