"""The service questions table: its migration, one answer per question, erasure when a question ends, and removal."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_migration_0059_synths import template as template  # noqa: F401 -- fixture

from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_questions import ServiceQuestionClaim, ServiceQuestionRepository, claim_in_admission
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.manager import ConflictError

FORM = {"key": "approval", "field": "decision", "title": "t", "message": "m", "choices": [{"value": "ALLOW_THIS_TIME", "label": "Just this time", "kind": "once"}]}


def test_0073_adds_the_questions_table_after_0072_and_downgrade_drops_it(template):  # noqa: F811
    db = template.blank()
    db.upgrade("0072_model_choices")
    before = db.contents()

    db.upgrade("0073_service_questions")
    assert db.rows("service_questions") == []
    db.write(
        "INSERT INTO service_questions (id, thread_id, run_id, requester_id, origin, server, scope, vendor, tool, remote_tool, tool_call_id, arguments, form, round, state, created_at, connection_binding) "
        "VALUES ('q', 't', 'r', 'u', 'web', 's', 'address', 'v', 'x', 'y', 'c', '{}', '{}', 1, 'open', CURRENT_TIMESTAMP, 'binding')"
    )
    assert len(db.rows("service_questions")) == 1

    db.downgrade("0072_model_choices")
    assert db.contents() == before


@pytest_asyncio.fixture
async def questions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'questions.db'}")
    async with engine.begin() as connection:
        for row in (ServiceQuestionRow, ThreadMetaRow, RunRow):
            await connection.run_sync(row.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        session.add(ThreadMetaRow(thread_id="chat", incarnation="incarnation-1"))
    repository = ServiceQuestionRepository(sessions)
    repository.sessions = sessions
    yield repository
    await engine.dispose()


async def _open(questions, requester="ana", thread="chat"):
    return await questions.create(
        thread_id=thread,
        run_id="run-1",
        requester_id=requester,
        origin="web",
        server="records",
        connection_binding="binding",
        service_id=None,
        scope="address",
        vendor="records",
        tool="records_send",
        remote_tool="send",
        tool_call_id="call-1",
        arguments={"to": "x"},
        request_state="opaque",
        form=FORM,
        round=1,
    )


async def _claim(questions, question_id, run_id, requester="ana", status="running"):
    async with questions.sessions.begin() as session:
        session.add(RunRow(run_id=run_id, thread_id="chat-" + run_id, status=status))
        await claim_in_admission(session, ServiceQuestionClaim(question_id, "chat", requester, "ALLOW_THIS_TIME", "Just this time", "once"), run_id)


@pytest.mark.asyncio
async def test_only_one_answer_claims_a_question(questions):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    with pytest.raises(ConflictError):
        await _claim(questions, question_id, "run-3")
    with pytest.raises(ConflictError):
        await _claim(questions, await _open(questions), "run-4", requester="ben")
    assert (await questions.claimed_by("run-2"))["id"] == question_id
    assert await questions.claimed_by("run-3") is None


@pytest.mark.asyncio
async def test_a_refused_claim_rolls_back_with_the_run(questions):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    with pytest.raises(ConflictError):
        await _claim(questions, question_id, "run-3")
    async with questions.sessions() as session:
        assert await session.get(RunRow, "run-3") is None, "the run insert and the claim commit together"


@pytest.mark.asyncio
async def test_a_question_left_sending_by_an_ended_run_is_open_again_and_not_while_it_runs(questions):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    await questions.reopen_if_stale(question_id)
    assert (await questions.get(question_id))["state"] == "sending"
    async with questions.sessions.begin() as session:
        (await session.get(RunRow, "run-2")).status = "interrupted"
    await questions.reopen_if_stale(question_id)
    row = await questions.get(question_id)
    assert (row["state"], row["claim_run_id"], row["choice"], row["request_state"]) == ("open", None, None, "opaque")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["answered", "expired", "not_done"])
async def test_an_ended_question_keeps_no_service_text_or_state(questions, state):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    assert await questions.finish(question_id, "run-2", state)
    row = await questions.get(question_id)
    assert (row["state"], row["form"], row["request_state"]) == (state, None, None)
    assert not await questions.finish(question_id, "run-2", "answered"), "only once"


@pytest.mark.asyncio
async def test_writing_on_closes_only_the_writers_open_questions(questions):
    mine, theirs, other_thread = await _open(questions), await _open(questions, requester="ben"), await _open(questions, thread="elsewhere")
    assert await questions.close_unanswered("chat", "ana") == 1
    assert [(await questions.get(question))["state"] for question in (mine, theirs, other_thread)] == ["not_answered", "open", "open"]
    assert (await questions.get(mine))["form"] is None


async def _ended(questions, run_id):
    async with questions.sessions.begin() as session:
        (await session.get(RunRow, run_id)).status = "interrupted"


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["no reply", "run gone and the card read", "run gone"])
async def test_writing_on_after_an_answer_that_may_have_arrived_ends_as_unknown(questions, how):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    if how == "no reply":
        await questions.release(question_id, "run-2", sent=True)
    else:
        await _ended(questions, "run-2")
        if how == "run gone and the card read":
            await questions.reopen_if_stale(question_id)
    if how != "run gone":
        # The question is open, so the download names no time of an answer.
        [mine] = await questions.for_requester("ana")
        assert (mine["state"], mine["answered_at"]) == ("open", None)
        # A later attempt that never left does not make the first one undone.
        await _claim(questions, question_id, "run-3")
        await questions.release(question_id, "run-3", sent=False)
    assert await questions.close_unanswered("chat", "ana") == 1
    row = await questions.get(question_id)
    assert (row["state"], row["form"], row["request_state"]) == ("unknown", None, None) and row["answered_at"]


@pytest.mark.asyncio
async def test_writing_on_after_an_answer_that_never_left_ends_as_not_answered(questions):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    await questions.release(question_id, "run-2", sent=False)
    assert await questions.close_unanswered("chat", "ana") == 1
    assert (await questions.get(question_id))["state"] == "not_answered"


@pytest.mark.asyncio
async def test_writing_on_leaves_an_answer_whose_run_is_active(questions):
    question_id = await _open(questions)
    await _claim(questions, question_id, "run-2")
    assert await questions.close_unanswered("chat", "ana") == 0
    assert (await questions.get(question_id))["state"] == "sending"


@pytest.mark.asyncio
async def test_rows_record_the_incarnation_and_are_deleted_by_thread(questions):
    question_id = await _open(questions)
    assert (await questions.get(question_id))["incarnation"] == "incarnation-1"
    await questions.delete_by_thread("chat")
    assert await questions.get(question_id) is None


@pytest.mark.asyncio
async def test_the_persons_download_has_their_questions_without_the_services_state(questions):
    await _open(questions)
    await _open(questions, requester="ben")
    [mine] = await questions.for_requester("ana")
    assert mine["requester_id"] == "ana" and "request_state" not in mine and mine["form"] == FORM
    assert "connection_binding" not in mine
