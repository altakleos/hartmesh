"""Run-bound items finish before the first employee model call."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event, update
from test_batch_dependencies import repo as _batch_repo
from test_bound_batch_lifecycle import CTX, admit, claim, mark, seed_source, start, submit

from app.subagent_batches.execution import BoundBatchItems
from deerflow.config.subagent_batches_config import SubagentBatchesConfig
from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
from deerflow.persistence.engine import get_engine
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.subagent_batches.bound_items import BoundDeadlineReceipt
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.subagent_batches.sql import SubagentBatchRepository
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.subagents.batch_service import SubagentBatchService

batch_repo = _batch_repo


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["unchanged", "more-usage", "run-lost"])
async def test_owned_report_commits_while_another_helper_is_draining(batch_repo, monkeypatch, ending):
    await seed_source(batch_repo)
    await submit(batch_repo, items=[{"key": "first", "prompt": "A"}, {"key": "second", "prompt": "B"}], max_attempts=3)
    await mark(batch_repo, "run", "success")
    await admit(batch_repo, await claim(batch_repo), "first-run")
    job = BoundBatchItems(batch_repo, "batch", "first-run", **CTX, instance_id="agent-1")
    stopped = asyncio.Event()
    both_started = asyncio.Event()
    sibling_cancelled = asyncio.Event()
    finish_sibling = asyncio.Event()
    evidence_saved = asyncio.Event()
    started = []
    writes = []
    holder = SimpleNamespace(stream_interrupted=False, result=None, total_tokens=0)
    original_save = batch_repo.record_bound_interruption_evidence

    async def save(*args, interrupted_items, **kwargs):
        await original_save(*args, interrupted_items=interrupted_items, **kwargs)
        writes.extend(interrupted_items.values())
        evidence_saved.set()

    async def check(item):
        key = item["item_key"]
        started.append(key)
        if len(started) == 2:
            both_started.set()
        if key == "first":
            job.observe_background_result(
                item["id"],
                holder,
                snapshot=lambda: {"result": holder.result, "token_usage": {"total_tokens": holder.total_tokens}},
            )
        try:
            await asyncio.Event().wait()
        finally:
            if key == "first":
                await sibling_cancelled.wait()
                holder.result = "Partial report"
                holder.total_tokens = 19
                holder.stream_interrupted = True
            else:
                sibling_cancelled.set()
                await finish_sibling.wait()

    monkeypatch.setattr(batch_repo, "record_bound_interruption_evidence", save)
    task = asyncio.create_task(job.run_items(check, stopped=stopped.is_set, may_drain=lambda: True))
    reopened = SubagentBatchRepository(batch_repo._sf)
    try:
        await asyncio.wait_for(both_started.wait(), 5)
        stopped.set()
        task.cancel()
        await asyncio.wait_for(sibling_cancelled.wait(), 5)
        await asyncio.wait_for(evidence_saved.wait(), 2)
        assert not task.done() and job.unsettled_interruption
        first, second = await reopened.list_items("batch", user_id="owner", include_result=True)
        assert (first["status"], first["result"], first["token_usage"]) == ("running", "Partial report", {"total_tokens": 19})
        assert (second["status"], second["result"], second["stop_reason"]) == ("running", None, None)
        if ending == "run-lost":
            await mark(batch_repo, "first-run", "error")
            assert not await claim(reopened)
        if ending == "more-usage":
            holder.result = None
            holder.total_tokens = 31
    finally:
        finish_sibling.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
    if ending != "run-lost":
        await mark(batch_repo, "first-run", "interrupted", MODEL_STREAM_INTERRUPTED_STOP_REASON)
        assert not await claim(reopened)
    first, second = await reopened.list_items("batch", user_id="owner", include_result=True)
    totals = [19, 31] if ending == "more-usage" else [19]
    assert [write["token_usage"]["total_tokens"] for write in writes] == totals
    assert (first["status"], first["attempt"], first["result"], first["token_usage"]) == ("cancelled", 1, "Partial report", {"total_tokens": totals[-1]})
    assert (second["status"], second["attempt"], second["result"]) == ("cancelled", 1, None)


class Repository:
    def __init__(self, items=4):
        self.total = items
        self.pending = list(range(items))
        self.results = []
        self.final = 0
        self.deadline = datetime.now(UTC) + timedelta(minutes=15)
        self.current = True
        self.timed_out = []

    async def get_bound_run(self, *args, **kwargs):
        if self.current:
            return {
                "unfinished": len(self.pending),
                "items_deadline": self.deadline,
                "max_running_items": 2,
                "timed_out_positions": self.timed_out,
                "counts": {"succeeded": len(self.results), "failed": 0},
            }

    async def claim_bound_items(self, *args, limit, **kwargs):
        ids, self.pending = self.pending[:limit], self.pending[limit:]
        return [{"id": str(i), "item_key": str(i), "prompt": "Read the sample", "batch": {"subagent_type": "general-purpose"}} for i in ids]

    async def finish_bound_item(self, batch_id, item_id, *, lease_owner, **kwargs):
        if not self.current:
            return False
        self.results.append((item_id, lease_owner, kwargs))
        return True

    async def record_bound_interruption_evidence(self, *args, **kwargs):
        pass

    async def timeout_bound_items(self, *args, now, **kwargs):
        self.timed_out = sorted(set(range(self.total)) - {int(item[0]) for item in self.results})
        self.pending.clear()
        return BoundDeadlineReceipt(now, frozenset()) if self.current else False

    async def begin_bound_final(self, *args, **kwargs):
        if self.final or not self.current:
            return False
        self.final += 1
        return True


def bound(repo):
    return BoundBatchItems(repo, batch_id="batch", run_id="run", thread_id="thread", user_id="user", instance_id="employee")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ending",
    [
        "gateway",
        "poll",
        "late",
        "uncommitted-run-stop",
        "requester",
        "manager",
        "lost",
        "revoked",
        "other-lease",
        "deadline",
        "ordinary",
        "write-failed",
        "gateway-rollback",
        "gateway-lost-ack",
        "gateway-lost-owner",
        "gateway-next-rollback",
    ],
)
async def test_reopened_job_keeps_owned_interruption_on_abnormal_exit(batch_repo, monkeypatch, ending):
    await start(batch_repo, max_attempts=3)
    job = BoundBatchItems(batch_repo, "batch", "first-run", **CTX, instance_id="agent-1")
    published = asyncio.Event()
    stopped = asyncio.Event()
    original_read = batch_repo.get_bound_run
    attempted = []

    async def read(*args, **kwargs):
        if published.is_set():
            raise RuntimeError("poll failed")
        return await original_read(*args, **kwargs)

    async def check(item):
        attempted.append(item["item_key"])
        if ending == "gateway-next-rollback" and item["attempt"] == 1:
            # A successful settlement queues this same item for another attempt.
            return dict(succeeded=False, result=None, result_preview=None, result_truncated=False, error="retryable", stop_reason=None, token_usage=None, model_name="offline")
        holder = SimpleNamespace(stream_interrupted=ending not in ("ordinary", "late"))
        job.observe_background_result(
            item["id"],
            holder,
            snapshot=lambda: {
                "result": "One receipt matched.",
                "result_preview": "One receipt",
                "result_truncated": True,
                "token_usage": {"total_tokens": 19},
                "model_name": "offline",
            },
        )
        if ending in ("requester", "manager"):
            await RunRepository(batch_repo._sf).request_cancel("first-run", action="interrupt", requested_by="owner" if ending == "requester" else "manager")
        async with batch_repo._sf.begin() as session:
            if ending in ("lost", "revoked"):
                fence = {"lease_expires_at": datetime.now(UTC) - timedelta(seconds=1)} if ending == "lost" else {"producer_state": "revoked"}
                await session.execute(update(RunRow).where(RunRow.run_id == "first-run").values(**fence))
            if ending == "other-lease":
                await session.execute(update(SubagentBatchItemRow).where(SubagentBatchItemRow.id == item["id"]).values(lease_owner="different-owner"))
            if ending == "deadline":
                batch = await session.get(SubagentBatchRow, "batch")
                state = batch.continuation_json["carry"]
                batch.continuation_json = {**batch.continuation_json, "carry": {**state, "items_deadline": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}}
        published.set()
        try:
            await asyncio.Event().wait()
        finally:
            if ending == "late":
                holder.stream_interrupted = True

    monkeypatch.setattr(batch_repo, "get_bound_run", read)
    writes = []
    save = batch_repo.record_bound_interruption_evidence

    def rollback(_connection, _cursor, statement, *_args):
        if statement.startswith("UPDATE subagent_batch_items "):
            raise RuntimeError("evidence write rolled back")

    async def record(*args, **kwargs):
        writes.append((args, kwargs))
        if ending in ("write-failed", "gateway-lost-owner"):
            raise RuntimeError("evidence write failed")
        if ending in ("gateway-rollback", "gateway-next-rollback") and len(writes) == 1:
            engine = get_engine().sync_engine
            event.listen(engine, "after_cursor_execute", rollback)
            try:
                return await save(*args, **kwargs)
            finally:
                event.remove(engine, "after_cursor_execute", rollback)
        await save(*args, **kwargs)
        if ending == "gateway-lost-ack" and len(writes) == 1:
            raise RuntimeError("lost evidence acknowledgement")

    monkeypatch.setattr(batch_repo, "record_bound_interruption_evidence", record)
    task = asyncio.create_task(job.run_items(check, stopped=stopped.is_set, may_drain=lambda: ending != "gateway-lost-owner" or not writes))
    await asyncio.wait_for(published.wait(), 5)
    if ending.startswith("gateway"):
        stopped.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(RuntimeError, match="poll failed"):
            await asyncio.wait_for(task, 5)

    # Reconcile through a fresh repository after the terminal run write, or
    # after process loss in the gap between item and run evidence writes.
    reason = MODEL_STREAM_INTERRUPTED_STOP_REASON if job.unsettled_interruption else None
    run_lost = ending in ("uncommitted-run-stop", "gateway-next-rollback")
    if ending in ("requester", "manager") or run_lost:
        reason = None
    await mark(batch_repo, "first-run", "error" if run_lost else "interrupted", reason)
    reopened = SubagentBatchRepository(batch_repo._sf)
    assert not await claim(reopened)
    first, dependent = await reopened.list_items("batch", user_id="owner", include_result=True)
    attempts = 2 if ending == "gateway-next-rollback" else 1
    assert attempted == ["first"] * attempts
    assert (first["status"], first["attempt"]) == ("cancelled", attempts)
    assert (dependent["status"], dependent["attempt"], dependent["result"]) == ("cancelled", 0, None)
    report = (first["stop_reason"], first["result"], first["result_preview"], first["result_truncated"], first["token_usage"], first["model_name"])
    if ending in ("gateway", "gateway-rollback", "gateway-next-rollback", "gateway-lost-ack", "poll", "late", "uncommitted-run-stop"):
        assert report == (MODEL_STREAM_INTERRUPTED_STOP_REASON, "One receipt matched.", "One receipt", True, {"total_tokens": 19}, "offline")
        assert first["timed_out"] is False
        assert "cancel_requested_at" not in first
        service = SubagentBatchService(repository=reopened, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
        detail = await service.read_browser_batch_item(batch_id="batch", **CTX, position=0)
        assert detail["timed_out"] is False and detail["report"] == "One receipt matched."
        assert "cancel_requested_at" not in detail
    else:
        assert report == (None, None, None, False, None, None)
        assert "timed_out" not in first
    if ending in ("write-failed", "gateway-rollback", "gateway-next-rollback", "gateway-lost-ack"):
        assert len(writes) == 2 and writes[0] == writes[1]
    if ending in ("gateway", "gateway-lost-owner"):
        assert len(writes) == 1
    follow_up = (await reopened.get_batch("batch", user_id="owner"))["follow_up"]
    assert follow_up["state"] == "ended" and "timed_out" not in follow_up
    if ending in ("requester", "manager"):
        assert follow_up["reason"] == f"stopped_by_{ending}"


@pytest.mark.asyncio
async def test_cutoff_interruption_exposes_deadline_in_preview_and_detail(batch_repo):
    await start(batch_repo)
    identity = {"run_id": "first-run", **CTX}
    batch = await batch_repo.get_bound_run("batch", **identity)
    (item,) = await batch_repo.claim_bound_items("batch", **identity, lease_owner="worker", now=datetime.now(UTC), limit=1)
    assert await batch_repo.timeout_bound_items("batch", **identity, lease_owner="worker", now=batch["items_deadline"], interrupted_items={item["id"]: {"result": "Partial"}})
    first, dependent = await batch_repo.list_items("batch", user_id="owner")
    assert first["timed_out"] is True and "cancel_requested_at" not in first
    assert dependent["stop_reason"] == "time_limit" and "timed_out" not in dependent
    service = SubagentBatchService(repository=batch_repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
    detail = await service.read_browser_batch_item(batch_id="batch", **CTX, position=0)
    assert detail["timed_out"] is True and detail["report"] == "Partial"
    assert "cancel_requested_at" not in detail


@pytest.mark.anyio
async def test_first_model_waits_for_durable_results_and_one_final_transition():
    repo = Repository()
    job = bound(repo)
    running = peak = 0

    async def check(item):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        running -= 1
        return {"succeeded": True, "result": item["prompt"]}

    await job.run_items(check, stopped=lambda: False)
    await job.run_items(check, stopped=lambda: False)
    assert peak == 2 and repo.final == 1
    assert [r[0] for r in repo.results] == ["0", "1", "2", "3"]
    with pytest.raises(RuntimeError):
        await bound(repo).run_items(check, stopped=lambda: False)
    assert repo.final == 1


@pytest.mark.anyio
async def test_withdrawal_during_item_withholds_final_turn():
    repo = Repository(1)

    async def withdraw(_item):
        repo.current = False
        return {"succeeded": True}

    with pytest.raises(RuntimeError):
        await bound(repo).run_items(withdraw, stopped=lambda: False)
    assert not repo.results and not repo.final


@pytest.mark.anyio
async def test_timed_out_work_is_cancelled_and_stored_before_final():
    repo = Repository(2)
    repo.deadline = datetime.now(UTC) + timedelta(seconds=0.05)
    entered = asyncio.Event()
    left = asyncio.Event()

    async def wait(_item):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            left.set()

    job = bound(repo)
    await job.run_items(wait, stopped=lambda: False)
    assert entered.is_set() and left.is_set()
    assert repo.timed_out == [0, 1] and repo.final == 1 and not repo.results
    assert job.deadline_summary == {"succeeded": 0, "failed": 0, "timed_out_item_positions": [0, 1]}


def test_host_job_binding_requires_both_halves_of_the_authority():
    from dataclasses import replace

    from test_agent_execution_runtime import execution

    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.agent_instances.conversations import ConnectionOrigin
    from deerflow.agent_instances.runtime import validate_bound_job

    employee = replace(execution(), connection_origin=ConnectionOrigin("batch_followup"))
    repo = Repository()
    job = BoundBatchItems(repo, "batch", "run", employee.thread_id, employee.requester.subject_id, employee.instance.id)
    origin = {"deerflow_origin": {"kind": "subagent_batch"}}
    rec = SimpleNamespace(kwargs={"agent_job_id": "batch"}, metadata=origin, run_id=job.run_id, thread_id=job.thread_id, user_id=job.user_id)
    validate_bound_job(rec, employee, job)
    for adapter in (None, replace(job, batch_id="other"), replace(job, user_id="another"), replace(job, thread_id="old"), replace(job, instance_id="different"), replace(job, run_id="retired")):
        with pytest.raises(AgentDenied):
            validate_bound_job(rec, employee, adapter)
    with pytest.raises(AgentDenied):
        validate_bound_job(rec, None, None)
    rec.kwargs.clear()
    with pytest.raises(AgentDenied):
        validate_bound_job(rec, employee, job)
    validate_bound_job(rec, None, None)  # ordinary continuation
    with pytest.raises(AgentDenied):
        validate_bound_job(rec, replace(employee, connection_origin=None), job)
    rec.metadata = {}
    validate_bound_job(rec, employee, None)  # normal employee chat
    with pytest.raises(AgentDenied):
        validate_bound_job(rec, employee, job)


def test_bound_job_uses_the_production_helper_graph():
    import os
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    sources = [backend, backend / "tests", backend / "packages/harness", backend / "packages/extension-api"]
    subprocess.run(
        [sys.executable, "-m", "pytest", "--noconftest", "-q", "tests/support/bound_batch_helper_graph.py"],
        cwd=backend,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(map(str, sources))},
        timeout=120,
        check=True,
    )


@pytest.mark.anyio
async def test_cutoff_is_durable_while_a_helper_drains():
    repo = Repository(3)
    repo.deadline = datetime.now(UTC) + timedelta(seconds=0.08)
    job = bound(repo)
    draining = asyncio.Event()
    release = asyncio.Event()

    async def late(_item):
        try:
            await asyncio.Event().wait()
        finally:
            draining.set()
            await release.wait()

    task = asyncio.create_task(job.run_items(late, stopped=lambda: False))
    try:
        await asyncio.wait_for(draining.wait(), 3)
        assert repo.timed_out == [0, 1, 2] and not job.items_open() and not repo.final
    finally:
        release.set()
        await task
    assert repo.final == 1 and not repo.results


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["ordinary", "denied", "stopped", "cancelled", "deadline"])
async def test_item_settlement_does_not_retry_without_an_open_owned_interruption(failure):
    repo = Repository(1)
    job = bound(repo)
    writes = []

    async def check(_item):
        return {"succeeded": False, "stop_reason": "turn_capped" if failure == "ordinary" else "model_stream_interrupted"}

    async def finish(*args, **kwargs):
        writes.append(kwargs)
        if failure == "denied":
            return False
        if failure == "stopped":
            repo.current = False
        if failure == "cancelled":
            raise asyncio.CancelledError
        if failure == "deadline":
            job._deadline = datetime.now(UTC)
        raise RuntimeError("settlement failed")

    repo.finish_bound_item = finish
    with pytest.raises(asyncio.CancelledError if failure == "cancelled" else RuntimeError):
        await job.run_items(check, stopped=lambda: not repo.current)
    assert len(writes) == 1 and not repo.final


@pytest.mark.anyio
async def test_settlement_failure_preserves_completed_interrupted_sibling():
    repo = Repository(2)
    job = bound(repo)
    completed = asyncio.Event()

    async def check(item):
        if item["id"] == "0":
            await completed.wait()
            raise RuntimeError("first helper failed")
        completed.set()
        return {"succeeded": True, "stop_reason": "model_stream_interrupted"}

    with pytest.raises(RuntimeError, match="first helper failed"):
        await job.run_items(check, stopped=lambda: False)
    assert job.unsettled_interruption
    assert not repo.results and not repo.final


@pytest.mark.anyio
@pytest.mark.parametrize("cutoff", [False, True], ids=["commit", "cutoff"])
async def test_settled_interruption_does_not_poison_later_run_failure(cutoff):
    repo = Repository(1)
    job = bound(repo)
    if cutoff:
        repo.deadline = datetime.now(UTC) + timedelta(seconds=0.05)

    async def check(item):
        job.observe_background_result(item["id"], SimpleNamespace(stream_interrupted=True))
        if cutoff:
            await asyncio.Event().wait()
        return {"succeeded": True, "stop_reason": "model_stream_interrupted"}

    async def fail_final(*args, **kwargs):
        raise RuntimeError("later failure")

    repo.begin_bound_final = fail_final
    with pytest.raises(RuntimeError, match="later failure"):
        await job.run_items(check, stopped=lambda: False)
    assert bool(repo.timed_out) == cutoff
    assert bool(repo.results) != cutoff
    assert not job.unsettled_interruption


@pytest.mark.anyio
async def test_sibling_failure_observes_late_interruption_while_timeout_is_draining():
    repo = Repository(2)
    job = bound(repo)
    terminal = asyncio.Event()
    holder = SimpleNamespace(status=SimpleNamespace(is_terminal=True), stream_interrupted=False, execution_done_event=asyncio.Event())

    def close():
        holder.stream_interrupted = True
        holder.execution_done_event.set()

    async def check(item):
        if item["id"] == "0":
            await terminal.wait()
            raise RuntimeError("sibling failure")
        job.observe_background_result(item["id"], holder)
        asyncio.get_running_loop().call_later(0.025, close)
        terminal.set()
        return {"succeeded": False, "stop_reason": None}

    with pytest.raises(RuntimeError, match="sibling failure"):
        await job.run_items(check, stopped=lambda: False)
    assert job.unsettled_interruption
    assert not repo.results and not repo.final


@pytest.mark.anyio
@pytest.mark.parametrize("outcome", ["completed", "interrupted", "last-attempt"])
async def test_terminal_evidence_settles_before_deadline_during_cleanup(outcome):
    repo = Repository(1)
    repo.deadline = datetime.now(UTC) + timedelta(seconds=0.12)
    job = bound(repo)
    holder = SimpleNamespace(status=SimpleNamespace(is_terminal=True), stream_interrupted=False, execution_done_event=asyncio.Event())

    async def check(item):
        item["batch"]["max_attempts"] = 2
        item["attempt"] = 2 if outcome == "last-attempt" else 1
        job.observe_background_result(item["id"], holder)
        asyncio.get_running_loop().call_later(0.18, holder.execution_done_event.set)
        if outcome == "completed":
            return {"succeeded": True, "result": "Report"}
        return {"succeeded": False, "error": "deadline", "stop_reason": "model_stream_interrupted" if outcome == "interrupted" else None}

    await job.run_items(check, stopped=lambda: False)
    assert not repo.timed_out
    fields = repo.results[0][2]
    if outcome == "completed":
        assert fields["result"] == "Report"
    else:
        assert fields["error"] == "deadline"


@pytest.mark.anyio
@pytest.mark.parametrize("tail", [None, 2, 41])
async def test_late_usage_keeps_the_interrupted_result_and_largest_cumulative_total(tail):
    repo = Repository(1)
    job = bound(repo)

    async def check(item):
        current = SimpleNamespace(stream_interrupted=True)
        job.observe_background_result(item["id"], current, snapshot=lambda: {"token_usage": {"total_tokens": tail} if tail else None})
        return {"succeeded": False, "stop_reason": "model_stream_interrupted", "token_usage": {"total_tokens": 7}, "error": "deadline"}

    await job.run_items(check, stopped=lambda: False)
    fields = repo.results[0][2]
    assert fields["token_usage"] == {"total_tokens": max(7, tail or 0)}
    assert fields["error"] == "deadline"


@pytest.mark.anyio
@pytest.mark.parametrize("ending", ["shutdown", "deadline", "ownership-lost", "lost-registry"])
async def test_bound_unwind_drains_terminal_evidence_while_still_owned(ending):
    repo = Repository(1)
    job = bound(repo)
    live = SimpleNamespace(status=SimpleNamespace(is_terminal=True, value="timed_out"), stream_interrupted=False, execution_done_event=asyncio.Event())
    ready = asyncio.Event()
    stopped = False

    def publish():
        live.status = SimpleNamespace(is_terminal=True, value="timed_out")
        live.stream_interrupted = True
        live.execution_done_event.set()

    async def check(item):
        nonlocal stopped
        job.observe_background_result(item["id"], live)
        ready.set()
        try:
            if ending == "lost-registry":
                # The last holder is still live but the cleanup lookup failed.
                live.status = SimpleNamespace(is_terminal=False, value="running")
                raise RuntimeError("unreadable registry")
            if ending == "ownership-lost":
                stopped = True
                raise RuntimeError("lost ownership")
            await asyncio.Event().wait()
        finally:
            if not stopped:
                asyncio.get_running_loop().call_later(0.025, publish)

    if ending == "deadline":
        repo.deadline = datetime.now(UTC) + timedelta(seconds=0.08)
    runner = asyncio.create_task(job.run_items(check, stopped=lambda: stopped))
    await asyncio.wait_for(ready.wait(), 1)
    if ending == "deadline":
        await asyncio.wait_for(runner, timeout=1)
        assert repo.timed_out and live.stream_interrupted
        assert not job.unsettled_interruption
    elif ending == "shutdown":
        runner.cancel()
        asyncio.get_running_loop().call_later(0.005, runner.cancel)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(runner, timeout=1)
        assert job.unsettled_interruption
    else:
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(runner, timeout=1)
        assert job.unsettled_interruption is (ending == "lost-registry")
    assert not repo.results


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["gateway", "gateway-stop", "gateway-commit", "gateway-write", "gateway-rollback", "gateway-ack", "requester", "manager", "ownership-lost"])
async def test_cutoff_receipt_survives_shutdown_during_cleanup(batch_repo, monkeypatch, ending):
    from app.subagent_batches import execution

    await start(batch_repo)
    job = BoundBatchItems(batch_repo, "batch", "first-run", **CTX, instance_id="agent-1")
    cutoff = None
    stopped = asyncio.Event()
    holder = SimpleNamespace(stream_interrupted=False)
    retire = batch_repo.timeout_bound_items
    enrich = batch_repo.record_bound_deadline_interruptions
    attempts = 0

    async def save(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if ending == "gateway-write" and attempts == 1:
            raise RuntimeError("unavailable")
        return await enrich(*args, **kwargs)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cutoff or datetime.now(tz)

    cutoffs = []

    async def commit(*args, **kwargs):
        cutoffs.append((kwargs["now"], kwargs["lease_owner"]))
        if ending == "gateway-rollback" and len(cutoffs) == 1:
            raise RuntimeError("write rolled back")
        receipt = await retire(*args, **kwargs)
        if ending == "gateway-ack" and len(cutoffs) == 1:
            raise RuntimeError("confirmation lost")
        if ending == "gateway-commit":
            stopped.set()
            runner.cancel()
            await asyncio.sleep(0)
        return receipt

    async def check(item):
        nonlocal cutoff
        job.observe_background_result(item["id"], holder, snapshot=lambda: {"result": "Partial report", "token_usage": {"total_tokens": 31}})
        cutoff = job._deadline
        try:
            await asyncio.Event().wait()
        finally:
            if ending in ("requester", "manager"):
                await RunRepository(batch_repo._sf).request_cancel("first-run", action="interrupt", requested_by="owner" if ending == "requester" else "manager")
            stopped.set()
            if ending not in ("gateway-stop", "gateway-commit"):
                runner.cancel()
            holder.stream_interrupted = True

    monkeypatch.setattr(execution, "datetime", Clock)
    monkeypatch.setattr(batch_repo, "timeout_bound_items", commit)
    monkeypatch.setattr(batch_repo, "record_bound_deadline_interruptions", save)
    runner = asyncio.create_task(job.run_items(check, stopped=stopped.is_set, may_drain=lambda: ending != "ownership-lost"))
    with pytest.raises(RuntimeError if ending == "gateway-stop" else asyncio.CancelledError):
        await asyncio.wait_for(runner, 5)
    first, second = await batch_repo.list_items("batch", user_id="owner", include_result=True)
    assert (first["status"], first["attempt"], second["attempt"]) == ("cancelled", 1, 0)
    if ending in {"gateway-rollback", "gateway-ack"}:
        assert len(cutoffs) == 2 and cutoffs[0] == cutoffs[1]
    if ending.startswith("gateway"):
        assert job.unsettled_interruption
        assert (first["stop_reason"], first["result"], first["token_usage"]) == (MODEL_STREAM_INTERRUPTED_STOP_REASON, "Partial report", {"total_tokens": 31})
        assert first["timed_out"] is True
    else:
        assert (first["stop_reason"], first["result"], first["token_usage"]) == ("time_limit", None, None)


@pytest.mark.asyncio
async def test_cutoff_retry_recovers_only_the_original_owners_receipt(batch_repo):
    await start(batch_repo)
    identity = dict(run_id="first-run", **CTX)
    run = await batch_repo.get_bound_run("batch", **identity, work_seconds=60)
    (item,) = await batch_repo.claim_bound_items("batch", **identity, lease_owner="worker", now=datetime.now(UTC), limit=1)
    cutoff = run["items_deadline"]
    receipt = await batch_repo.timeout_bound_items("batch", **identity, lease_owner="worker", now=cutoff)
    assert receipt.owned_items == {item["id"]}
    assert not await batch_repo.timeout_bound_items("batch", **identity, lease_owner="other", now=cutoff)
    assert not await batch_repo.timeout_bound_items("batch", **identity, lease_owner="worker", now=cutoff + timedelta(seconds=1))
    assert await batch_repo.timeout_bound_items("batch", **identity, lease_owner="worker", now=cutoff) == receipt
    await RunRepository(batch_repo._sf).request_cancel("first-run", action="interrupt", requested_by="owner")
    assert not await batch_repo.timeout_bound_items("batch", **identity, lease_owner="worker", now=cutoff)


@pytest.mark.anyio
@pytest.mark.parametrize("finish_attempted", [False, True])
async def test_shutdown_evidence_shares_the_item_write_budget(finish_attempted):
    repo = Repository(1)
    job = bound(repo)
    writes = []

    async def check(item):
        if not finish_attempted:
            job.observe_background_result(item["id"], SimpleNamespace(stream_interrupted=True))
            raise asyncio.CancelledError
        return {"succeeded": False, "stop_reason": MODEL_STREAM_INTERRUPTED_STOP_REASON}

    async def finish(*args, **kwargs):
        writes.append("finish")
        raise asyncio.CancelledError

    async def record(*args, **kwargs):
        writes.append("evidence")
        raise RuntimeError("unavailable")

    repo.finish_bound_item = finish
    repo.record_bound_interruption_evidence = record
    with pytest.raises(asyncio.CancelledError):
        await job.run_items(check, stopped=lambda: False)
    assert job.unsettled_interruption
    assert writes == (["finish", "evidence"] if finish_attempted else ["evidence", "evidence"])


@pytest.mark.anyio
async def test_late_report_enriches_a_recovered_interruption_marker():
    repo = Repository(1)
    job = bound(repo)
    published = asyncio.Event()
    holder = SimpleNamespace(stream_interrupted=True, result=None)
    writes = []

    async def check(item):
        job.observe_background_result(item["id"], holder, snapshot=lambda: {"result": holder.result})
        published.set()
        try:
            await asyncio.Event().wait()
        finally:
            holder.result = "Partial"

    async def record(*args, interrupted_items, **kwargs):
        writes.append(interrupted_items["0"]["result"])
        if len(writes) == 1:
            raise RuntimeError("marker write failed")

    repo.record_bound_interruption_evidence = record
    task = asyncio.create_task(job.run_items(check, stopped=lambda: False))
    await asyncio.wait_for(published.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    assert job.unsettled_interruption and writes[-1] == "Partial"
    assert writes.count(None) <= 2 and writes.count("Partial") == 1
