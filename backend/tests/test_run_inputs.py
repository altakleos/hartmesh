"""Run inputs are durable, owner-scoped and cannot race terminal admission."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_run_producer_fencing import producer_db as producer_db

from deerflow.persistence.base import Base
from deerflow.persistence.run.model import CompletedRunSnapshotRow, RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime.runs.inputs import InputCancelled, InputConflict, RunInputs
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore

USER_ID = "00000000-0000-0000-0000-000000000001"
_RUN_TABLES = (RunRow.metadata.tables["users"], RunRow.__table__, RunChangeClockRow.__table__, CompletedRunSnapshotRow.__table__)


@pytest.mark.asyncio
async def test_active_input_run_orders_legacy_rows_without_the_active_run_index(tmp_path):

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy-inputs.db'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=_RUN_TABLES)
            # Healthy databases forbid multiple active Runs. Exercise only
            # the fallback ordering for a legacy DB without that constraint.
            await conn.execute(sa.text("DROP INDEX uq_runs_thread_active"))
            for run_id, day in [("old", 1), ("new-a", 2), ("new-z", 2)]:
                await conn.execute(RunRow.__table__.insert().values(run_id=run_id, thread_id="thread", user_id=USER_ID, status="running", created_at=datetime(2026, 1, day, tzinfo=UTC), run_inputs_json={"closed": False, "items": []}))
        store = RunRepository(async_sessionmaker(engine, expire_on_commit=False))
        assert await store.active_input_run("thread", user_id=USER_ID) == "new-z"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_input_migration_preserves_existing_runs_on_upgrade_and_rollback(tmp_path):
    from deerflow.persistence import bootstrap

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    config = bootstrap._get_alembic_config(engine)
    previous = "0048_extension_execution_leases"
    try:
        await asyncio.to_thread(bootstrap._upgrade, config, previous)
        # The initial create_all uses today's ORM. Represent an actual old DB.
        async with engine.begin() as conn:
            columns = await conn.run_sync(lambda c: {x["name"] for x in sa.inspect(c).get_columns("runs")})
            if "run_inputs_json" in columns:
                await conn.execute(sa.text("ALTER TABLE runs DROP COLUMN run_inputs_json"))
            await conn.execute(RunRow.__table__.insert().values(run_id="old-run", thread_id="old-thread", status="success"))
        await asyncio.to_thread(command.upgrade, config, "0049_run_inputs")
        async with engine.connect() as conn:
            row = (await conn.execute(sa.text("SELECT status, run_inputs_json FROM runs WHERE run_id='old-run'"))).one()
            assert row == ("success", None)
        await asyncio.to_thread(command.downgrade, config, previous)
        async with engine.connect() as conn:
            assert await conn.scalar(sa.text("SELECT status FROM runs WHERE run_id='old-run'")) == "success"
            assert "run_inputs_json" not in await conn.run_sync(lambda c: {x["name"] for x in sa.inspect(c).get_columns("runs")})
        await asyncio.to_thread(command.upgrade, config, "0049_run_inputs")
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(params=["memory", "sqlite"])
async def input_store(request, tmp_path):
    engine = None
    if request.param == "memory":
        store = MemoryRunStore()
    else:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=_RUN_TABLES)
        store = RunRepository(async_sessionmaker(engine, expire_on_commit=False))
    await store.put("run", thread_id="thread", user_id=USER_ID, status="running", owner_worker_id="worker", lease_expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat())
    yield store
    if engine is not None:
        await engine.dispose()


@pytest.mark.asyncio
async def test_queue_only_synth_rejects_steer_and_package_inputs(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.reopen(queue_only=True)
    for mode, source in [("steer", "user"), ("queue", "extension")]:
        with pytest.raises(InputConflict):
            await inputs.submit("q", "follow up", mode, source=source)
    accepted = await inputs.submit("q", "follow up", "queue")
    assert accepted["status"] == "pending"


@pytest.mark.asyncio
async def test_queued_attachment_identity_survives_new_staging_and_restart(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    stage = {"id": "first", "files": [{"filename": "report.csv", "size": 4, "sha256": "a" * 64}]}
    with pytest.raises(InputConflict):
        await inputs.submit("q", "", "queue", attachment_stage=stage)
    await inputs.reopen()
    first = await inputs.submit("q", "", "queue", attachment_stage=stage)
    reconnected = RunInputs(input_store, "run", USER_ID)
    assert await reconnected.submit("q", "", "queue", attachment_stage={**stage, "id": "another"}) == first
    with pytest.raises(InputConflict):
        await reconnected.submit("q", "", "queue", attachment_stage={"id": "different", "files": [{**stage["files"][0], "sha256": "b" * 64}]})
    assert len((await reconnected.read())["items"]) == 1


@pytest.mark.asyncio
async def test_inputs_preserve_mode_and_retries_without_overwriting_history(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    queued = await inputs.submit("q", "Make a presentation", "queue")
    steered = await inputs.submit("s", "Include 2025", "steer")
    assert (await inputs.submit("q", "Make a presentation", "queue")) == queued
    with pytest.raises(InputConflict):
        await inputs.submit("q", "Make a presentation", "steer")
    await inputs.claim_steer([steered["id"]])
    await inputs.acknowledge([steered["id"]])
    await input_store.update_run_progress("run", message_count=3)
    state = await inputs.read()
    assert [(x["mode"], x["status"]) for x in state["items"]] == [("queue", "pending"), ("steer", "applied")]
    state["items"].clear()
    assert len((await inputs.read())["items"]) == 2


@pytest.mark.asyncio
async def test_input_admission_and_close_never_silently_drop_an_accepted_message(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("first", "Include the appendix", "steer")
    assert not await inputs.close()
    await inputs.claim_steer(["first"])
    await inputs.acknowledge(["first"])
    assert await inputs.close()
    with pytest.raises(InputConflict):
        await inputs.submit("late", "One more thing", "steer")
    assert (await inputs.read())["items"][0]["status"] == "applied"


@pytest.mark.asyncio
async def test_only_owner_closes_inline_steer_at_user_choice(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("waiting", "Use the later file", "steer")
    await inputs.submit("next", "Write a separate summary", "queue")
    with pytest.raises(InputConflict):
        await RunInputs(input_store, "run", USER_ID, "other-worker").close_at_user_choice()
    assert not (await inputs.read())["closed"]
    submitted, closed = await asyncio.gather(inputs.submit("racing", "A correction", "steer"), inputs.close_at_user_choice(), return_exceptions=True)
    state = await inputs.read()
    assert closed is None and state["closed"]
    statuses = {item["id"]: item["status"] for item in state["items"]}
    assert statuses["waiting"] == "not_applied" and statuses["next"] == "pending"
    if isinstance(submitted, InputConflict):
        assert "racing" not in statuses
    else:
        assert submitted["id"] == "racing" and statuses["racing"] == "not_applied"


@pytest.mark.asyncio
async def test_user_choice_keeps_the_steer_the_model_already_read(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    for request_id in ("read", "late"):
        await inputs.submit(request_id, "Use the later file", "steer")
    await inputs.claim_steer(["read"])
    await inputs.close_at_user_choice({"read"})
    assert {item["id"]: item["status"] for item in (await inputs.read())["items"]} == {"read": "applying", "late": "not_applied"}
    # The checkpoint that holds the text can still confirm it.
    await inputs.acknowledge(["read"])
    state = await inputs.read()
    assert state["closed"] and state["items"][0]["status"] == "applied"


@pytest.mark.asyncio
async def test_inputs_require_original_owner_and_live_worker(input_store):
    with pytest.raises(InputConflict):
        await RunInputs(input_store, "run", "bob", "worker").submit("x", "hello", "steer")
    with pytest.raises(InputConflict):
        await RunInputs(input_store, "run", USER_ID, "other-worker").acknowledge([])
    await input_store.update_status("run", "interrupted")
    with pytest.raises(InputConflict):
        await RunInputs(input_store, "run", USER_ID).submit("x", "hello", "steer")


@pytest.mark.asyncio
async def test_cancel_preserves_pending_inputs_for_explicit_recovery(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("q", "A queued message", "queue")
    await inputs.submit("s", "A correction", "steer")
    await input_store.update_status("run", "interrupted")
    await inputs.pause()
    state = await RunInputs(input_store, "run", USER_ID).read()
    assert state["closed"]
    assert [(x["text"], x["status"]) for x in state["items"]] == [("A queued message", "not_applied"), ("A correction", "not_applied")]


@pytest.mark.asyncio
async def test_concurrent_input_retries_are_applied_once(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await asyncio.gather(*(inputs.submit("same", "One correction", "steer") for _ in range(4)))
    assert len((await inputs.read())["items"]) == 1


@pytest.mark.asyncio
async def test_concurrent_distinct_inputs_are_all_stored(input_store):
    """Concurrent appends must not overwrite each other's ``run_inputs_json``.

    An append reads the row before it writes it, so the store has to serialize
    peers itself; without that, every concurrent append starts from the same
    state and the last commit wins.
    """
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await asyncio.gather(*(inputs.submit(f"i{n}", f"One correction {n}", "queue") for n in range(8)))
    assert sorted(item["id"] for item in (await inputs.read())["items"]) == [f"i{n}" for n in range(8)]


@pytest.mark.asyncio
async def test_input_append_does_not_take_the_run_change_clock(tmp_path):
    """An input append rewrites ``run_inputs_json`` and publishes no position.

    The clock is a single global row, so bumping it without writing the value
    onto the run row makes every queued or steering message contend for a row
    that no changed-run cursor can observe afterwards.
    """

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'clock.db'}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=_RUN_TABLES)
        store = RunRepository(async_sessionmaker(engine, expire_on_commit=False))
        await store.put("run", thread_id="thread", user_id=USER_ID, status="running")

        async def position():
            async with engine.connect() as connection:
                clock = await connection.scalar(sa.select(RunChangeClockRow.value).where(RunChangeClockRow.id == 1))
            return clock, (await store.get("run", user_id=USER_ID))["change_seq"]

        before = await position()
        queued = await RunInputs(store, "run", USER_ID).submit("q", "Make a presentation", "queue")
        assert queued["id"] == "q"
        assert await position() == before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_removed_steer_cannot_be_consumed_and_claimed_steer_cannot_be_removed(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("removed", "Do not execute", "steer")
    await inputs.cancel("removed")
    assert await inputs.claim_steer(["removed"]) == []
    await inputs.submit("claimed", "Apply this", "steer")
    await inputs.claim_steer(["claimed"])
    with pytest.raises(InputConflict):
        await inputs.cancel("claimed")
    await inputs.acknowledge(["claimed"])
    assert (await inputs.read())["items"][1]["status"] == "applied"


@pytest.mark.asyncio
async def test_dispatch_and_remove_serialize_and_recovery_retains_the_same_key(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("q", "Make a presentation", "queue")
    await input_store.update_status("run", "success")
    assert (await inputs.claim("q"))["status"] == "dispatching"
    with pytest.raises(InputConflict):
        await inputs.cancel("q")
    # An uncertain start can be reconciled with the original stable ID.
    assert (await inputs.claim("q", retry=True))["id"] == "q"
    await inputs.dispatched("q", "next-run")
    assert (await inputs.claim("q", retry=True))["run_id"] == "next-run"


@pytest.mark.asyncio
async def test_old_unresolved_file_receipt_remains_visible_among_completed_messages(producer_db, monkeypatch):
    from app.gateway import run_inputs

    store = producer_db.runs
    await store.put("old", thread_id="thread", user_id=USER_ID, status="running", owner_worker_id="worker")
    old = RunInputs(store, "old", USER_ID, "worker")
    await old.reopen()
    await old.submit("keep-me", "Review revision", "queue", attachment_stage={"id": "stage", "files": [{"filename": "revision.txt", "size": 3, "sha256": "a" * 64}]})
    await old.submit("hidden", "finished", "queue")
    settled = await old.cancel("hidden")
    await store.update_status("old", "error")

    def completed_history(state, row):
        state["closed"] = True
        state["items"] = [{**settled, "id": str(index)} for index in range(4)]

    for n in range(12):
        run_id = f"later-{n}"
        await store.put(run_id, thread_id="thread", user_id=USER_ID, status="success")
        await store.mutate_run_inputs(run_id, completed_history, user_id=USER_ID)
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value=USER_ID))
    monkeypatch.setattr(run_inputs, "_store", lambda _: store)
    result = (await run_inputs.list_thread_inputs("thread", SimpleNamespace()))["items"]
    assert len(result) == 32
    assert [(r["id"], r["status"]) for r in result if r["target_run_id"] == "old"] == [("keep-me", "not_applied")]
    await old.cancel("keep-me")
    assert all(r["target_run_id"] != "old" for r in (await run_inputs.list_thread_inputs("thread", SimpleNamespace()))["items"])


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [True, False])
async def test_restarted_gateway_reconciles_child_and_preserves_delivered_message(producer_db, recorded):  # noqa: F811
    from app.gateway.run_inputs import _recover_unpublished_input
    from deerflow.runtime.runs.inputs import QueuedDelivery

    input_store = producer_db.runs
    await input_store.put("run", thread_id="thread", user_id=USER_ID, status="running", owner_worker_id="worker")
    parent = RunInputs(input_store, "run", USER_ID, "worker")
    await parent.reopen()
    stage = {"id": "private-stage", "files": [{"filename": "revision.txt", "size": 3, "sha256": "a" * 64}]}
    await parent.submit("q", "", "queue", attachment_stage=stage)
    await input_store.update_status("run", "success")
    await parent.claim("q")
    await input_store.put("child", thread_id="thread", user_id=USER_ID, status="running", owner_worker_id="child-worker", kwargs={"queued_input_stage": "private-stage", "input": {}})
    await parent.begin_attachment_publication("q", "child", attempt=0)
    resolved = {"messages": [{"role": "user", "content": "", "additional_kwargs": {"files": [{"filename": "revision.txt", "path": "/mnt/user-data/uploads/revision.txt"}]}}]}
    # A reclaimed worker cannot commit a receipt or change the child's input.
    with pytest.raises(InputConflict):
        await parent.publication_succeeded("q", "child", attempt=0, delivery=QueuedDelivery("child", "lost-worker", resolved))
    assert (await input_store.get("child", user_id=USER_ID))["kwargs"]["input"] == {}
    assert not (await parent.read())["items"][0]["attachment_stage"].get("published")
    if recorded:
        await parent.publication_succeeded("q", "child", attempt=0, delivery=QueuedDelivery("child", "child-worker", resolved))

    # The replacement process has only the RunStore. The old child ended
    # before persisting its ordinary terminal response.
    await input_store.update_status("child", "error", stop_reason="orphan_recovered")
    recovered = RunInputs(input_store, "run", USER_ID)
    (entry,) = (await recovered.read())["items"]
    after = await _recover_unpublished_input(recovered, "thread", entry)
    if recorded:
        assert after["status"] == "applied" and after["run_id"] == "child"
        assert (await input_store.get("child", user_id=USER_ID))["kwargs"]["input"] == resolved
        assert (await recovered.claim("q", retry=True))["run_id"] == "child"
        with pytest.raises(InputConflict):
            await recovered.cancel("q")
    else:
        assert after["status"] == "not_applied" and after["attachment_attempt"] == 1
        assert "run_id" not in after
        assert (await recovered.claim("q", retry=True))["attachment_stage"]["id"] == "private-stage"


@pytest.mark.asyncio
async def test_attachment_publication_failure_ignores_a_late_dispatch_receipt(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.reopen()
    await inputs.submit("q", "Read this attachment", "queue", attachment_stage={"id": "a" * 32, "files": []})
    await input_store.update_status("run", "success")
    await inputs.claim("q")

    await inputs.publication_failed("q", "failed-run", attempt=0)
    await inputs.dispatched("q", "failed-run")
    item = (await inputs.read())["items"][0]
    assert item["status"] == "not_applied"
    assert "run_id" not in item
    with pytest.raises(InputConflict):
        await inputs.begin_attachment_publication("q", "failed-run", attempt=0)

    retry = await inputs.claim("q", retry=True)
    assert retry["attachment_attempt"] == 1
    await inputs.dispatched("q", "next-run", attempt=1)
    with pytest.raises(InputConflict):
        await inputs.publication_succeeded("q", "failed-run", attempt=0)
    await inputs.publication_failed("q", "failed-run", attempt=0)
    retry = await inputs.claim("q", retry=True)
    assert retry["run_id"] == "next-run"
    assert "published" not in retry["attachment_stage"]

    await inputs.begin_attachment_publication("q", "next-run", attempt=1)
    await inputs.publication_succeeded("q", "next-run", attempt=1)
    await inputs.publication_failed("q", "next-run", attempt=1)
    retry = await inputs.claim("q", retry=True)
    assert retry["run_id"] == "next-run"
    assert retry["attachment_stage"]["published"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", [None, {"id": "a" * 32, "files": []}], ids=["text", "file"])
async def test_an_unstarted_reservation_hands_its_input_back_once(input_store, stage):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.reopen()
    sender = {"sender_id": USER_ID, "sender_name": "Sam"}
    await inputs.submit("q", "Read this", "queue", sender=sender, attachment_stage=stage)
    await input_store.update_status("run", "success")
    await inputs.claim("q")

    held = await inputs.defer_unstarted_input("q", "reserved", attempt=0)
    assert (held["status"], held["attachment_attempt"], held.get("run_id")) == ("not_applied", 1, None)
    assert (held["text"], held.get("attachment_stage")) == ("Read this", stage)
    assert {key: held[key] for key in sender} == sender
    # A receipt or a second refusal for the retired attempt changes nothing.
    await inputs.dispatched("q", "reserved")
    assert await inputs.defer_unstarted_input("q", "reserved", attempt=0) == held

    await inputs.claim("q", retry=True)
    if stage:
        # Once its files are being published, the run has started.
        await inputs.begin_attachment_publication("q", "next-run", attempt=1)
        assert (await inputs.defer_unstarted_input("q", "next-run", attempt=1))["status"] == "dispatching"
    else:
        await inputs.dispatched("q", "next-run", attempt=1)
        assert (await inputs.publication_failed("q", "next-run", attempt=1))["run_id"] == "next-run"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["refused", "unknown", "already_admitted"])
async def test_attachment_claim_reconciles_child_before_releasing_refusal(input_store, monkeypatch, outcome):
    from fastapi import HTTPException

    from app.gateway import run_inputs, services
    from app.gateway.routers import thread_runs

    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.reopen()
    await inputs.submit("q", "file", "queue", attachment_stage={"id": "capture", "files": []})
    await input_store.update_status("run", "success")
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id=USER_ID), run_origin=None))
    monkeypatch.setattr(run_inputs, "_store", lambda _: input_store)
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value=USER_ID))
    monkeypatch.setattr(services, "resolve_thread_assistant_id", AsyncMock(return_value=None))

    async def admission(thread_id, body, request, *, idempotency_key):
        if outcome == "unknown":
            raise OSError("lost response")
        if outcome == "already_admitted":
            await input_store.put("child", thread_id=thread_id, user_id=USER_ID, status="running", kwargs={"queued_input_stage": "capture"}, idempotency_key=thread_runs._scope_http_run_idempotency_key(request, thread_id, idempotency_key))
        raise HTTPException(403, "Sender access changed")

    monkeypatch.setattr(thread_runs, "create_run", admission)
    with pytest.raises((OSError, HTTPException)):
        await run_inputs.dispatch_one_input("thread", "run", "q", request, host_delivery=True)
    (item,) = (await inputs.read())["items"]
    if outcome == "refused":
        assert item["status"] == "not_applied" and item.get("attachment_attempt", 0) == 0
        assert (await inputs.cancel("q"))["status"] == "cancelled"
    else:
        assert item["status"] == "dispatching"
        if outcome == "already_admitted":
            assert item["run_id"] == "child"
        with pytest.raises(InputConflict):
            await inputs.cancel("q")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "second_status"),
    [
        ("success", "applied"),
        ("committed", "applied"),
        ("late_error", "not_applied"),
        ("stopped", "not_applied"),
        ("lost_lease", "not_applied"),
        ("failed_cleanup", "not_applied"),
        ("cancel_dispatch", "pending"),
    ],
)
async def test_queued_files_wait_for_child_finalization(input_store, outcome, second_status):
    from app.gateway.run_inputs import dispatch_queued_inputs
    from deerflow.runtime.runs.manager import ConflictError
    from deerflow.runtime.runs.schemas import RunStatus

    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.reopen()
    for key in ("a", "b"):
        stage = {"id": key, "files": [{"filename": "report.txt", "size": 4, "sha256": key * 64}]}
        await inputs.submit(key, "read", "queue", attachment_stage=stage)
    await input_store.update_status("run", "success")
    manager = RunManager(input_store)
    attempts = []
    observed = asyncio.Event()
    release = asyncio.Event()

    async def finalize(child):
        await release.wait()
        if outcome == "late_error":
            await manager.set_status(child.run_id, RunStatus.error, error="delivery failed")
        elif outcome == "stopped":
            await manager.set_status(child.run_id, RunStatus.success, stop_reason="stopped")
        elif outcome != "committed":
            await manager.persist_current_status(child.run_id)
        if outcome == "lost_lease":
            child.ownership_lost = True
        await manager.set_finalizing(child.run_id, False)
        if outcome == "failed_cleanup":
            raise RuntimeError("terminal stream failed")

    async def dispatch_input(*, thread_id, run_id, input_id):
        attempts.append(input_id)
        await inputs.claim(input_id)
        try:
            child = await manager.create_or_reject(thread_id, user_id=USER_ID, run_id=input_id)
        except ConflictError:
            await inputs.admission_refused(input_id, attempt=0)
            raise
        await manager.try_start(child.run_id)
        await inputs.begin_attachment_publication(input_id, child.run_id, attempt=0)
        await inputs.publication_succeeded(input_id, child.run_id, attempt=0)
        await inputs.dispatched(input_id, child.run_id)
        if input_id == "b":
            await manager.set_status(child.run_id, RunStatus.success)
            return child
        if outcome == "committed":
            # Admission itself can return success while the completion hook
            # still holds the thread, even after the durable terminal write.
            await manager.set_finalizing(child.run_id, True)
            await manager.set_status(child.run_id, RunStatus.success)
            child.finalization_task = asyncio.create_task(finalize(child))
            observed.set()
            return child
        child.task = asyncio.create_task(finalize(child))
        await manager.set_status(child.run_id, RunStatus.success, persist=False)
        return SimpleNamespace(run_id=child.run_id, status="running")

    async def wait(*, thread_id, run_id, timeout):
        child = await manager.get(run_id)
        observed.set()
        return SimpleNamespace(run_id=run_id, status=child.status, stop_reason=child.stop_reason)

    runs = SimpleNamespace(dispatch_input=dispatch_input, wait=wait)
    dispatcher = asyncio.create_task(dispatch_queued_inputs(inputs, agent_runs=runs, run_manager=manager, thread_id="thread", awaiting_reply=AsyncMock(return_value=False)))
    try:
        await asyncio.wait_for(observed.wait(), 5)
        child = await manager.get("a")
        if outcome == "cancel_dispatch":
            dispatcher.cancel()
            with pytest.raises(asyncio.CancelledError):
                await dispatcher
        assert attempts == ["a"]
        assert not (child.finalization_task or child.task).done()
    finally:
        release.set()
        if not dispatcher.cancelled():
            await asyncio.wait_for(dispatcher, 5)
        if child := await manager.get("a"):
            if outcome == "failed_cleanup":
                with pytest.raises(RuntimeError, match="terminal stream failed"):
                    await child.task
            else:
                await (child.finalization_task or child.task)
    assert attempts == (["a", "b"] if second_status == "applied" else ["a"])
    assert [item["status"] for item in (await inputs.read())["items"]] == ["applied", second_status]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_at", ["before_snapshot", "while_waiting", "before_claim"])
async def test_queue_dispatch_skips_cancelled_input_and_runs_its_successor(input_store, cancel_at, caplog):
    from app.gateway.run_inputs import dispatch_queued_inputs

    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    for input_id in ("B", "C", "D"):
        await inputs.submit(input_id, f"Reply {input_id}_DONE", "queue")
    await input_store.update_status("run", "success")
    if cancel_at == "before_snapshot":
        await inputs.cancel("C")
    dispatched = []

    async def dispatch_input(*, thread_id, run_id, input_id):
        if input_id == "C" and cancel_at == "before_claim":
            # Even a fresh read before dispatch cannot rule out cancellation
            # while admission yields, before the store's atomic claim.
            await inputs.cancel("C")
        await inputs.claim(input_id)
        dispatched.append(input_id)
        await inputs.dispatched(input_id, f"child-{input_id}")
        return SimpleNamespace(run_id=f"child-{input_id}", status="running")

    async def wait(*, thread_id, run_id, timeout):
        if run_id == "child-B" and cancel_at == "while_waiting":
            await inputs.cancel("C")
        await input_store.put(run_id, thread_id=thread_id, user_id=USER_ID, status="success")
        return SimpleNamespace(run_id=run_id, status="success", stop_reason=None)

    with caplog.at_level("INFO", logger="app.gateway.run_inputs"):
        await dispatch_queued_inputs(inputs, agent_runs=SimpleNamespace(dispatch_input=dispatch_input, wait=wait), run_manager=RunManager(input_store), thread_id="thread", awaiting_reply=AsyncMock(return_value=False))

    assert dispatched == ["B", "D"]
    expected_logs = [] if cancel_at == "before_snapshot" else ["Skipping cancelled queued input C for Run run"]
    assert [record.getMessage() for record in caplog.records if record.name == "app.gateway.run_inputs"] == expected_logs
    state = await inputs.read()
    assert [(x["id"], x["status"], x.get("run_id")) for x in state["items"]] == [
        ("B", "applied", "child-B"),
        ("C", "cancelled", None),
        ("D", "applied", "child-D"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["checkpoint_read", "conflict", "permission", "uncertain_admission", "wait", "cancelled_wait"])
async def test_queue_dispatch_stops_on_errors_other_than_confirmed_input_cancellation(input_store, failure, caplog):
    from deerflow_extension_api.agent_runs import AgentRunError

    from app.gateway.run_inputs import dispatch_queued_inputs

    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    for input_id in ("B", "C", "D"):
        await inputs.submit(input_id, f"Reply {input_id}_DONE", "queue")
    await input_store.update_status("run", "success")
    attempted = []

    async def dispatch_input(*, thread_id, run_id, input_id):
        attempted.append(input_id)
        if failure == "conflict":
            raise InputConflict("Input not found or removed")
        if failure == "permission":
            raise AgentRunError(403, "Permission denied: runs:create")
        await inputs.claim(input_id)
        if failure == "uncertain_admission":
            raise RuntimeError("Admission outcome unknown")
        await inputs.dispatched(input_id, f"child-{input_id}")
        return SimpleNamespace(run_id=f"child-{input_id}", status="running")

    async def wait(**kwargs):
        # Cancellation of another queued input must not mask a wait failure.
        await inputs.cancel("C")
        if failure == "cancelled_wait":
            raise InputCancelled("Cancellation was reported while waiting, not claiming")
        raise RuntimeError("Cannot read child Run status")

    awaiting_reply = AsyncMock(side_effect=OSError("private-database-detail")) if failure == "checkpoint_read" else AsyncMock(return_value=False)
    await dispatch_queued_inputs(inputs, agent_runs=SimpleNamespace(dispatch_input=dispatch_input, wait=wait), run_manager=RunManager(input_store), thread_id="thread", awaiting_reply=awaiting_reply)

    if failure == "checkpoint_read":
        assert attempted == []
        assert [item["status"] for item in (await inputs.read())["items"]] == ["not_applied"] * 3
        assert "Could not check for an unanswered question" in caplog.text
        assert "private-database-detail" not in caplog.text
        return
    assert attempted == ["B"]
    state = await inputs.read()
    assert state["items"][2]["status"] == "pending"
    assert "run_id" not in state["items"][2]
    if failure == "uncertain_admission":
        assert state["items"][0]["status"] == "dispatching"
        assert (await inputs.claim("B", retry=True))["id"] == "B"


@pytest.mark.asyncio
@pytest.mark.parametrize("input_id,error,detail", [("cancelled", InputCancelled, "This input was cancelled"), ("missing", InputConflict, "Input not found or removed")])
async def test_dispatch_one_input_preserves_claim_error_without_admitting_run(input_store, monkeypatch, input_id, error, detail):
    from app.gateway import run_inputs
    from app.gateway.routers import thread_runs

    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    await inputs.submit("cancelled", "Do not execute", "queue")
    await inputs.cancel("cancelled")
    await input_store.update_status("run", "success")
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value=USER_ID))
    monkeypatch.setattr(run_inputs, "_store", lambda _: input_store)
    create_run = AsyncMock()
    monkeypatch.setattr(thread_runs, "create_run", create_run)

    with pytest.raises(error, match=detail) as caught:
        await run_inputs.dispatch_one_input("thread", "run", input_id, SimpleNamespace())

    assert type(caught.value) is error
    create_run.assert_not_awaited()
    assert (await inputs.read())["items"][0]["status"] == "cancelled"


@pytest.mark.asyncio
async def test_multipart_native_quota_refusal_reconciles_only_an_identical_peer_receipt(input_store, monkeypatch):
    import hashlib
    import json
    from uuid import UUID

    from _router_auth_helpers import make_authed_test_app
    from httpx import ASGITransport, AsyncClient

    from app.gateway import run_input_files
    from app.gateway.auth.models import User
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers.thread_runs import router
    from deerflow.agent_instances.contract import Refusal
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.spaces.chat_paths import ChatFilesFull

    user = User(id=UUID(USER_ID), email="files@example.com", password_hash="unused")
    app = make_authed_test_app(user_factory=lambda: user, signed_in=True)
    app.add_exception_handler(Refusal, refusal_handler)
    app.include_router(router)
    app.state.run_manager = RunManager(store=input_store)
    monkeypatch.setattr("app.gateway.run_inputs.get_config", lambda: SimpleNamespace(uploads={}))
    monkeypatch.setattr("app.gateway.run_inputs.get_agent_runs", lambda _: object())
    parent = RunInputs(input_store, "run", USER_ID, "worker")
    await parent.reopen()
    accepted_bytes = b"revision A"
    metadata = [{"filename": "revision.txt", "size": len(accepted_bytes), "sha256": hashlib.sha256(accepted_bytes).hexdigest()}]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for key, data, expected in [("same", accepted_bytes, 200), ("different", b"revision B", 409), ("full", b"revision C", 507)]:

            async def peer_fills_volume(*args, **kwargs):
                if key != "full":
                    await parent.submit(key, "review", "queue", attachment_stage={"id": key, "files": metadata})
                raise ChatFilesFull()

            monkeypatch.setattr(run_input_files, "stage_input_files", peer_fills_volume)
            result = await client.post("/api/threads/thread/runs/run/inputs", data={"input": json.dumps({"request_id": key, "mode": "queue", "text": "review"})}, files={"files": ("revision.txt", data)})
            assert result.status_code == expected, result.text
            if expected == 200:
                assert result.json()["id"] == key and result.json()["files"] == [{"filename": "revision.txt", "size": len(data)}]
            if expected == 507:
                assert result.json()["reason"] == "files-full"
    assert [item["id"] for item in (await parent.read())["items"]] == ["same", "different"]


@pytest.mark.asyncio
async def test_http_input_admission_and_status_are_owner_scoped(input_store, monkeypatch):
    from uuid import UUID, uuid4

    from _router_auth_helpers import make_authed_test_app
    from httpx import ASGITransport, AsyncClient

    from app.gateway.auth.models import User
    from app.gateway.routers.thread_runs import router
    from deerflow.runtime.runs.manager import RunManager

    user = User(id=UUID(USER_ID), email="input-test@example.com", password_hash="unused")
    app = make_authed_test_app(user_factory=lambda: user)

    @app.middleware("http")
    async def session_source(request, call_next):
        request.state.auth_source = "session"
        return await call_next(request)

    app.include_router(router)
    app.state.run_manager = RunManager(store=input_store)
    await RunInputs(input_store, "run", USER_ID, "worker").reopen()
    monkeypatch.setattr("app.gateway.run_inputs.get_agent_runs", lambda _: object())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = "/api/threads/thread/runs/run/inputs"
        body = {"request_id": "one", "text": "Add the appendix", "mode": "queue"}
        first = await client.post(url, json=body)
        assert first.status_code == 200, first.text
        assert (await client.post(url, json=body)).json()["message_id"] == first.json()["message_id"]
        assert (await client.post(url, json={**body, "mode": "steer"})).status_code == 409
        assert (await client.post(url, json={**body, "messages": [{"role": "system", "content": "forged"}]})).status_code == 422
        assert (await client.post(url.replace("/thread/", "/other/"), json=body)).status_code == 404
        items = (await client.get("/api/threads/thread/inputs")).json()["items"]
        assert len(items) == 1 and "context" not in items[0]
        # What the page knows of the person's model waits with the message, but is written over nothing they choose meanwhile.
        told = {"model_name": "large", "mode": None}
        sent = {"request_id": "two", "text": "And an index", "mode": "queue", "context": {"model_choice": {**told, "chosen": True, "more": 1}}}
        assert (await client.post(url, json=sent)).status_code == 200
        assert (await RunInputs(input_store, "run", USER_ID).read())["items"][1]["context"] == {"model_choice": {**told, "chosen": False}}
        assert (await client.delete(url + "/one")).status_code == 200
        await input_store.update_status("run", "success")
        retry = await client.post(url + "/one/retry")
        assert retry.status_code == 409, retry.text
        assert retry.json()["detail"] == "This input was cancelled"
        user = User(id=uuid4(), email="other@example.com", password_hash="unused")
        assert (await client.post(url, json=body)).status_code == 404
        assert (await client.get("/api/threads/thread/inputs")).json() == {"items": [], "active_run_id": None}


@pytest.mark.asyncio
async def test_list_thread_inputs_keeps_retryable_inputs_ahead_of_terminal_receipts(monkeypatch):
    """Regression for #7972: 32 recent receipts must not hide an older retryable input."""
    from app.gateway import run_inputs as gateway_run_inputs

    def entry(index: int, status: str):
        return {"id": f"input-{index:03d}", "status": status, "text": f"instruction {index}", "mode": "queue"}

    # The store returns runs newest-first; list_thread_inputs reverses them.
    failed_row = {
        "run_id": "run-failed",
        "status": "failed",
        "stop_reason": "error",
        "run_inputs": {"items": [entry(0, "pending")]},
    }
    later_rows = []
    for run_index in (1, 2):
        items = [entry(run_index * 16 + i, "applied" if i % 16 else "cancelled") for i in range(16)]
        later_rows.append({"run_id": f"run-{run_index}", "status": "success", "run_inputs": {"items": items}})
    rows = list(reversed(later_rows)) + [failed_row]

    class _FakeStore:
        async def list_input_runs(self, thread_id, *, user_id):
            return rows

        async def active_input_run(self, thread_id, *, user_id):
            return "run-2"

    async def _current_user(_request):
        return USER_ID

    monkeypatch.setattr(gateway_run_inputs, "get_current_user", _current_user)
    monkeypatch.setattr(gateway_run_inputs, "_store", lambda _request: _FakeStore())

    result = await gateway_run_inputs.list_thread_inputs("thread", SimpleNamespace())
    items = result["items"]
    assert len(items) == 32
    assert items[0]["id"] == "input-000" and items[0]["status"] == "not_applied"
    assert items[-1]["id"] == "input-047"
    assert [i["id"] for i in items] == sorted(i["id"] for i in items)
    assert "context" not in items[0]
    assert result["active_run_id"] == "run-2"


@pytest.mark.asyncio
async def test_list_thread_inputs_starves_receipts_when_all_inputs_are_unresolved(monkeypatch):
    """Record the deliberate trade-off: >32 unresolved inputs leave no receipt slots."""
    from app.gateway import run_inputs as gateway_run_inputs

    def entry(index: int, status: str):
        return {"id": f"input-{index:03d}", "status": status, "text": f"instruction {index}", "mode": "queue"}

    rows = [
        {"run_id": "run-a", "status": "failed", "stop_reason": "error", "run_inputs": {"items": [entry(i, "pending") for i in range(16)]}},
        {"run_id": "run-b", "status": "failed", "stop_reason": "error", "run_inputs": {"items": [entry(16 + i, "pending") for i in range(16)]}},
        {"run_id": "run-c", "status": "success", "run_inputs": {"items": [entry(32, "applied")]}},
    ]

    class _FakeStore:
        async def list_input_runs(self, thread_id, *, user_id):
            return rows

        async def active_input_run(self, thread_id, *, user_id):
            return None

    async def _current_user(_request):
        return USER_ID

    monkeypatch.setattr(gateway_run_inputs, "get_current_user", _current_user)
    monkeypatch.setattr(gateway_run_inputs, "_store", lambda _request: _FakeStore())

    items = (await gateway_run_inputs.list_thread_inputs("thread", SimpleNamespace()))["items"]
    assert len(items) == 32
    assert all(i["status"] == "not_applied" for i in items)
    assert not any(i["id"] == "input-032" for i in items)


@pytest.mark.asyncio
async def test_queued_package_source_survives_reconciliation_and_cannot_be_changed(input_store):
    inputs = RunInputs(input_store, "run", USER_ID, "worker")
    item = await inputs.submit("sample", "Review the sample", "queue", source="extension", source_package="calendar")
    assert item["source_package"] == "calendar"
    same = await inputs.submit("sample", "Review the sample", "queue", source="extension", source_package="calendar")
    assert same == item
    with pytest.raises(InputConflict):
        await inputs.submit("sample", "Review the sample", "queue", source="extension", source_package="another")
    assert (await inputs.read())["items"][0]["source_package"] == "calendar"
