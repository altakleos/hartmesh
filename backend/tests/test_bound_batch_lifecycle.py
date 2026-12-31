"""Real SQL admission, recovery and run-bound execution transactions on both stores."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from test_batch_dependencies import create
from test_batch_dependencies import repo as _repo
from test_batch_scope_repository import KNOWN
from test_failed_model_call_privacy import real_executor as _real_executor
from test_resident_registry import registry as registry

from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.subagent_batches.bound import advance_thread_generation
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.runs.manager import ConflictError

repo = _repo
real_executor = _real_executor
pytestmark = pytest.mark.asyncio
CTX = dict(thread_id="thread", user_id="owner")
ITEMS = [{"key": "first", "prompt": "A"}, {"key": "second", "prompt": "B", "depends_on": ["first"]}]


async def seed_source(repo):
    async with repo._sf.begin() as s:
        s.add(UserRow(id="owner", email="owner@example.test"))
        s.add(AgentDefinitionRevisionRow(revision="v", owner_id="owner", config={}, soul=""))
        await s.flush()
        s.add(
            AgentInstanceRow(
                id=KNOWN["instance_id"],
                principal_id="agent:" + KNOWN["instance_id"],
                name="Employee",
                owner_id="owner",
                creator_id="owner",
                sharing="shared",
                owner_set_how="created",
                definition_revision="v",
                status="provisioning",
                generation=1,
                creation_id="create",
                creation_request={},
            )
        )
        await s.flush()
        s.add(AgentConversationRow(thread_id="thread", instance_id=KNOWN["instance_id"], requester_id="owner", creation_id="thread", kind="conversation"))
        s.add(ThreadMetaRow(thread_id="thread", user_id="owner", incarnation="inc"))
        s.add(RunRow(run_id="run", thread_id="thread", user_id="owner", status="running", metadata_json={"agent_instance_id": KNOWN["instance_id"]}))


async def submit(repo, key="batch", items=None, *, max_attempts=1):
    g = {"source": "session", "token_version": 0, "permissions": ["runs:create"], "principal": {"system_role": "user", "oauth_provider": None, "oauth_id": None}}
    return await create(
        repo,
        ITEMS if items is None else items,
        batch_id=key,
        submission_key=key,
        max_attempts=max_attempts,
        execution_spec={"scope": KNOWN, "thread_incarnation": "inc"},
        continuation={"prompt": "Summarize", "thread_incarnation": "inc", "grant": g},
    )


async def mark(repo, id, status, reason=None, lease=None):
    async with repo._sf.begin() as s:
        await s.execute(update(RunRow).where(RunRow.run_id == id).values(status=status, stop_reason=reason, lease_expires_at=lease))


async def record_reply(repo, *, run="first-run", caller="lead_agent", **changes):
    body = {"id": "answer", "type": "ai", "content": "Checks are complete.", **changes}
    async with repo._sf.begin() as session:
        session.add(
            RunEventRow(thread_id="thread", user_id="owner", run_id=run, event_type="llm.ai.response", category="message", event_metadata={"caller": caller, "content_is_dict": True, "content_is_json": True}, content=json.dumps(body), seq=1)
        )


async def claim(repo, now=None, owner="worker"):
    return await repo.claim_bound_dispatch("batch", lease_owner=owner, lease_seconds=120, now=now or datetime.now(UTC))


async def admit(repo, dispatch, name):
    from deerflow.persistence.subagent_batches.bound import BoundBatchExecutionFence

    f = BoundBatchExecutionFence(**dispatch["execution_fence"], scope=KNOWN, thread_incarnation="inc", thread_generation=dispatch["thread_generation"])
    return await RunRepository(repo._sf, on_thread_admission=advance_thread_generation).create_thread_operation_atomic(
        name,
        **CTX,
        owner_worker_id="host",
        lease_expires_at=(datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
        execution_fence=f,
        metadata={"deerflow_origin": {"kind": "subagent_batch"}, "agent_instance_id": KNOWN["instance_id"]},
        idempotency_key=dispatch["idempotency_key"],
    )


async def start(repo, *, max_attempts=1):
    await seed_source(repo)
    await submit(repo, max_attempts=max_attempts)
    assert not await claim(repo)
    await mark(repo, "run", "success")
    dispatch = await claim(repo)
    await admit(repo, dispatch, "first-run")
    return dispatch


async def items(repo, run_id):
    return await repo.claim_bound_items("batch", **CTX, run_id=run_id, lease_owner="execution", limit=3, now=datetime.now(UTC))


async def test_job_reserves_one_use_for_its_items_and_followup(repo, registry):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from _storage_spaces_test_support import EveryHomeMoved
    from test_resident_registry import instance, running

    import app.gateway.routers  # noqa: F401
    from app.gateway.agent_conversations import resident_run_admission
    from app.subagent_batches.execution import BoundBatchItems
    from deerflow.agent_instances.contract import ResidentRunLimit
    from deerflow.spaces.contract import PrincipalRef

    residents, _, records, _ = registry(max_runs_per_synth_sandbox=1)
    agent = instance(KNOWN["instance_id"])
    agent.principal = PrincipalRef("nonhuman", "agent:" + agent.id)
    files = SimpleNamespace(quota=AsyncMock(return_value={"available_bytes": 1 << 30, "available_inodes": 10000}), moved_homes=EveryHomeMoved())
    authority = SimpleNamespace(instances=SimpleNamespace(residents=residents, files=files, execution_probe=None), admit=AsyncMock())
    execution = SimpleNamespace(authority=authority, instance=agent, thread_id="thread", requester=PrincipalRef("human", "owner"), work=None)
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(return_value=None))
    await seed_source(repo)
    await submit(repo)
    assert not residents.slots
    await mark(repo, "run", "success")
    dispatch = await claim(repo)
    residents.claim_use(agent, "busy")

    def admission():
        return resident_run_admission(execution, manager, idempotency_key=dispatch["idempotency_key"], run_id="first-run")

    with pytest.raises(ResidentRunLimit):
        async with admission():
            pytest.fail("A busy job must wait before admission")
    residents.release_use(agent.home_id, "busy")
    async with admission():
        await admit(repo, dispatch, "first-run")
        running(records, "first-run", agent)
    job = BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id=agent.id)
    calls = []

    async def execute(item):
        assert residents.entry(agent).users == {"first-run"}
        calls.append(item["item_key"])
        return dict(succeeded=True, result="done", result_preview="done", result_truncated=False, error=None, stop_reason=None, token_usage=None, model_name="offline")

    await job.run_items(execute, stopped=lambda: False)
    assert calls == ["first", "second"]
    with pytest.raises(ResidentRunLimit):
        residents.claim_use(agent, "other")
    await record_reply(repo)
    await mark(repo, "first-run", "success")
    await residents.run_ended(agent.id, agent.home_id, "first-run", None, False)
    assert not residents.entry(agent).users and not residents.slots


async def finish(repo, id, run_id, *, succeeded=True, stop_reason=None):
    return await repo.finish_bound_item(
        "batch",
        id,
        **CTX,
        run_id=run_id,
        lease_owner="execution",
        succeeded=succeeded,
        result="checked" if succeeded else None,
        result_preview="checked" if succeeded else None,
        result_truncated=False,
        error=None if succeeded else "Check unfinished",
        stop_reason=stop_reason,
        token_usage=None,
        model_name="offline",
        completed_at=datetime.now(UTC),
    )


async def test_concurrent_submission_is_per_conversation_and_replay_stable(repo):
    await seed_source(repo)
    a, b = await asyncio.gather(submit(repo), submit(repo))
    assert a["id"] == b["id"]
    with pytest.raises(ValueError, match="open"):
        await submit(repo, "second")
    assert await repo.list_bound_jobs(after=None, limit=4) == ["batch"]


async def test_terminal_source_without_success_cancels_checks_together(repo):
    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "error")
    assert not await claim(repo)
    row = await repo.get_batch("batch", user_id="owner")
    assert row["continuation_status"] == row["status"] == "cancelled" and row["counts"]["cancelled"] == 2


async def test_only_admitted_run_can_settle_waiting_dependencies_during_claim(repo):
    await start(repo)
    (first,) = await items(repo, "first-run")
    async with repo._sf.begin() as session:
        await session.execute(update(SubagentBatchItemRow).where(SubagentBatchItemRow.id == first["id"]).values(status="failed", completed_at=datetime.now(UTC), lease_owner=None, lease_expires_at=None))

    assert not await repo.claim_items(now=datetime.now(UTC), lease_owner="ordinary", lease_seconds=120, limit=1)
    assert not await items(repo, "other-run")
    assert (await repo.get_batch("batch", user_id="owner"))["counts"]["pending"] == 1
    assert not await items(repo, "first-run")
    batch = await repo.get_batch("batch", user_id="owner")
    assert batch["status"] == "failed" and batch["counts"]["failed"] == 2
    assert await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))


async def test_replacement_rejects_old_run_keeps_results_and_never_repeats_final(repo):
    await start(repo)
    (one,) = await items(repo, "first-run")
    assert await finish(repo, one["id"], "first-run")
    (two,) = await items(repo, "first-run")
    await mark(repo, "first-run", "interrupted", "gateway_stopped", datetime.now(UTC))
    replacement = await claim(repo)
    assert replacement["idempotency_key"].endswith(":replacement")
    assert not await finish(repo, two["id"], "first-run")
    await admit(repo, replacement, "second-run")
    (two_again,) = await items(repo, "second-run")
    assert two_again["id"] == two["id"] and await finish(repo, two["id"], "second-run")
    assert await repo.begin_bound_final("batch", **CTX, run_id="second-run", now=datetime.now(UTC))
    assert not await repo.begin_bound_final("batch", **CTX, run_id="second-run", now=datetime.now(UTC))
    await mark(repo, "second-run", "error", lease=datetime.now(UTC))
    assert not await claim(repo)
    row = await repo.get_batch("batch", user_id="owner")
    assert row["status"] == "completed" and row["continuation_status"] == "cancelled" and row["counts"]["succeeded"] == 2
    async with repo._sf() as s:
        assert (await s.get(SubagentBatchRow, "batch")).continuation_json["outcome"]["reason"] == "interrupted"


async def test_cancel_before_commit_invalidates_held_dispatch(repo):
    from deerflow.runtime.runs.manager import ConflictError

    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    held = await claim(repo)
    assert not await repo.cancel_bound_batch("batch", user_id="other")
    stopped = await repo.cancel_bound_batch("batch", user_id="owner", reason="stopped_by_requester")
    assert stopped["follow_up"]["reason"] == "stopped_by_requester"
    with pytest.raises(ConflictError):
        await admit(repo, held, "late")
    async with repo._sf() as s:
        assert not await s.get(RunRow, "late")


async def test_admission_rechecks_session_and_source_incarnation(repo):
    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    dispatch = await claim(repo)
    async with repo._sf.begin() as session:
        await session.execute(update(UserRow).where(UserRow.id == "owner").values(token_version=1))
    with pytest.raises(ConflictError):
        await admit(repo, dispatch, "changed-account")
    async with repo._sf.begin() as session:
        await session.execute(update(UserRow).where(UserRow.id == "owner").values(token_version=0))
        batch = await session.get(SubagentBatchRow, "batch")
        batch.execution_spec = {**batch.execution_spec, "thread_incarnation": "earlier"}
    with pytest.raises(ConflictError):
        await admit(repo, dispatch, "changed-thread")
    async with repo._sf() as session:
        assert (await session.get(SubagentBatchRow, "batch")).continuation_run_id is None


async def test_ordinary_submission_key_cannot_recover_bound_job(repo):
    await seed_source(repo)
    await submit(repo)
    with pytest.raises(ValueError, match="another source"):
        await create(repo, ITEMS, batch_id="unrelated", submission_key="batch", thread_id="other", execution_spec={})


@pytest.mark.parametrize("minutes", [59, 61])
async def test_replacement_uses_actual_lease_and_rechecks_expiry_while_waiting(repo, minutes):
    await start(repo)
    now = datetime.now(UTC)
    await mark(repo, "first-run", "interrupted", "orphan_recovered", now - timedelta(minutes=minutes))
    replacement = await claim(repo, now)
    if minutes == 59:
        assert replacement["idempotency_key"].endswith(":replacement")
        assert await repo.finish_bound_dispatch("batch", execution_fence=replacement["execution_fence"], status="waiting", reason="busy")
        assert not await claim(repo, now + timedelta(minutes=2))
    else:
        assert not replacement
    async with repo._sf() as session:
        batch = await session.get(SubagentBatchRow, "batch")
        assert batch.continuation_json["outcome"]["reason"] == "interrupted"
        assert batch.continuation_status == "cancelled"


@pytest.mark.parametrize(
    ("action", "actor", "status", "reason"),
    [
        ("interrupt", None, "interrupted", "gateway_stopped"),
        ("interrupt", "requester", "interrupted", "gateway_stopped"),
        ("interrupt", "unknown", "interrupted", "gateway_stopped"),
        ("rollback", "gateway", "interrupted", "gateway_stopped"),
        ("interrupt", "gateway", "error", "gateway_stopped"),
        ("interrupt", "gateway", "interrupted", "unknown"),
        ("interrupt", "gateway", "error", "orphan_recovered"),
        (None, None, "error", "unknown"),
    ],
)
async def test_conflicting_shutdown_evidence_never_replaces(repo, action, actor, status, reason):
    await start(repo)
    if action:
        async with repo._sf.begin() as session:
            await session.execute(update(RunRow).where(RunRow.run_id == "first-run").values(cancel_action=action, cancel_actor_kind=actor, cancel_requested_at=datetime.now(UTC)))
    await mark(repo, "first-run", status, reason)
    assert not await claim(repo)


async def test_revoked_gateway_shutdown_cannot_repeat_checks(repo):
    await start(repo)
    async with repo._sf.begin() as session:
        run = await session.get(RunRow, "first-run")
        run.cancel_action = "interrupt"
        run.cancel_actor_kind = "gateway"
        run.cancel_requested_at = datetime.now(UTC)
        run.producer_state = "revoked"
    await mark(repo, "first-run", "interrupted", "gateway_stopped")
    assert not await claim(repo)


async def test_second_lost_run_cannot_replace_and_no_final_before_checks_end(repo):
    await start(repo)
    assert not await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))
    await mark(repo, "first-run", "error", lease=None)
    replacement = await claim(repo)
    await admit(repo, replacement, "second-run")
    await mark(repo, "second-run", "error", lease=datetime.now(UTC))
    assert not await claim(repo)
    assert (await repo.get_batch("batch", user_id="owner"))["counts"]["cancelled"] == 2


async def test_concurrent_distinct_proposals_allow_one_and_stale_dispatch_cannot_report(repo):
    await seed_source(repo)
    results = await asyncio.gather(submit(repo, "a"), submit(repo, "b"), return_exceptions=True)
    [winner] = [row["id"] for row in results if isinstance(row, dict)]
    assert sum(isinstance(result, ValueError) for result in results) == 1
    await mark(repo, "run", "success")
    now = datetime.now(UTC)
    expired = await repo.claim_bound_dispatch(winner, lease_owner="old", lease_seconds=1, now=now - timedelta(seconds=10))
    active = await repo.claim_bound_dispatch(winner, lease_owner="new", lease_seconds=120, now=now)
    assert active["execution_fence"]["epoch"] > expired["execution_fence"]["epoch"]
    assert not await repo.finish_bound_dispatch(winner, execution_fence=expired["execution_fence"], status="ended")
    assert await repo.finish_bound_dispatch(winner, execution_fence=active["execution_fence"], status="waiting", reason="busy")


async def test_work_deadline_and_requester_stop_are_terminal(repo):
    await start(repo)
    state = await repo.get_bound_run("batch", **CTX, run_id="first-run", work_seconds=2)
    assert state["unfinished"] == 2
    (check,) = await items(repo, "first-run")
    assert check["batch"]["subagent_type"] == state["subagent_type"] == "general-purpose"
    assert not await repo.timeout_bound_items("batch", **CTX, run_id="first-run", now=state["items_deadline"] - timedelta(seconds=1))
    assert await repo.timeout_bound_items("batch", **CTX, run_id="first-run", now=state["items_deadline"])
    assert not await finish(repo, check["id"], "first-run")
    assert (await repo.get_bound_run("batch", **CTX, run_id="first-run"))["counts"]["cancelled"] == 2
    async with repo._sf.begin() as session:
        await session.execute(update(RunRow).where(RunRow.run_id == "first-run").values(status="interrupted", cancel_requested_at=datetime.now(UTC)))
    assert not await claim(repo)
    assert (await repo.get_batch("batch", user_id="owner"))["continuation_status"] == "cancelled"


@pytest.mark.parametrize("ending", ["active", "published", "drained", "during_cutoff", "incomplete_after_cutoff", "without_siblings"])
async def test_bound_deadline_keeps_interruption_evidence_and_prevents_replay(repo, monkeypatch, ending):
    from types import SimpleNamespace

    from app.subagent_batches import execution

    siblings = [{"key": "passed", "prompt": "Pass"}, {"key": "failed", "prompt": "Fail"}] if ending != "without_siblings" else []
    await seed_source(repo)
    await submit(repo, items=[*siblings, *ITEMS])
    await mark(repo, "run", "success")
    await admit(repo, await claim(repo), "first-run")

    forced_now = None

    class DeadlineClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return forced_now if forced_now is not None else datetime.now(tz)

    monkeypatch.setattr(execution, "datetime", DeadlineClock)
    job = execution.BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id="agent-1")
    ready = asyncio.Event()
    if not siblings:
        ready.set()
    write = repo.finish_bound_item
    timeout = repo.timeout_bound_items
    settled = 0
    cutoff_written = False
    calls = []
    report = {
        "succeeded": True,
        "result": "One earlier write finished.",
        "result_preview": "One earlier write",
        "result_truncated": False,
        "error": None,
        "stop_reason": "model_stream_interrupted",
        "token_usage": {"input_tokens": 2, "output_tokens": 1, "total_tokens": 3},
        "model_name": "offline",
    }

    async def settle(*args, **kwargs):
        nonlocal settled
        saved = await write(*args, **kwargs)
        if saved:
            settled += 1
            if settled == len(siblings):
                ready.set()
        return saved

    monkeypatch.setattr(repo, "finish_bound_item", settle)

    async def retire(*args, **kwargs):
        nonlocal cutoff_written
        receipt = await timeout(*args, **kwargs)
        cutoff_written = True
        return receipt

    monkeypatch.setattr(repo, "timeout_bound_items", retire)

    def snapshot():
        if (ending == "during_cutoff" and not cutoff_written) or (ending == "incomplete_after_cutoff" and cutoff_written):
            return {"token_usage": {"input_tokens": 1, "output_tokens": 0, "total_tokens": 1}}
        return dict(report, stop_reason=None)

    async def helper(item):
        nonlocal forced_now
        key = item["item_key"]
        calls.append(key)
        assert key != "second"
        if key != "first":
            return dict(report, succeeded=key == "passed", stop_reason=None)
        await ready.wait()
        assert job.items_open()
        live = SimpleNamespace(stream_interrupted=ending not in {"published", "drained"})
        job.observe_background_result(item["id"], live, snapshot=None if ending == "without_siblings" else snapshot)
        forced_now = job._deadline
        if ending == "published":
            return report
        try:
            await asyncio.Event().wait()
        finally:
            if ending == "drained":
                current = {row["item_key"]: row for row in await repo.list_items("batch", user_id="owner")}["first"]
                assert current["status"] == "cancelled" and current["stop_reason"] == "time_limit"
                live.stream_interrupted = True

    await asyncio.wait_for(job.run_items(helper, stopped=lambda: False), timeout=5)
    stored = {row["item_key"]: row for row in await repo.list_items("batch", user_id="owner", include_result=True)}
    first, dependent = stored["first"], stored["second"]
    assert (first["status"], first["stop_reason"], first["attempt"]) == ("cancelled", "model_stream_interrupted", 1)
    assert "Not run" not in first["error"]
    assert first["result"] == (report["result"] if siblings else None)
    assert first["token_usage"] == (report["token_usage"] if siblings else None)
    assert (dependent["status"], dependent["stop_reason"], dependent["attempt"]) == ("cancelled", "time_limit", 0)
    assert set(calls) == {"first", *(item["key"] for item in siblings)}
    assert job.deadline_summary == {"succeeded": int(bool(siblings)), "failed": int(bool(siblings)), "timed_out_item_positions": [len(siblings), len(siblings) + 1]}
    await mark(repo, "first-run", "error", lease=datetime.now(UTC))
    assert not await claim(repo)


async def test_bound_deadline_does_not_store_another_lease_evidence(repo):
    await start(repo)
    identity = dict(**CTX, run_id="first-run")
    (item,) = await items(repo, "first-run")
    state = await repo.get_bound_run("batch", **identity)
    supplied = {item["id"]: {"result": "An earlier worker's report"}}
    assert not await repo.timeout_bound_items("batch", **{**identity, "run_id": "old-run"}, now=state["items_deadline"], lease_owner="execution", interrupted_items=supplied)
    receipt = await repo.timeout_bound_items("batch", **identity, now=state["items_deadline"], lease_owner="old-lease", interrupted_items=supplied)
    assert receipt and not receipt.owned_items
    assert await repo.record_bound_deadline_interruptions("batch", **identity, receipt=receipt, interrupted_items=supplied)
    expired, _ = await repo.list_items("batch", user_id="owner", include_result=True)
    assert (expired["status"], expired["stop_reason"], expired["result"]) == ("cancelled", "time_limit", None)


@pytest.mark.parametrize("source", [False, True])
@pytest.mark.parametrize("actor", ["owner", "manager"])
async def test_first_accepted_web_stop_keeps_its_attribution(repo, source, actor):
    if source:
        await seed_source(repo)
        await submit(repo)
        run_id = "run"
    else:
        await start(repo)
        run_id = "first-run"
        (saved,) = await items(repo, run_id)
        assert await finish(repo, saved["id"], run_id)
    runs = RunRepository(repo._sf)
    assert await runs.request_cancel(run_id, action="interrupt", requested_by=actor) == "interrupt"
    other = "manager" if actor == "owner" else "owner"
    assert await runs.request_cancel(run_id, action="rollback", requested_by=other) == "interrupt"
    await mark(repo, run_id, "interrupted")
    assert not await claim(repo)
    batch = await repo.get_batch("batch", user_id="owner")
    assert batch["follow_up"] == {"state": "ended", "reason": "stopped_by_requester" if actor == "owner" else "stopped_by_manager", "finished": 0 if source else 1, "total": 2}
    assert batch["controls"] == []


@pytest.mark.parametrize("first", ["manager", "panel", "legacy"])
async def test_panel_and_conversation_stop_keep_the_first_accepted_disposition(repo, first):
    await start(repo)
    runs = RunRepository(repo._sf)
    if first in {"manager", "legacy"}:
        await runs.request_cancel("first-run", action="interrupt", requested_by="manager" if first == "manager" else None)
    batch = await repo.cancel_bound_batch("batch", user_id="owner", reason="stopped_by_requester")
    if first == "panel":
        await runs.request_cancel("first-run", action="interrupt", requested_by="manager")
    await mark(repo, "first-run", "interrupted")
    assert not await claim(repo)
    reasons = {"manager": "stopped_by_manager", "panel": "stopped_by_requester", "legacy": "cancelled"}
    expected = {"state": "ended", "reason": reasons[first], "finished": 0, "total": 2}
    assert batch["follow_up"] == expected
    assert (await repo.get_batch("batch", user_id="owner"))["follow_up"] == expected


async def test_stop_after_the_run_ends_does_not_relabel_a_lost_final_reply(repo):
    await start(repo)
    for _ in range(2):
        (check,) = await items(repo, "first-run")
        assert await finish(repo, check["id"], "first-run")
    assert await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))
    await mark(repo, "first-run", "interrupted", "gateway_stopped")
    assert await RunRepository(repo._sf).request_cancel("first-run", action="interrupt", requested_by="manager") is None
    await repo.cancel_bound_batch("batch", user_id="owner", reason="stopped_by_requester")
    assert not await claim(repo)
    assert (await repo.get_batch("batch", user_id="owner"))["follow_up"] == {"state": "ended", "reason": "interrupted", "finished": 2, "total": 2}


@pytest.mark.parametrize("final_recorded", [False, True])
async def test_work_timeout_preserves_partial_results_for_the_one_final_reply(repo, final_recorded):
    await start(repo)
    run = dict(**CTX, run_id="first-run")
    (first,) = await items(repo, "first-run")
    assert await finish(repo, first["id"], "first-run")
    (second,) = await items(repo, "first-run")
    state = await repo.get_bound_run("batch", **run)
    assert await repo.timeout_bound_items("batch", **run, now=state["items_deadline"])
    assert not await finish(repo, second["id"], "first-run")
    assert (await repo.get_bound_run("batch", **run))["timed_out_positions"] == [1]
    saved, expired = await repo.list_items("batch", user_id="owner", include_result=True)
    assert (saved["status"], saved["result"]) == ("succeeded", "checked")
    assert (expired["status"], expired["result"], expired["stop_reason"], expired["error"]) == ("cancelled", None, "time_limit", "Not run: time limit.")
    assert (await repo.get_batch("batch", user_id="owner"))["follow_up"] == {"state": "working", "finished": 1, "total": 2, "timed_out": 1}
    assert await repo.begin_bound_final("batch", **run, now=state["items_deadline"])
    assert not await repo.begin_bound_final("batch", **run, now=state["items_deadline"])
    if final_recorded:
        await record_reply(repo, content="One check completed; the other reached its time limit.")
    await mark(repo, "first-run", "success")
    assert not await claim(repo)
    reason = "completed" if final_recorded else "interrupted"
    async with repo._sf() as session:
        outcome = (await session.get(SubagentBatchRow, "batch")).continuation_json["outcome"]
    assert outcome == {"version": 1, "reason": reason, "finished": 1, "total": 2}
    expected = {"state": "done"} if final_recorded else {"state": "ended", "reason": reason}
    assert (await repo.get_batch("batch", user_id="owner"))["follow_up"] == {**expected, "finished": 1, "total": 2, "timed_out": 1}


@pytest.mark.parametrize("final_state", ["lost", "done", "live"])
async def test_disabled_startup_closes_only_lost_or_completed_final(repo, final_state):
    from app.subagent_batches.recovery import recover_unavailable_batches

    await start(repo)
    for _ in ITEMS:
        (check,) = await items(repo, "first-run")
        assert await finish(repo, check["id"], "first-run")
    assert await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))
    if final_state == "lost":
        await mark(repo, "first-run", "interrupted", "orphan_recovered", datetime.now(UTC) - timedelta(hours=2))
    elif final_state == "done":
        await record_reply(repo)
        await mark(repo, "first-run", "success")
    await recover_unavailable_batches(repo)
    records = await repo.list_items("batch", user_id="owner", include_result=True)
    assert [record["result"] for record in records] == ["checked", "checked"]
    async with repo._sf() as session:
        batch = await session.get(SubagentBatchRow, "batch")
        assert batch.status == "completed"
        if final_state == "live":
            assert batch.continuation_status == "dispatched" and "outcome" not in batch.continuation_json
        else:
            assert batch.continuation_json["outcome"]["reason"] == ("interrupted" if final_state == "lost" else "completed")
            assert batch.continuation_status == ("cancelled" if final_state == "lost" else "dispatched")


async def test_only_native_fence_can_admit_and_all_finished_without_final_is_not_replaced(repo):
    from deerflow_extension_api.agent_runs import ExecutionFence

    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    dispatch = await claim(repo)
    with pytest.raises(ConflictError):
        await RunRepository(repo._sf, on_thread_admission=advance_thread_generation).create_thread_operation_atomic(
            "ordinary-request",
            **CTX,
            owner_worker_id="host",
            lease_expires_at=None,
            execution_fence=ExecutionFence(**dispatch["execution_fence"]),
            idempotency_key=dispatch["idempotency_key"],
            metadata={"deerflow_origin": {"kind": "subagent_batch"}, "agent_instance_id": "agent-1"},
        )
    await admit(repo, dispatch, "first-run")
    for _ in ITEMS:
        (check,) = await items(repo, "first-run")
        assert await finish(repo, check["id"], "first-run")
    await mark(repo, "first-run", "error", lease=datetime.now(UTC))
    assert not await claim(repo)
    assert not await repo.get_bound_run("batch", **CTX, run_id="first-run")
    async with repo._sf() as session:
        batch = await session.get(SubagentBatchRow, "batch")
        assert batch.continuation_json["outcome"] == {"version": 1, "reason": "interrupted", "finished": 2, "total": 2}
        assert not await session.get(RunRow, "ordinary-request")


@pytest.mark.parametrize(
    ("witness", "run_status", "reason"),
    [
        ("empty", "success", "interrupted"),
        ("tool", "success", "interrupted"),
        ("hidden", "success", "interrupted"),
        ("other-run", "success", "interrupted"),
        ("helper", "success", "interrupted"),
        ("visible", "interrupted", "completed"),
    ],
)
async def test_reconciliation_requires_the_actual_final_reply(repo, witness, run_status, reason):
    await start(repo)
    for _ in ITEMS:
        (check,) = await items(repo, "first-run")
        assert await finish(repo, check["id"], "first-run")
    assert await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))
    if witness == "tool":
        await record_reply(repo, tool_calls=[{"id": "call", "name": "lookup", "args": {}}])
    elif witness == "hidden":
        await record_reply(repo, additional_kwargs={"hide_from_ui": True})
    elif witness == "other-run":
        await record_reply(repo, run="other")
    elif witness == "helper":
        await record_reply(repo, caller="subagent:general")
    elif witness == "visible":
        await record_reply(repo)
    await mark(repo, "first-run", run_status, "gateway_stopped" if run_status == "interrupted" else None)
    assert not await claim(repo)
    async with repo._sf() as session:
        batch = await session.get(SubagentBatchRow, "batch")
        assert batch.continuation_json["outcome"]["reason"] == reason and batch.status == "completed"


async def test_generation_refuses_racing_other_owner_even_after_completed_run_is_deleted(repo):
    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    held = await claim(repo)
    runs = RunRepository(repo._sf, on_thread_admission=advance_thread_generation)
    peer = dict(thread_id="thread", user_id="manager", owner_worker_id="other-host", lease_expires_at=(datetime.now(UTC) + timedelta(minutes=3)).isoformat())
    await runs.create_thread_operation_atomic("competing", **peer)
    assert not await claim(repo)
    assert await runs.update_status("competing", "success", owner_worker_id="other-host")
    await runs.delete("competing", user_id="manager")
    with pytest.raises(ConflictError):
        await admit(repo, held, "stale")
    assert not await repo.finish_bound_dispatch("batch", execution_fence=held["execution_fence"], status="ended", reason="late decision")
    fresh = await claim(repo)
    with pytest.raises(ConflictError):
        await admit(repo, {**fresh, "thread_generation": ""}, "missing-generation")
    assert held["thread_generation"] != fresh["thread_generation"]
    await runs.create_thread_operation_atomic("unrelated", **{**peer, "thread_id": "another-thread"})
    await admit(repo, fresh, "first-run")


async def test_live_generation_and_replayed_foreign_admissions(repo):
    from deerflow.persistence.run.sql import RunIdempotencyConflict

    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    runs = RunRepository(repo._sf, on_thread_admission=advance_thread_generation)
    peer = dict(thread_id="thread", user_id="manager", owner_worker_id="other-host", lease_expires_at=(datetime.now(UTC) + timedelta(minutes=3)).isoformat(), idempotency_key="request")
    await runs.create_thread_operation_atomic("competing", **peer)
    assert not await claim(repo)
    assert await runs.update_status("competing", "success", owner_worker_id="other-host")
    held = await claim(repo)
    with pytest.raises(RunIdempotencyConflict):
        await runs.create_thread_operation_atomic("replay", **peer)
    await admit(repo, held, "first-run")


@pytest.mark.parametrize(
    ("proof", "stop_reason"),
    [
        ({}, "model_stream_interrupted"),
        ({"additional_kwargs": {"model_length_termination": {"detector": "stream_truncated_tool_call"}}}, None),
        ({"response_metadata": {"stream_truncated": True}}, "gateway_stopped"),
        ({"content": [{"type": "text", "text": "I'll check."}, {"type": "function_call", "name": "check", "arguments": "{}"}]}, None),
    ],
)
async def test_interrupted_final_reply_cannot_complete_a_batch(repo, proof, stop_reason):
    await start(repo)
    for _ in ITEMS:
        (check,) = await items(repo, "first-run")
        assert await finish(repo, check["id"], "first-run")
    assert await repo.begin_bound_final("batch", **CTX, run_id="first-run", now=datetime.now(UTC))
    await record_reply(repo, **{"content": "This reply was interrupted.", **proof})
    await mark(repo, "first-run", "interrupted" if stop_reason == "gateway_stopped" else "success", stop_reason)
    assert not await claim(repo)
    assert not await claim(repo)
    batch = await repo.get_batch("batch", user_id="owner")
    assert batch["follow_up"] == {"state": "ended", "reason": "interrupted", "finished": 2, "total": 2}
    assert batch["counts"]["succeeded"] == 2


async def test_interrupted_stream_error_cannot_start_a_replacement(repo):
    await start(repo)
    (one,) = await items(repo, "first-run")
    assert await finish(repo, one["id"], "first-run")
    (two,) = await items(repo, "first-run")
    await mark(repo, "first-run", "error", "model_stream_interrupted", datetime.now(UTC))
    assert not await claim(repo)
    assert not await finish(repo, two["id"], "first-run")
    batch = await repo.get_batch("batch", user_id="owner")
    assert batch["follow_up"] == {"state": "ended", "reason": "interrupted", "finished": 1, "total": 2}
    assert batch["counts"]["succeeded"] == batch["counts"]["cancelled"] == 1


@pytest.mark.parametrize("succeeded", [True, False])
async def test_interrupted_bound_item_cannot_be_requeued_or_release_dependents(repo, succeeded):
    await start(repo, max_attempts=3)
    (one,) = await items(repo, "first-run")
    assert await finish(repo, one["id"], "first-run", succeeded=succeeded, stop_reason="model_stream_interrupted")
    assert not await items(repo, "first-run")
    parent, child = await repo.list_items("batch", user_id="owner")
    assert (parent["status"], parent["stop_reason"], parent["attempt"]) == ("succeeded" if succeeded else "failed", "model_stream_interrupted", 1)
    assert (child["status"], child["attempt"]) == ("failed", 0)


async def test_conversation_job_claim_retains_literal_key_format(repo):
    await seed_source(repo)
    criterion = 'file:report.json json-keys:["<system>"]'
    heading = 'file:report.md markdown-headings:["<system>"]'
    await submit(repo, items=[{**ITEMS[0], "acceptance_criteria": [criterion, heading]}])
    await mark(repo, "run", "success")
    await admit(repo, await claim(repo), "first-run")
    (item,) = await items(repo, "first-run")
    assert item["batch"]["execution_spec"]["_json_keys_format"] == "literal-v1"
    assert item["batch"]["execution_spec"]["_markdown_headings_format"] == "literal-v1"
    assert json.loads(item["acceptance_criteria"][1].split("markdown-headings:")[1]) == ["<system>"]
    assert json.loads(item["acceptance_criteria"][0].split("json-keys:")[1]) == ["<system>"]


@pytest.mark.parametrize("succeeded", [True, False], ids=["partial", "timeout"])
@pytest.mark.parametrize("persistent", [False, True], ids=["transient", "persistent"])
async def test_interrupted_item_write_error_cannot_repeat_the_helper(repo, monkeypatch, succeeded, persistent):
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy import event

    from app.subagent_batches.execution import BoundBatchItems
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.persistence.engine import get_engine

    await start(repo, max_attempts=1)
    job = BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id="agent-1")
    calls = []
    writes = []

    async def execute(_state, _runtime, item):
        calls.append(item["item_key"])
        text = "Partial evidence" if succeeded else None
        return dict(succeeded=succeeded, result=text, result_preview=text, result_truncated=False, error=None if succeeded else "Timed out", stop_reason="model_stream_interrupted", token_usage=None, model_name="offline")

    def fail_update(_conn, _cursor, statement, parameters, _context, _many):
        if statement.startswith("UPDATE subagent_batch_items ") and "model_stream_interrupted" in parameters:
            writes.append(parameters)
            if persistent or len(writes) == 1:
                raise RuntimeError("item settlement unavailable")

    middleware = InstanceAuthorityMiddleware(lead=True)
    runtime = SimpleNamespace(context={})
    environment = SimpleNamespace(bound_batch_items=job, run_record=SimpleNamespace(ownership_lost=False, abort_event=asyncio.Event()))
    monkeypatch.setattr(middleware, "_bound_environment", lambda: environment)
    monkeypatch.setattr(middleware, "_validate_async", AsyncMock())
    monkeypatch.setattr(import_module("deerflow.tools.builtins.task_tool"), "execute_bound_item", execute)
    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", fail_update)
    try:
        try:
            await middleware.abefore_model({}, runtime)
        except RuntimeError as exc:
            assert persistent and str(exc) == "item settlement unavailable"
    finally:
        event.remove(engine, "before_cursor_execute", fail_update)

    # Simulate the worker's ordinary error settlement even if the final lead
    # model would fail after a successful retry of the evidence write.
    await mark(repo, "first-run", "error", runtime.context.get("stop_reason"), datetime.now(UTC))
    replacement = await claim(repo)
    if replacement:
        await admit(repo, replacement, "second-run")
        assert not await items(repo, "second-run")
    assert not replacement
    assert calls == ["first"]
    assert len(writes) == 2 and writes[0] == writes[1]
    first, dependent = await repo.list_items("batch", user_id="owner", include_result=True)
    assert (first["attempt"], dependent["attempt"]) == (1, 0)
    if persistent:
        assert runtime.context["stop_reason"] == "model_stream_interrupted"
        assert first["status"] == dependent["status"] == "cancelled"
    else:
        assert "stop_reason" not in runtime.context
        assert first["stop_reason"] == "model_stream_interrupted"
        assert first["status"] == ("succeeded" if succeeded else "failed")
        assert first["result"] == ("Partial evidence" if succeeded else None)
        assert first["error"] == (None if succeeded else "Timed out")
        assert dependent["status"] == "failed"


async def test_interrupted_write_with_lost_commit_response_keeps_original_result(repo, monkeypatch):
    from app.subagent_batches.execution import BoundBatchItems

    await start(repo)
    job = BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id="agent-1")
    settle = repo.finish_bound_item
    attempts = []

    async def execute(_item):
        return dict(succeeded=True, result="Partial", result_preview="Partial", result_truncated=False, error=None, stop_reason="model_stream_interrupted", token_usage=None, model_name="offline")

    async def lose_reply(*args, **kwargs):
        committed = await settle(*args, **kwargs)
        attempts.append((args, kwargs, committed))
        if committed:
            raise RuntimeError("lost response")
        return committed

    monkeypatch.setattr(repo, "finish_bound_item", lose_reply)
    with pytest.raises(RuntimeError, match="conversation job was interrupted"):
        await job.run_items(execute, stopped=lambda: False)
    assert [attempt[2] for attempt in attempts] == [True, False]
    assert attempts[0][:2] == attempts[1][:2]
    first, dependent = await repo.list_items("batch", user_id="owner", include_result=True)
    assert (first["attempt"], first["result"], first["stop_reason"]) == (1, "Partial", "model_stream_interrupted")
    assert (dependent["status"], dependent["attempt"]) == ("failed", 0)


@pytest.mark.parametrize(
    ("failure", "suspension"),
    [(failure, suspension) for failure in ("poll", "sibling") for suspension in ("sleep", "acceptance", "closing")] + [("lookup", "timeout"), ("lookup", "recovered")],
)
async def test_interrupted_background_item_survives_poller_cancellation(repo, real_executor, monkeypatch, failure, suspension):
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from test_agent_execution_runtime import execution
    from test_task_tool_core_logic import _make_runtime, _make_subagent_config

    from app.subagent_batches.execution import BoundBatchItems
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.config.app_config import AppConfig
    from deerflow.subagents.executor import SubagentResult, SubagentStatus

    await seed_source(repo)
    specs = [{**ITEMS[0], "acceptance_criteria": ["file:report.txt"]}]
    if failure == "sibling":
        specs.append({"key": "sibling", "prompt": "B"})
    await submit(repo, items=specs)
    await mark(repo, "run", "success")
    await admit(repo, await claim(repo), "first-run")

    job = BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id="agent-1")
    employee = execution()
    runtime = _make_runtime(app_config=AppConfig.model_construct(models=[SimpleNamespace(name="ark-model")]))
    runtime.context[AGENT_EXECUTION_CONTEXT_KEY] = employee
    runtime.stream_writer = runtime.store = None
    environment = SimpleNamespace(execution=employee, provider=object(), bound_batch_items=job, run_record=SimpleNamespace(ownership_lost=False, abort_event=asyncio.Event()))
    monkeypatch.setattr("deerflow.agent_instances.runtime.current_environment", lambda: environment)
    monkeypatch.setattr("deerflow.agent_instances.runtime.instance_tools", lambda tools: tools)
    monkeypatch.setattr(AgentExecution, "validate", AsyncMock())
    monkeypatch.setattr("langgraph.config.get_config", lambda: runtime.config)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
    tool = import_module("deerflow.tools.builtins.task_tool")
    monkeypatch.setattr(tool, "get_subagent_config", lambda *args, **kwargs: _make_subagent_config())
    monkeypatch.setattr(tool, "get_available_subagent_names", lambda **kwargs: ["general-purpose"])
    monkeypatch.setattr(tool, "get_stream_writer", lambda: lambda _: None)
    registry = {}
    ready = asyncio.Event()

    def launch(prompt, task_id):
        assert prompt == "A"
        result = registry[task_id] = SubagentResult(task_id, "trace", SubagentStatus.RUNNING)

        def complete():
            if suspension == "closing":
                # The guard has fired but the worker is stuck closing a stream.
                context = real_executor._SubagentContext(result._stream_interrupted)
                context["stop_reason"] = "model_stream_interrupted"
                ready.set()
                return
            assert result.try_set_terminal(SubagentStatus.COMPLETED, result="Partial", stop_reason="model_stream_interrupted")
            result.execution_done_event.set()
            if suspension == "sleep":
                ready.set()

        if suspension in {"timeout", "recovered"}:
            return task_id
        if suspension != "acceptance":
            asyncio.get_running_loop().call_soon(complete)
        else:
            complete()
        return task_id

    async def acceptance(*args, **kwargs):
        assert suspension == "acceptance" and not registry
        ready.set()
        await asyncio.Event().wait()

    if suspension == "closing":
        monkeypatch.setattr(tool, "_UNEXPECTED_EXIT_GRACE_SECONDS", 0)
    if suspension in {"closing", "recovered"}:
        monkeypatch.setattr(tool, "_schedule_deferred_subagent_cleanup", lambda *args: registry.clear())
    monkeypatch.setattr(tool, "SubagentStatus", real_executor.SubagentStatus)
    monkeypatch.setattr(tool, "SubagentExecutor", lambda **kwargs: SimpleNamespace(execute_async=launch))

    reads = 0

    def lookup(task_id):
        nonlocal reads
        reads += 1
        result = registry.get(task_id)
        if failure == "lookup" and reads == 1:
            raise RuntimeError("initial lookup failed")
        if suspension == "recovered" and reads == 2:
            raise RuntimeError("first cleanup lookup failed")
        return result

    def cancel(task_id):
        result = registry[task_id]
        if suspension == "recovered":
            assert result.try_set_terminal(SubagentStatus.COMPLETED, result="Partial", stop_reason="model_stream_interrupted")
            result.execution_done_event.set()
            ready.set()
            return
        assert result.try_set_terminal(SubagentStatus.TIMED_OUT, error="deadline")

        def close():
            context = real_executor._SubagentContext(result._stream_interrupted)
            context["stop_reason"] = "model_stream_interrupted"
            result.execution_done_event.set()
            ready.set()

        asyncio.get_running_loop().call_later(0.025, close)

    if failure == "lookup":
        monkeypatch.setattr(tool, "request_cancel_background_task", cancel)
    monkeypatch.setattr(tool, "get_background_task_result", lookup)
    monkeypatch.setattr(tool, "cleanup_background_task", registry.pop)
    monkeypatch.setattr(tool, "check_acceptance_criteria_async", acceptance)
    original_execute = tool.execute_bound_item
    original_read = repo.get_bound_run

    async def execute(state, runtime, item):
        if item["item_key"] == "sibling":
            await ready.wait()
            return {"succeeded": True}
        return await original_execute(state, runtime, item)

    async def read(*args, **kwargs):
        if failure == "poll" and ready.is_set():
            raise RuntimeError("job read failed")
        return await original_read(*args, **kwargs)

    monkeypatch.setattr(tool, "execute_bound_item", execute)
    monkeypatch.setattr(repo, "get_bound_run", read)
    monkeypatch.setattr(repo, "finish_bound_item", AsyncMock(side_effect=RuntimeError("sibling write failed")))
    expected = {"poll": "job read failed", "sibling": "sibling write failed", "lookup": "initial lookup failed"}
    with pytest.raises(RuntimeError, match=expected[failure]):
        await asyncio.wait_for(InstanceAuthorityMiddleware(lead=True).abefore_model(runtime.state, runtime), timeout=8)
    await asyncio.wait_for(ready.wait(), timeout=1)
    assert not registry
    await mark(repo, "first-run", "error", runtime.context.get("stop_reason"), datetime.now(UTC))
    replacement = await claim(repo)
    if replacement:
        await admit(repo, replacement, "second-run")
        assert not await items(repo, "second-run")
    assert not replacement
    assert runtime.context["stop_reason"] == "model_stream_interrupted"


@pytest.mark.parametrize("admission_started", [False, True])
async def test_shutdown_returns_only_unstarted_conversation_dispatch(repo, monkeypatch, admission_started):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.subagent_batches.continuation import BatchContinuations
    from deerflow.config.subagent_batches_config import SubagentBatchesConfig
    from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
    from deerflow.subagents.batch_service import SubagentBatchService

    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    ready, release = asyncio.Event(), asyncio.Event()
    host = BatchContinuations(SimpleNamespace(state=SimpleNamespace(subagent_batch_repo=repo)), agent_enabled=True)
    held = []

    async def claim_jobs(**kwargs):
        held.extend(await host.claim_agent_jobs(**kwargs))
        if not admission_started:
            ready.set()
            await release.wait()
        return held

    async def dispatch(batch):
        ready.set()
        await release.wait()

    service = SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig(), claim_agent_jobs=claim_jobs, dispatch_continuation=AsyncMock(side_effect=dispatch))
    monkeypatch.setattr(repo, "claim_items", AsyncMock(return_value=[]))
    monkeypatch.setattr(repo, "finish_continuation", AsyncMock())
    try:
        await service.start()
        await asyncio.wait_for(ready.wait(), timeout=5)
        stop = asyncio.create_task(service.stop())
        await asyncio.wait_for(service._stop.wait(), timeout=5)
    finally:
        release.set()
        await asyncio.wait_for(service.stop(), timeout=5)
    await stop
    assert len(held) == 1
    repo.finish_continuation.assert_not_awaited()
    if admission_started:
        service._dispatch_continuation.assert_awaited_once()
        assert await claim(repo, owner="next") is None
    else:
        repo.claim_items.assert_not_awaited()
        service._dispatch_continuation.assert_not_awaited()
        replacement = await claim(repo, owner="next")
        assert replacement is not None
        # The waiting decision invalidates one epoch and the next claim advances it again.
        assert replacement["execution_fence"]["epoch"] == held[0]["execution_fence"]["epoch"] + 2
        assert not await repo.finish_bound_dispatch("batch", execution_fence=held[0]["execution_fence"], status="ended")


@pytest.mark.parametrize("after_poll", [False, True], ids=["before-settlement", "during-cleanup"])
async def test_bound_timeout_checks_the_live_interruption_before_releasing_the_item(repo, real_executor, after_poll):
    from app.subagent_batches.execution import BoundBatchItems

    await start(repo, max_attempts=3)
    job = BoundBatchItems(repo, "batch", "first-run", **CTX, instance_id="agent-1")
    runs = []

    async def execute(item):
        runs.append(item["id"])
        result = real_executor.SubagentResult(item["id"], "trace", real_executor.SubagentStatus.RUNNING)
        from deerflow.tools.builtins.task_tool import _summarize_usage

        def snapshot():
            return dict(result="One receipt matched.", result_preview="One receipt", result_truncated=True, result_artifact={"report": "source"}, token_usage=_summarize_usage(result.token_usage_records))

        job.observe_background_result(item["id"], result, snapshot=snapshot)
        assert result.try_set_terminal(real_executor.SubagentStatus.TIMED_OUT, error="deadline")
        outcome = dict(succeeded=False, result=None, result_preview=None, result_truncated=False, error=result.error, stop_reason=result.stop_reason, token_usage=None, model_name="offline")

        def close():
            context = real_executor._SubagentContext(result._stream_interrupted)
            context["stop_reason"] = "model_stream_interrupted"
            result.update_token_usage_records([{"input_tokens": 31, "output_tokens": 10, "total_tokens": 41}])
            result.execution_done_event.set()

        if after_poll:
            asyncio.get_running_loop().call_later(0.025, close)
        else:
            close()
        return outcome

    await asyncio.wait_for(job.run_items(execute, stopped=lambda: False), timeout=3)
    first, dependent = await repo.list_items("batch", user_id="owner", include_result=True)
    assert len(runs) == 1
    assert (first["result"], first["result_preview"], first["result_truncated"], first["result_artifact"]) == ("One receipt matched.", "One receipt", True, {"report": "source"})
    assert (first["attempt"], first["error"], first["stop_reason"]) == (1, "deadline", "model_stream_interrupted")
    assert first["token_usage"] == {"input_tokens": 31, "output_tokens": 10, "total_tokens": 41}
    assert (dependent["status"], dependent["attempt"]) == ("failed", 0)


@pytest.mark.parametrize(
    "ending",
    [
        "guarded",
        "late",
        "poller",
        "slow-close",
        "slow-close-requester",
        "slow-close-lost",
        "fast-close",
        "fast-close-requester",
        "fast-close-lost",
        "ordinary",
        "requester",
        "remote-requester",
        "lost",
        "revoked",
        "no-journal",
        "ordinary-no-journal",
        "ordinary-before-peer",
        "ordinary-lost-ack",
        "peer-anonymous",
        "peer-manager",
        "peer-rollback",
    ],
)
async def test_bound_worker_shutdown_preserves_interruption_before_recovery(repo, real_executor, monkeypatch, ending):
    from dataclasses import replace
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from test_agent_execution_runtime import execution
    from test_batch_rag_evidence import retrieval

    from app.subagent_batches.execution import BoundBatchItems
    from deerflow.agent_instances import runtime
    from deerflow.agent_instances.conversations import AgentExecution, ConnectionOrigin
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.config.app_config import AppConfig
    from deerflow.config.run_ownership_config import RunOwnershipConfig
    from deerflow.persistence.subagent_batches.bound import BoundBatchExecutionFence
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.runtime.runs.worker import RunContext, run_agent
    from deerflow.runtime.stream_bridge import MemoryStreamBridge

    original = execution()
    monkeypatch.setitem(KNOWN, "instance_id", original.instance.id)
    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    dispatch = await claim(repo)
    runs = RunRepository(repo._sf, on_thread_admission=advance_thread_generation)
    manager = RunManager(store=runs, worker_id="host", run_ownership_config=RunOwnershipConfig(heartbeat_enabled=True))
    record = await manager.create_or_reject(
        **CTX,
        run_id="first-run",
        execution_fence=BoundBatchExecutionFence(**dispatch["execution_fence"], scope=KNOWN, thread_incarnation="inc", thread_generation=dispatch["thread_generation"]),
        metadata={"deerflow_origin": {"kind": "subagent_batch"}, "agent_instance_id": original.instance.id},
        idempotency_key=dispatch["idempotency_key"],
        kwargs={"agent_job_id": "batch"},
    )
    job = BoundBatchItems(repo, "batch", record.run_id, **CTX, instance_id=original.instance.id)
    employee = replace(
        original,
        authority=SimpleNamespace(instances=SimpleNamespace(residents=None), update_run_metadata=AsyncMock()),
        requester=replace(original.requester, subject_id=job.user_id),
        thread_id=job.thread_id,
        connection_origin=ConnectionOrigin("batch_followup"),
    )
    config = AppConfig(models=[{"name": "offline", "model": "offline", "use": "langchain_openai:ChatOpenAI"}], sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"})
    provider = runtime.InstanceSandboxProvider(employee, SimpleNamespace(id="d" * 32), app_config=config, skill_revision="local")
    provider.close = Mock()
    monkeypatch.setattr(runtime, "prepare_environment", AsyncMock(return_value=provider))
    monkeypatch.setattr(AgentExecution, "validate", AsyncMock())
    ready = asyncio.Event()

    async def execute(_state, _runtime, item):
        result = real_executor.SubagentResult(item["id"], "trace", real_executor.SubagentStatus.RUNNING)
        job.observe_background_result(item["id"], result)
        assert result.try_set_terminal(real_executor.SubagentStatus.TIMED_OUT, error="deadline")

        def close():
            if not ending.startswith(("ordinary", "peer-")):
                context = real_executor._SubagentContext(result._stream_interrupted)
                context["stop_reason"] = "model_stream_interrupted"
            result.execution_done_event.set()

        if ending != "late":
            close()
        ready.set()
        try:
            await asyncio.Event().wait()
        finally:
            if ending == "late":
                asyncio.get_running_loop().call_later(0.025, close)

    tool = import_module("deerflow.tools.builtins.task_tool")
    acknowledged = ending.startswith("fast-close")
    partial_report = ending.startswith(("slow-close", "fast-close"))
    if ending == "poller" or partial_report:
        from test_task_tool_core_logic import _make_subagent_config

        holder = real_executor.SubagentResult("helper", "trace", real_executor.SubagentStatus.RUNNING)
        report, holder.ai_messages = retrieval()
        report = report.strip()
        source = holder.ai_messages[0]["artifact"]["knowledge_sources"]["sources"][0]

        def publish_partial():
            holder.capture_interrupted_reply(AIMessage(content=report), "Interrupted before the check finished.")
            holder.update_token_usage_records([{"input_tokens": 31, "output_tokens": 10, "total_tokens": 41}])

        def lookup(execution_id):
            assert execution_id == holder.task_id
            if partial_report and ending not in {"slow-close", "fast-close"} and not ready.is_set():
                publish_partial()
            ready.set()
            return holder

        def cancel(execution_id):
            assert execution_id == holder.task_id
            if partial_report:
                # Transport cleanup is still running after the model stops.
                publish_partial()
                if acknowledged and not holder.execution_done_event.is_set():
                    assert holder.try_set_terminal(real_executor.SubagentStatus.CANCELLED, error="Cancelled by user")
                    holder.execution_done_event.set()
                return

            def close():
                context = real_executor._SubagentContext(holder._stream_interrupted)
                context["stop_reason"] = "model_stream_interrupted"
                assert holder.try_set_terminal(real_executor.SubagentStatus.CANCELLED, error="Stopped")
                holder.execution_done_event.set()

            asyncio.get_running_loop().call_later(0.025, close)

        monkeypatch.setattr("deerflow.agent_instances.runtime.instance_tools", lambda tools: tools)
        monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
        monkeypatch.setattr(tool, "get_subagent_config", lambda *args, **kwargs: _make_subagent_config())
        monkeypatch.setattr(tool, "get_available_subagent_names", lambda **kwargs: ["general-purpose"])
        monkeypatch.setattr(tool, "SubagentStatus", real_executor.SubagentStatus)
        monkeypatch.setattr(tool, "SubagentExecutor", lambda **kwargs: SimpleNamespace(execute_async=lambda prompt, task_id: holder.task_id))
        monkeypatch.setattr(tool, "get_background_task_result", lookup)
        monkeypatch.setattr(tool, "request_cancel_background_task", cancel)
        cleanup, deferred = Mock(), Mock()
        monkeypatch.setattr(tool, "cleanup_background_task", cleanup)
        monkeypatch.setattr(tool, "_schedule_deferred_subagent_cleanup", deferred)
    else:
        monkeypatch.setattr(tool, "execute_bound_item", execute)

    def factory(**_kwargs):
        return create_agent(model=FakeMessagesListChatModel(responses=[]), middleware=[InstanceAuthorityMiddleware(lead=True)])

    ctx = RunContext(checkpointer=None, event_store=None if ending.endswith("no-journal") else MemoryRunEventStore(), app_config=config, agent_execution=employee, bound_batch_items=job)
    record.task = asyncio.create_task(run_agent(MemoryStreamBridge(), manager, record, ctx=ctx, agent_factory=factory, graph_input={"messages": [{"role": "user", "content": "Check files"}]}, config={}))
    race_shutdown = ending.startswith("peer-") or ending in {"ordinary-before-peer", "ordinary-lost-ack"}
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
        if ending in {"requester", "slow-close-requester", "fast-close-requester"}:
            await manager.cancel(record.run_id, requested_by=job.user_id)
            await asyncio.gather(record.task, return_exceptions=True)
        elif ending == "remote-requester":
            assert await runs.request_cancel(record.run_id, action="interrupt", requested_by=job.user_id) == "interrupt"
        elif race_shutdown:
            # Interleave an independent writer after shutdown's snapshot,
            # immediately before or after the worker's first-action CAS.
            peer = RunRepository(repo._sf)
            request = runs.request_cancel
            interleaved = []

            async def race(run_id, **kwargs):
                if ending.startswith("peer-"):
                    action = "rollback" if ending == "peer-rollback" else "interrupt"
                    actor = "manager" if ending == "peer-manager" else None
                    interleaved.append(await peer.request_cancel(run_id, action=action, requested_by=actor))
                winner = await request(run_id, **kwargs)
                if ending == "ordinary-before-peer":
                    interleaved.append(await peer.request_cancel(run_id, action="rollback", requested_by=job.user_id))
                if ending == "ordinary-lost-ack":
                    interleaved.append(winner.action)
                    raise OSError("lost shutdown response")
                return winner

            monkeypatch.setattr(runs, "request_cancel", race)
        elif ending == "revoked":
            # Another authority has already closed and revoked this producer.
            async with repo._sf.begin() as session:
                await session.execute(update(RunRow).where(RunRow.run_id == record.run_id).values(status="interrupted", producer_state="revoked", stop_reason="access_revoked"))
        elif ending in {"lost", "slow-close-lost", "fast-close-lost"}:
            async with repo._sf.begin() as session:
                await session.execute(update(RunRow).where(RunRow.run_id == record.run_id).values(owner_worker_id="peer"))
            record.ownership_lost = True
    finally:
        await manager.shutdown(timeout=5)
    settled = record.task.done()
    row = await runs.get(record.run_id, user_id=job.user_id)
    if not settled:
        await asyncio.gather(record.task, return_exceptions=True)
    assert settled, (row["status"], row.get("stop_reason"))
    if race_shutdown:
        assert interleaved == ["rollback" if ending == "peer-rollback" else "interrupt"]
    if partial_report:
        assert holder.stream_interrupted and holder.interrupted_partial == report
        if ending == "fast-close":
            assert holder.status is real_executor.SubagentStatus.CANCELLED and holder.execution_done_event.is_set()
        elif not acknowledged:
            assert holder.status is real_executor.SubagentStatus.RUNNING and not holder.execution_done_event.is_set()
        if ending == "slow-close":
            deferred.assert_called_once()
            cleanup.assert_not_called()
    replacement = await claim(repo)
    if ending.startswith("ordinary"):
        assert (row["cancel_action"], row["cancel_actor_kind"]) == ("interrupt", "gateway")
        assert row["stop_reason"] == "gateway_stopped" and replacement
        await admit(repo, replacement, "second-run")
        (retried,) = await items(repo, "second-run")
        assert retried["attempt"] == 2
        await mark(repo, "second-run", "interrupted", "gateway_stopped")
        assert not await claim(repo)
    elif ending.startswith("peer-"):
        assert not replacement
        assert row.get("stop_reason") is None
        assert row["cancel_actor_kind"] == ("manager" if ending == "peer-manager" else None)
        assert row["cancel_action"] == ("rollback" if ending == "peer-rollback" else "interrupt")
        assert row["status"] == ("error" if ending == "peer-rollback" else "interrupted")
    elif ending in {"lost", "slow-close-lost", "fast-close-lost"}:
        assert not replacement
        assert row["owner_worker_id"] == "peer" and row["status"] == "running"
        assert row.get("stop_reason") is None
    elif ending == "revoked":
        assert not replacement and row["stop_reason"] == "access_revoked"
    elif ending in {"requester", "remote-requester", "slow-close-requester", "fast-close-requester"}:
        assert not replacement
        if ending in {"requester", "slow-close-requester", "fast-close-requester"}:
            assert row.get("stop_reason") is None
        assert (await repo.get_batch("batch", user_id="owner"))["follow_up"]["reason"] == "stopped_by_requester"
    else:
        assert not replacement
        assert row["status"] == "interrupted"
        assert row["stop_reason"] == record.stop_reason == "model_stream_interrupted"

    if partial_report:
        first, dependent = await repo.list_items("batch", user_id=job.user_id, include_result=True)
        assert await repo.list_items("batch", user_id="other", include_result=True) is None
        if ending in {"slow-close", "fast-close"}:
            assert (first["status"], first["stop_reason"], first["attempt"]) == ("cancelled", "model_stream_interrupted", 1)
            assert first["result"] == first["result_preview"] == report
            assert first["result_artifact"]["knowledge_sources"]["sources"] == [source]
            assert first["token_usage"] == {"input_tokens": 31, "output_tokens": 10, "total_tokens": 41}
            assert (dependent["status"], dependent["attempt"]) == ("cancelled", 0)
        else:
            assert first["result"] is first["result_preview"] is first["result_artifact"] is None
