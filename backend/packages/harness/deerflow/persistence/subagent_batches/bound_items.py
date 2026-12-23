"""Bookkeeping for helpers owned exclusively by an admitted conversation run."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from deerflow.persistence.subagent_batches.bound import UNFINISHED, Batch, Item, _time, carry, job_writer, live_job, set_carry
from deerflow.persistence.subagent_batches.cancellation import finish_before_cancelling, undo_before_cancelling
from deerflow.persistence.subagent_batches.stops import grace_after, run_owner, superseded_due
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.subagents.acceptance_checks import validate_acceptance_verdict


def bound_deadline_item():
    reasons = ("time_limit", MODEL_STREAM_INTERRUPTED_STOP_REASON)
    # A job closing after shutdown can also retain interrupted evidence. Only
    # the deadline retires an item without marking a cancellation request.
    return (Item.status == "cancelled") & Item.stop_reason.in_(reasons) & Item.cancel_requested_at.is_(None)


@dataclass(frozen=True)
class BoundDeadlineReceipt:
    cutoff: datetime
    owned_items: frozenset[str]


def _interruption_fields(evidence):
    return dict(
        stop_reason=MODEL_STREAM_INTERRUPTED_STOP_REASON,
        result=evidence.get("result"),
        result_preview=evidence.get("result_preview"),
        result_truncated=evidence.get("result_truncated", False),
        result_artifact=evidence.get("result_artifact"),
        acceptance_verdict=validate_acceptance_verdict(evidence.get("acceptance_verdict")),
        model_name=evidence.get("model_name"),
        token_usage=evidence.get("token_usage"),
    )


def _enrich_interruption(item, evidence):
    fields = _interruption_fields(evidence)
    if item.stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON:
        # A published report keeps its evidence together. Cleanup can supply
        # more usage independently, but a partial snapshot cannot erase it.
        if item.result is not None:
            if item.result != fields["result"]:
                fields.update(result_artifact=None, acceptance_verdict=None)
            fields.update(result=item.result, result_preview=item.result_preview, result_truncated=item.result_truncated)
        fields["result_artifact"] = item.result_artifact or fields["result_artifact"]
        fields["acceptance_verdict"] = item.acceptance_verdict or fields["acceptance_verdict"]
        fields["model_name"] = item.model_name or fields["model_name"]
        if item.token_usage is not None and item.token_usage.get("total_tokens", 0) >= (fields["token_usage"] or {}).get("total_tokens", 0):
            fields["token_usage"] = item.token_usage
    for name, value in fields.items():
        setattr(item, name, value)


def deadline(batch, now, work_seconds):
    state = carry(batch)
    if "items_deadline" not in state:
        end = now + timedelta(seconds=work_seconds)
        set_carry(batch, items_deadline=end.isoformat())
        return end
    # A damaged versioned timer must not grant a fresh execution window.
    return _time(state["items_deadline"]) or now


class BoundBatchItems:
    @undo_before_cancelling
    async def get_bound_run(self, batch_id, *, run_id, thread_id, user_id, work_seconds=900):
        if not 0 < work_seconds <= 900:
            raise ValueError("Invalid conversation job work limit")
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None:
                return None
            end = deadline(batch, datetime.now(UTC), work_seconds)
            counts = await self._counts(session, batch.id)
            timed_out_positions = []
            if counts["timed_out"]:
                timed_out_positions = list(await session.scalars(select(Item.position).where(Item.batch_id == batch.id, bound_deadline_item()).order_by(Item.position)))
            return {
                **self._execution_batch_dict(batch),
                "subagent_type": batch.subagent_type,
                "continuation": batch.continuation_json,
                "counts": dict(counts),
                "unfinished": sum(counts[status] for status in UNFINISHED),
                "timed_out_positions": timed_out_positions,
                "max_running_items": batch.max_running_items,
                "items_deadline": end,
            }

    @undo_before_cancelling
    async def claim_bound_items(self, batch_id, *, run_id, thread_id, user_id, lease_owner, now, limit):
        if limit <= 0 or not lease_owner:
            return []
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None or batch.status not in ("queued", "running") or carry(batch).get("final_started"):
                return []
            end = deadline(batch, now, 900)
            if now >= end:
                return []
            # We hold the verified parent and its run for the entire transaction.
            if await self._fail_blocked_dependencies(session, batch, now=now, scope_predicate=Batch.id == batch.id):
                await self._refresh_batch_status(session, batch, now=now)
            counts = await self._counts(session, batch.id)
            busy = counts["running"] + counts["leased"]
            take = min(limit, batch.max_running_items - busy, batch.max_live_items - busy)
            if take <= 0:
                return []
            rows = await session.scalars(
                select(Item).where(Item.batch_id == batch.id, Item.status.in_(("pending", "queued")), Item.cancel_requested_at.is_(None), self._dependencies_ready()).order_by(Item.position).limit(take).with_for_update()
            )
            claimed = []
            for item in rows:
                item.status = "running"
                item.attempt += 1
                item.lease_owner = lease_owner
                item.lease_expires_at = end
                item.started_at = item.updated_at = now
                item.error = None
                # See ``stops``: the run that hosts this execution, and the job's time limit.
                item.stop_others_due_at = superseded_due(now)
                item.stop_owner = run_owner(run_id)
                item.stop_started_at = now
                item.stop_due_at = grace_after(end)
                item.stopped_at = None
                claimed.append({**self._item_dict(item), "prompt": item.prompt, "batch": {**self._execution_batch_dict(batch), "subagent_type": batch.subagent_type, "max_attempts": batch.max_attempts}})
            if claimed:
                batch.status = "running"
                batch.updated_at = now
            return claimed

    @finish_before_cancelling
    async def finish_bound_item(
        self, batch_id, item_id, *, run_id, thread_id, user_id, lease_owner, succeeded, result, result_preview, result_truncated, error, stop_reason, token_usage, model_name, completed_at, acceptance_verdict=None, result_artifact=None
    ):
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None or batch.status not in ("queued", "running"):
                return False
            item = await session.get(Item, item_id, with_for_update=True)
            if item is None or item.batch_id != batch.id or item.status != "running" or item.lease_owner != lease_owner or item.cancel_requested_at is not None:
                return False
            end = _time(carry(batch).get("items_deadline"))
            if end is None or completed_at >= end:
                return False
            item.lease_owner = item.lease_expires_at = None
            item.updated_at = completed_at
            if item.stop_owner == run_owner(run_id):
                item.stopped_at = completed_at
            item.model_name = model_name
            item.stop_reason = stop_reason
            item.token_usage = token_usage
            if succeeded or stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON:
                item.result = result
                item.result_preview = result_preview
                item.result_truncated = result_truncated
                item.result_artifact = result_artifact
            if succeeded:
                item.status = "succeeded"
                item.acceptance_verdict = validate_acceptance_verdict(acceptance_verdict)
                item.completed_at = completed_at
                item.error = None
            elif item.attempt < batch.max_attempts and stop_reason != MODEL_STREAM_INTERRUPTED_STOP_REASON:
                item.status = "queued"
                item.error = error
                item.started_at = None
            else:
                item.status = "failed"
                item.completed_at = completed_at
                item.error = error
            await session.flush()
            await self._fail_blocked_dependencies(session, batch, now=completed_at, scope_predicate=Batch.id == batch.id)
            await self._refresh_batch_status(session, batch, now=completed_at)
            return True

    @finish_before_cancelling
    async def record_bound_interruption_evidence(self, batch_id, *, run_id, thread_id, user_id, lease_owner, interrupted_items):
        if not lease_owner:
            raise ValueError("Interruption evidence requires the item's lease owner")
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None or batch.status not in ("queued", "running"):
                return
            now = datetime.now(UTC)
            end = _time(carry(batch).get("items_deadline"))
            if end is None or now >= end:
                return
            # The job still owns cancellation and the final turn. Only retain
            # evidence here, leaving all item and dependency states alone.
            owned = (Item.batch_id == batch.id, Item.status == "running", Item.lease_owner == lease_owner, Item.lease_expires_at > now, Item.cancel_requested_at.is_(None))
            for item_id, evidence in interrupted_items.items():
                item = await session.scalar(select(Item).where(*owned, Item.id == item_id).with_for_update())
                if item is not None:
                    _enrich_interruption(item, evidence)

    @finish_before_cancelling
    async def timeout_bound_items(self, batch_id, *, run_id, thread_id, user_id, now, lease_owner=None, interrupted_items=None):
        if interrupted_items and not lease_owner:
            raise ValueError("Deadline evidence requires the item's lease owner")
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None:
                return False
            end = _time(carry(batch).get("items_deadline"))
            if end is None or now < end or carry(batch).get("final_started") is not None:
                return False
            # Retiring the rows clears their leases. Recover the original set
            # only for an exact replay after a lost commit acknowledgement.
            if (saved := carry(batch).get("deadline_receipt")) is not None:
                if not lease_owner or saved["owner"] != lease_owner or saved["run_id"] != run_id or saved["cutoff"] != now.isoformat():
                    return False
                return BoundDeadlineReceipt(now, frozenset(saved["items"]))
            owned = (Item.batch_id == batch.id, Item.status == "running", Item.lease_owner == lease_owner, Item.cancel_requested_at.is_(None))
            owned_items = frozenset(await session.scalars(select(Item.id).where(*owned))) if lease_owner else frozenset()
            expired = {"status": "cancelled", "lease_owner": None, "lease_expires_at": None, "completed_at": now, "updated_at": now}
            for item_id, evidence in (interrupted_items or {}).items():
                if item_id in owned_items:
                    await session.execute(update(Item).where(*owned, Item.id == item_id).values(**expired, **_interruption_fields(evidence), error="The check did not finish before the time limit."))
            await session.execute(update(Item).where(Item.batch_id == batch.id, Item.status.in_(UNFINISHED)).values(**expired, stop_reason="time_limit", error="Not run: time limit."))
            if owned_items:
                set_carry(batch, deadline_receipt=dict(run_id=run_id, owner=lease_owner, cutoff=now.isoformat(), items=sorted(owned_items)))
            await self._refresh_batch_status(session, batch, now=now)
            return BoundDeadlineReceipt(now, owned_items)

    @finish_before_cancelling
    async def record_bound_deadline_interruptions(self, batch_id, *, run_id, thread_id, user_id, receipt, interrupted_items):
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None or carry(batch).get("final_started") is not None:
                return False
            # Only annotate a row whose original lease the cutoff transaction
            # verified. Keep its original cancellation and cutoff timestamp.
            retired = (Item.batch_id == batch.id, bound_deadline_item(), Item.completed_at == receipt.cutoff)
            for item_id, evidence in interrupted_items.items():
                if item_id in receipt.owned_items:
                    item = await session.scalar(select(Item).where(*retired, Item.id == item_id).with_for_update())
                    if item is not None:
                        _enrich_interruption(item, evidence)
                        item.error = "The check did not finish before the time limit."
            return True

    @undo_before_cancelling
    async def begin_bound_final(self, batch_id, *, run_id, thread_id, user_id, now):
        async with job_writer(self._sf) as session:
            batch = await live_job(session, batch_id, run_id, user_id, thread_id)
            if batch is None or batch.status not in ("completed", "failed") or carry(batch).get("final_started") is not None:
                return False
            if await session.scalar(select(Item.id).where(Item.batch_id == batch.id, Item.status.in_(UNFINISHED)).limit(1)):
                return False
            set_carry(batch, final_started=True)
            batch.updated_at = now
            return True
