from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import case, func, inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased, defer
from sqlalchemy.sql.expression import ColumnElement

from deerflow.access import conversations as conversations_access
from deerflow.mcp_scope import THREAD_INCARNATION_CONTEXT_KEY
from deerflow.persistence.extension_leases.model import ExtensionExecutionLeaseRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.subagent_batches.bound import BoundBatchDispatch, carry, check_submission_replay, reconcile_unavailable_final, reserve_submission, unsettled_final
from deerflow.persistence.subagent_batches.bound_items import BoundBatchItems, bound_deadline_item
from deerflow.persistence.subagent_batches.cancellation import finish_before_cancelling, refuse_cancelled_commit, undo_before_cancelling
from deerflow.persistence.subagent_batches.model import SubagentBatchDependencyRow, SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.subagent_batches.public import bound_followup_projection
from deerflow.persistence.subagent_batches.scope import known_scope_candidate, ordinary_batch, startup_lock_budget
from deerflow.persistence.subagent_batches.stops import ended_before_cancel, grace_after, later, stop_unconfirmed, superseded_due
from deerflow.persistence.user.access import AccountIsOff, account_stays_on, hold_account
from deerflow.runtime.runs.schemas import GOAL_RUN_HARD_STOP_REASONS, MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.subagents.acceptance_checks import AcceptanceVerdict, parse_file_criterion, validate_acceptance_verdict
from deerflow.subagents.batch_dependencies import batch_dependencies
from deerflow.subagents.batch_runtime import BATCH_CONTINUATION_NAMESPACE, BATCH_SUBMISSION_DIGEST_KEY, BATCH_SUBMISSION_KEY_PREFIX, BatchItemInput, batch_continuation_key
from deerflow.subagents.batch_scope import is_ordinary_batch_spec, known_agent_batch_scope
from deerflow.subagents.report_contract import JSON_KEYS_FORMAT, JSON_KEYS_FORMAT_KEY, MARKDOWN_HEADINGS_FORMAT, MARKDOWN_HEADINGS_FORMAT_KEY, normalize_acceptance_criteria
from deerflow.utils.assembly_io import run_assembly
from deerflow.utils.time import coerce_iso

BATCH_ACTIVE_STATUSES = ("queued", "running", "paused")
BATCH_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
ITEM_ACTIVE_STATUSES = ("queued", "leased", "running")
ITEM_TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")
_BATCH_PUBLIC_FIELDS = (
    "id",
    "thread_id",
    "title",
    "subagent_type",
    "status",
    "total_items",
    "max_live_items",
    "max_running_items",
    "max_attempts",
    "created_at",
    "updated_at",
    "completed_at",
)
_BATCH_TIMESTAMP_FIELDS = ("created_at", "updated_at", "completed_at")
_ITEM_PUBLIC_FIELDS = (
    "id",
    "batch_id",
    "item_key",
    "position",
    "status",
    "attempt",
    "model_name",
    "result_preview",
    "result_truncated",
    "error",
    "stop_reason",
    "token_usage",
    "acceptance_criteria",
    "started_at",
    "completed_at",
    "created_at",
    "updated_at",
)
_ITEM_TIMESTAMP_FIELDS = ("started_at", "completed_at", "created_at", "updated_at")


_PROVIDER_UNAVAILABLE_STREAK_KEY = "_provider_unavailable_streak"
_PROVIDER_UNAVAILABLE_PAUSE_REASON_KEY = "_provider_unavailable_pause_reason"
_PROVIDER_UNAVAILABLE_PAUSE_THRESHOLD = 3
_PROVIDER_UNAVAILABLE_PAUSE_REASON = f"Provider unavailable after {_PROVIDER_UNAVAILABLE_PAUSE_THRESHOLD} consecutive subagent item failures. Resume after the model endpoint recovers."
_PROVIDER_BACKOFF_BASE_SECONDS = 30
_PROVIDER_BACKOFF_MAX_SECONDS = 1800
MAX_ITEM_PROVIDER_RETRIES = 12
ProviderFailure = Literal["outage", "rate_limit"]


def provider_backoff_delay(retries: int) -> timedelta:
    """Wait 30 seconds on the first failure and double up to 30 minutes."""
    exponent = min(max(retries, 1) - 1, MAX_ITEM_PROVIDER_RETRIES)
    return timedelta(seconds=min(_PROVIDER_BACKOFF_BASE_SECONDS * 2**exponent, _PROVIDER_BACKOFF_MAX_SECONDS))


def _due(now: datetime) -> ColumnElement[bool]:
    return or_(SubagentBatchItemRow.not_before.is_(None), SubagentBatchItemRow.not_before <= now)


def _with_capacity(session, runnable_batch, batch_id: str, statuses: tuple[str, ...], limit: int):
    # SQLite leaves the initial counts unlocked. A peer may have promoted
    # or claimed a due retry in the last slot before this worker writes.
    if session.get_bind().dialect.name == "sqlite":
        count = select(func.count()).where(SubagentBatchItemRow.batch_id == batch_id, SubagentBatchItemRow.status.in_(statuses))
        return runnable_batch.where(count.scalar_subquery() < limit)
    return runnable_batch


def _without_provider_outage(spec: dict[str, Any]) -> dict[str, Any]:
    clean = dict(spec)
    clean.pop(_PROVIDER_UNAVAILABLE_STREAK_KEY, None)
    clean.pop(_PROVIDER_UNAVAILABLE_PAUSE_REASON_KEY, None)
    return clean


def _outage_paused(batch: SubagentBatchRow) -> bool:
    return batch.status == "paused" and is_ordinary_batch_spec(batch.execution_spec) and batch.execution_spec.get(_PROVIDER_UNAVAILABLE_PAUSE_REASON_KEY) == _PROVIDER_UNAVAILABLE_PAUSE_REASON


def _record_provider_outcome(batch: SubagentBatchRow, failure: ProviderFailure | None) -> None:
    """A rate limit neither establishes an outage nor signals recovery."""
    if failure == "rate_limit":
        return
    spec = dict(batch.execution_spec)
    if failure == "outage":
        previous = spec.get(_PROVIDER_UNAVAILABLE_STREAK_KEY)
        streak = previous + 1 if type(previous) is int and previous >= 0 else 1
        spec[_PROVIDER_UNAVAILABLE_STREAK_KEY] = streak
        if streak >= _PROVIDER_UNAVAILABLE_PAUSE_THRESHOLD and batch.status in ("queued", "running"):
            batch.status = "paused"
            spec[_PROVIDER_UNAVAILABLE_PAUSE_REASON_KEY] = _PROVIDER_UNAVAILABLE_PAUSE_REASON
    else:
        # A sibling may still finish after the pause. Only resume releases it.
        spec.pop(_PROVIDER_UNAVAILABLE_STREAK_KEY, None)
    batch.execution_spec = spec


_USAGE_COUNTERS = ("input_tokens", "output_tokens", "total_tokens", "cache_read_tokens")
# A batch holds up to 100,000 items. Their rows are inserted in chunks of this
# many: each chunk is one awaited statement, so other streams and timers run
# between chunks instead of waiting for the whole batch.
_ITEM_INSERT_CHUNK = 1000


def _item_insert_values(batch_id: str, items: list[BatchItemInput], now: datetime) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
    """Prepare item and dependency rows and identify the normalized file checks.

    Linear in the item count, so ``create_batch`` runs it on the assembly pool
    rather than on the event loop. Raises ``ValueError`` for invalid dependencies.
    """
    dependencies = batch_dependencies(items)
    rows = [
        {
            "id": f"batch-item-{uuid.uuid4().hex}",
            "batch_id": batch_id,
            "item_key": item["key"],
            "position": position,
            "prompt": item["prompt"],
            "acceptance_criteria": normalize_acceptance_criteria(item.get("acceptance_criteria")) or None,
            "status": "pending",
            "attempt": 0,
            "result_truncated": False,
            "created_at": now,
            "updated_at": now,
        }
        for position, item in enumerate(items)
    ]
    identities = {row["item_key"]: row["id"] for row in rows} if dependencies else {}
    edges = [{"item_id": identities[key], "prerequisite_id": identities[dependency]} for key, required in dependencies.items() for dependency in required]
    families = {check[0] for row in rows for criterion in row["acceptance_criteria"] or () if (check := parse_file_criterion(criterion))}
    return rows, edges, families


def _usage_count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _accumulate_token_usage(
    stored: dict[str, Any] | None,
    attempt: dict[str, Any] | None,
    *,
    at: datetime | None = None,
    model_name: str | None = None,
) -> dict[str, Any] | None:
    """Add one attempt's token counts to the item's stored total.

    An item can run several attempts (automatic retries, a manual retry), and
    each one spends tokens. Replacing the stored value would keep only the last
    attempt; an attempt without usage (e.g. the exception path) keeps it as is.

    The top-level counters stay the item's running total. Each attempt is also
    kept under ``attempts`` with the time its usage was written and its tokens
    per model (``by_model``; counters without one belong to ``model_name``), so
    the usage views can price every model at its own rate and date the tokens
    by the attempt that spent them, not by later item activity.
    """
    if not attempt:
        return stored
    attempt = dict(attempt)
    by_model = attempt.pop("by_model", None)
    if not isinstance(by_model, dict) or not by_model:
        by_model = {model_name or "unknown": {key: attempt[key] for key in _USAGE_COUNTERS if key in attempt}}
    total = dict(stored) if stored else {}
    for key, value in attempt.items():
        if isinstance(value, int) and not isinstance(value, bool):
            previous = total.get(key)
            total[key] = (previous if isinstance(previous, int) and not isinstance(previous, bool) else 0) + value
        else:
            total[key] = value
    if at is not None:
        attempts = total.get("attempts")
        total["attempts"] = [*(attempts if isinstance(attempts, list) else []), {"at": coerce_iso(at), "by_model": by_model}]
    return total


def _retry_token(item: SubagentBatchItemRow) -> str:
    """A stable version for the displayed failure, independent of clocks and attempt resets."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"hartmesh:batch-retry:{item.id}:{item.retry_generation or 0}").hex


def _item_usage_entries(model_name: str | None, token_usage: dict[str, Any], fallback_at: datetime | None) -> list[dict[str, Any]]:
    """Split one item's stored usage into (time, model) entries for the usage views.

    Attempts recorded with their time and models come first. Whatever the
    top-level totals hold beyond them (usage stored before attempts were
    recorded) is one entry at the item's model and ``fallback_at``.
    """
    entries: list[dict[str, Any]] = []
    attempts = token_usage.get("attempts")
    for attempt in attempts if isinstance(attempts, list) else []:
        if not isinstance(attempt, dict) or not isinstance(attempt.get("by_model"), dict):
            continue
        try:
            at = datetime.fromisoformat(str(attempt.get("at")))
        except ValueError:
            at = fallback_at
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        for model, usage in attempt["by_model"].items():
            if isinstance(usage, dict):
                entries.append({"model_name": model or model_name, "at": at, **{key: _usage_count(usage.get(key)) for key in _USAGE_COUNTERS}})
    rest = {key: _usage_count(token_usage.get(key)) - sum(entry[key] for entry in entries) for key in _USAGE_COUNTERS}
    if any(rest[key] > 0 for key in ("input_tokens", "output_tokens", "total_tokens")):
        entries.append({"model_name": model_name, "at": fallback_at, **{key: max(value, 0) for key, value in rest.items()}})
    return entries


async def _cancel_locked_batch(session: AsyncSession, batch: SubagentBatchRow, *, reason: str | None, now: datetime) -> None:
    if batch.continuation_status is not None:
        await session.execute(
            update(SubagentBatchRow).where(SubagentBatchRow.id == batch.id, conversations_access.owned_by(SubagentBatchRow, batch.user_id)).values(continuation_status="cancelled").execution_options(synchronize_session=False)
        )
        await session.refresh(batch)
        await session.execute(
            update(ExtensionExecutionLeaseRow).where(ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE, ExtensionExecutionLeaseRow.resource_id == batch.id).values(expires_at=0, epoch=ExtensionExecutionLeaseRow.epoch + 1)
        )
    if batch.status not in BATCH_TERMINAL_STATUSES:
        batch.status = "cancelled"
        batch.completed_at = now
        await session.execute(
            update(SubagentBatchItemRow)
            .where(
                SubagentBatchItemRow.batch_id == batch.id,
                SubagentBatchItemRow.status.not_in(ITEM_TERMINAL_STATUSES),
            )
            .values(
                status="cancelled",
                error=reason[:4000] if reason else None,
                not_before=None,
                provider_retries=0,
                cancel_requested_at=now,
                completed_at=now,
                updated_at=now,
                lease_owner=None,
                lease_expires_at=None,
                **ended_before_cancel(now),
            )
            .execution_options(synchronize_session=False)
        )


def _source_hard_stopped(*, masked=False) -> ColumnElement[bool]:
    """Match follow-up work whose own source run, in its thread and owner, hard-stopped.

    ``masked`` is for the terminal writer, which knows that the saved delivery
    error hides a hard stop. The follow-up state is tested inside EXISTS because
    it is NULL for a batch without a follow-up: negating an outer test would
    exclude that independent work from claims.
    """
    source = select(RunRow.run_id).where(
        SubagentBatchRow.continuation_status.in_(("pending", "dispatching")),
        RunRow.run_id == SubagentBatchRow.run_id,
        RunRow.thread_id == SubagentBatchRow.thread_id,
        conversations_access.requested_by(RunRow, SubagentBatchRow.user_id),
        RunRow.operation_kind == "run",
        RunRow.status.in_(("success", "error", "timeout", "interrupted")),
    )
    if not masked:
        source = source.where(RunRow.stop_reason.in_(GOAL_RUN_HARD_STOP_REASONS))
    return source.exists()


async def cancel_stopped_source_batches(session, *, now, run_id=None, delivery_hard_stop=False, batch_id=None, batch_statuses=None, skip_locked=False):
    """Retire only ordinary follow-up work of the same terminal run, thread and owner.

    The source's own terminal write waits for every row. A claim passes
    ``skip_locked`` and excludes whatever it could not retire from its selection.
    """
    if run_id is not None:
        # A standalone RunRepository may own just the run tables. Inspect the
        # current transaction's schema before touching the optional batch store.
        connection = await session.connection()
        if not await connection.run_sync(lambda sync: inspect(sync).has_table(SubagentBatchRow.__tablename__)):
            return
    target = (ordinary_batch(session), SubagentBatchRow.continuation_status.in_(("pending", "dispatching")), _source_hard_stopped(masked=run_id is not None and delivery_hard_stop))
    if run_id is not None:
        target += (SubagentBatchRow.run_id == run_id,)
    if batch_id is not None:
        target += (SubagentBatchRow.id == batch_id,)
    if batch_statuses is not None:
        target += (SubagentBatchRow.status.in_(batch_statuses),)
    identities = select(SubagentBatchRow.id).where(*target).order_by(SubagentBatchRow.id).with_for_update(skip_locked=skip_locked)
    for identity in await session.scalars(identities):
        # SQLite's SELECT does not lock. Recheck the complete source and scope
        # at the first write before clearing leases or invalidating a follow-up.
        changed = await session.execute(update(SubagentBatchRow).where(SubagentBatchRow.id == identity, *target).values(updated_at=now).execution_options(synchronize_session=False))
        if changed.rowcount:
            batch = await session.get(SubagentBatchRow, identity, populate_existing=True)
            await _cancel_locked_batch(session, batch, reason=None, now=now)


class SubagentBatchRepository(BoundBatchDispatch, BoundBatchItems):
    """Durable batch/item state with lease-based multi-worker claiming."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    @staticmethod
    def _batch_dict(row: SubagentBatchRow) -> dict[str, Any]:
        """Return the stable owner-facing projection, never execution context."""
        data = {key: getattr(row, key) for key in _BATCH_PUBLIC_FIELDS}
        if not is_ordinary_batch_spec(row.execution_spec):
            data["read_only"] = True
        elif _outage_paused(row):
            data["pause_reason_code"] = "provider_unavailable"
            data["pause_reason"] = _PROVIDER_UNAVAILABLE_PAUSE_REASON
        for key in _BATCH_TIMESTAMP_FIELDS:
            if data.get(key) is not None:
                data[key] = coerce_iso(data[key])
        if row.continuation_status is not None:
            data.update(continuation_status=row.continuation_status, continuation_run_id=row.continuation_run_id)
        return data

    @staticmethod
    def _execution_batch_dict(row: SubagentBatchRow) -> dict[str, Any]:
        """Return worker-only fields required to reconstruct an execution."""
        return {
            "id": row.id,
            "user_id": row.user_id,
            "thread_id": row.thread_id,
            "run_id": row.run_id,
            "execution_spec": row.execution_spec,
        }

    @staticmethod
    def _item_dict(row: SubagentBatchItemRow, *, include_result: bool = False) -> dict[str, Any]:
        data = {key: getattr(row, key) for key in _ITEM_PUBLIC_FIELDS}
        data["acceptance_verdict"] = validate_acceptance_verdict(row.acceptance_verdict)
        if row.status == "cancelled" and row.stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON:
            data["timed_out"] = row.cancel_requested_at is None
        if include_result:
            data["result"] = row.result
            data["result_artifact"] = row.result_artifact
        for key in _ITEM_TIMESTAMP_FIELDS:
            if data.get(key) is not None:
                data[key] = coerce_iso(data[key])
        return data

    async def has_submission(self, *, user_id: str, thread_id: str, submission_key: str) -> bool:
        """Whether a batch exists for this submission key, without loading or verifying it."""
        async with self._sf() as session:
            query = select(SubagentBatchRow.id).where(conversations_access.owned_by(SubagentBatchRow, user_id)).filter_by(thread_id=thread_id, submission_key=submission_key)
            return await session.scalar(query.limit(1)) is not None

    async def find_submission(self, *, user_id: str, thread_id: str, submission_key: str, digest: str) -> dict[str, Any] | None:
        """Return the receipt for an exact replay before applying new-batch limits."""
        async with self._sf() as session:
            existing = await session.scalar(select(SubagentBatchRow).where(conversations_access.owned_by(SubagentBatchRow, user_id)).filter_by(thread_id=thread_id, submission_key=submission_key).where(ordinary_batch(session)))
            if existing is None:
                return None
            return await self._submission_receipt(session, existing, thread_id=thread_id, digest=digest)

    async def _submission_receipt(self, session: AsyncSession, existing: SubagentBatchRow, *, thread_id: str, digest: str | None) -> dict[str, Any]:
        if existing.submission_key.startswith(BATCH_SUBMISSION_KEY_PREFIX) and (existing.thread_id != thread_id or digest is None or existing.execution_spec.get(BATCH_SUBMISSION_DIGEST_KEY) != digest):
            raise ValueError("Batch submission conflict: this model call already submitted different work.")
        return await self._with_counts(session, existing)

    async def _check_legacy_submission(self, *, user_id: str, thread_id: str, tool_call_id: str, incarnation: str | None) -> None:
        # The old key has no AI message ID. It can collide across runs when a
        # checkpoint replays a call, so the current run ID cannot rule it out.
        row_incarnation = SubagentBatchRow.execution_spec[THREAD_INCARNATION_CONTEXT_KEY].as_string()
        query = select(SubagentBatchRow.id).where(conversations_access.owned_by(SubagentBatchRow, user_id)).filter_by(thread_id=thread_id, tool_call_id=tool_call_id)
        query = query.where(SubagentBatchRow.submission_key == func.coalesce(SubagentBatchRow.run_id, SubagentBatchRow.thread_id) + f":{tool_call_id}")
        if incarnation is not None:
            query = query.where(or_(row_incarnation.is_(None), row_incarnation == incarnation))
        async with self._sf() as session:
            if await session.scalar(query.limit(1)) is not None:
                raise ValueError("Batch submission conflict: an older batch may already contain this work. Check the existing batches on this thread before submitting again.")

    async def create_batch(
        self,
        *,
        batch_id: str,
        user_id: str,
        thread_id: str,
        run_id: str | None,
        tool_call_id: str | None,
        submission_key: str,
        title: str,
        subagent_type: str,
        items: list[BatchItemInput],
        max_live_items: int,
        max_running_items: int,
        max_attempts: int,
        execution_spec: dict[str, Any],
        continuation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if is_ordinary_batch_spec(execution_spec):
            execution_spec = _without_provider_outage(execution_spec)
        digest = execution_spec.get(BATCH_SUBMISSION_DIGEST_KEY)
        if submission_key.startswith(BATCH_SUBMISSION_KEY_PREFIX):
            if not tool_call_id or not isinstance(digest, str) or not digest:
                raise ValueError("A dispatch-scoped batch requires a tool call ID and a submission digest.")
            await self._check_legacy_submission(user_id=user_id, thread_id=thread_id, tool_call_id=tool_call_id, incarnation=execution_spec.get(THREAD_INCARNATION_CONTEXT_KEY))
        now = datetime.now(UTC)
        rows, edges, families = await run_assembly(_item_insert_values, batch_id, items, now)
        values = dict(
            id=batch_id,
            user_id=user_id,
            thread_id=thread_id,
            run_id=run_id,
            tool_call_id=tool_call_id,
            submission_key=submission_key,
            title=title,
            subagent_type=subagent_type,
            status="queued",
            total_items=len(items),
            max_live_items=max_live_items,
            max_running_items=max_running_items,
            max_attempts=max_attempts,
            execution_spec=execution_spec,
            continuation_json=continuation,
            continuation_status="pending" if continuation is not None else None,
            created_at=now,
            updated_at=now,
        )
        batch = SubagentBatchRow(**values)
        # Only this writer knows which literal lists it normalized from the
        # original submission. Never trust a caller-supplied heading marker.
        spec = dict(execution_spec)
        spec.pop(MARKDOWN_HEADINGS_FORMAT_KEY, None)
        if is_ordinary_batch_spec(execution_spec) or known_agent_batch_scope(execution_spec) is not None:
            if "file_json_keys" in families:
                spec[JSON_KEYS_FORMAT_KEY] = JSON_KEYS_FORMAT
            if "file_markdown_headings" in families:
                spec[MARKDOWN_HEADINGS_FORMAT_KEY] = MARKDOWN_HEADINGS_FORMAT
        batch.execution_spec = spec
        async with self._sf() as session:
            try:
                if known_agent_batch_scope(execution_spec) is not None:
                    previous = await reserve_submission(session, batch)
                    if previous is not None:
                        return await self._submission_receipt(session, previous, thread_id=thread_id, digest=digest)
                    # Held already, after the conversation.
                    on = await account_stays_on(session, user_id)
                else:
                    on = await hold_account(session, user_id)
                session.add(batch)
                # The models intentionally do not declare an ORM relationship;
                # flush the parent explicitly so SQLite's immediate FK check
                # never observes item inserts before their batch row. Keep the
                # flush inside the idempotency handler: a duplicate submission
                # key can fail here before commit.
                await session.flush()
                # The parent and every item must exist before their edges.
                for table, values in ((SubagentBatchItemRow.__table__, rows), (SubagentBatchDependencyRow.__table__, edges)):
                    for start in range(0, len(values), _ITEM_INSERT_CHUNK):
                        await session.execute(table.insert(), values[start : start + _ITEM_INSERT_CHUNK])
                if not on:
                    raise AccountIsOff("This account is off")
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = (
                    await session.execute(
                        select(SubagentBatchRow).where(
                            conversations_access.owned_by(SubagentBatchRow, user_id),
                            SubagentBatchRow.submission_key == submission_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    check_submission_replay(existing, thread_id=thread_id, run_id=run_id, execution_spec=execution_spec)
                    return await self._submission_receipt(session, existing, thread_id=thread_id, digest=digest)
                raise
            return await self._with_counts(session, batch)

    async def _counts(self, session: AsyncSession, batch_id: str) -> Counter[str]:
        item = SubagentBatchItemRow
        timed_out = func.count().filter(bound_deadline_item())
        rows = await session.execute(select(item.status, func.count(), timed_out).where(item.batch_id == batch_id).group_by(item.status))
        counts = Counter()
        for status, total, missed_deadline in rows:
            counts[status] = int(total)
            if missed_deadline:
                counts["timed_out"] = int(missed_deadline)
        return counts

    async def _with_counts(self, session: AsyncSession, batch: SubagentBatchRow) -> dict[str, Any]:
        counts = await self._counts(session, batch.id)
        data = self._batch_dict(batch)
        data.update(bound_followup_projection(batch, counts))
        data["counts"] = {status: counts.get(status, 0) for status in ("pending", "queued", "leased", "running", "succeeded", "failed", "cancelled")}
        return data

    async def get_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id)
            if batch is None or not conversations_access.owned_by(batch, user_id):
                return None
            return await self._with_counts(session, batch)

    async def list_active_by_user(self, user_id: str) -> list[dict[str, Any]]:
        """Every nonterminal batch, including paused work, for offboarding."""
        async with self._sf() as session:
            rows = (await session.execute(select(SubagentBatchRow).where(conversations_access.owned_by(SubagentBatchRow, user_id), SubagentBatchRow.status.in_(BATCH_ACTIVE_STATUSES)))).scalars()
            return [self._batch_dict(row) for row in rows]

    async def list_unavailable_bound_batches(self, *, after: str | None, limit: int, legacy_only: bool = False) -> list[str]:
        """Page startup candidates by stable ID; cancel revalidates the entire scope."""
        if limit <= 0:
            return []
        async with self._sf() as session, startup_lock_budget(session):
            query = select(SubagentBatchRow.id).where(self._promises_work(session), known_scope_candidate(session))
            if legacy_only:
                doc = SubagentBatchRow.continuation_json
                if session.get_bind().dialect.name == "sqlite":
                    valid = case((func.json_valid(doc) == 1, doc), else_=None)
                    absent = func.json_type(valid, "$.carry").is_(None)
                else:
                    absent = func.json_extract_path(doc, "carry").is_(None)
                query = query.where(absent)
            if after is not None:
                query = query.where(SubagentBatchRow.id > after)
            return list((await session.scalars(query.order_by(SubagentBatchRow.id).limit(limit))).all())

    @staticmethod
    def _promises_work(session):
        return or_(SubagentBatchRow.status.in_(BATCH_ACTIVE_STATUSES), SubagentBatchRow.continuation_status.in_(("pending", "dispatching")), unsettled_final(session))

    async def cancel_unavailable_bound_batch(self, batch_id: str, *, legacy_only: bool = False) -> bool:
        """End the remaining promise and invalidate the dispatch fence in one commit."""
        async with self._sf.begin() as session:
            async with startup_lock_budget(session, write=True):
                batch = await session.scalar(select(SubagentBatchRow).where(SubagentBatchRow.id == batch_id, self._promises_work(session), known_scope_candidate(session)).with_for_update())
                if batch is None or known_agent_batch_scope(batch.execution_spec) is None:
                    return False
                if batch.continuation_json is not None and not isinstance(batch.continuation_json, dict):
                    # The startup caller logs this row and continues without destroying its future fields.
                    raise ValueError("Unrecognised batch continuation document")
                if "carry" in (batch.continuation_json or {}) and (legacy_only or carry(batch) is None):
                    return False
                now = datetime.now(UTC)
                if batch.status in ("completed", "failed") and batch.continuation_status == "dispatched":
                    return await reconcile_unavailable_final(session, batch, now)
                batch.status = batch.continuation_status = "cancelled"
                batch.updated_at = batch.completed_at = now
                batch.continuation_json = {**(batch.continuation_json or {}), "outcome": {"version": 1, "reason": "unavailable"}}
                await session.execute(
                    update(SubagentBatchItemRow)
                    .where(SubagentBatchItemRow.batch_id == batch_id, SubagentBatchItemRow.status.in_(("pending", *ITEM_ACTIVE_STATUSES)))
                    .values(
                        status="cancelled",
                        error="Cancelled: this job cannot continue here. Nothing more will run for it.",
                        cancel_requested_at=now,
                        completed_at=now,
                        updated_at=now,
                        lease_owner=None,
                        lease_expires_at=None,
                        **ended_before_cancel(now),
                    )
                    .execution_options(synchronize_session=False)
                )
                await session.execute(
                    update(ExtensionExecutionLeaseRow)
                    .where(ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE, ExtensionExecutionLeaseRow.resource_id == batch_id)
                    .values(expires_at=0, epoch=ExtensionExecutionLeaseRow.epoch + 1)
                )
                return True

    async def unconfirmed_cancelled_items(self, user_id: str, *, now: datetime | None = None) -> set[str]:
        """Cancelled items whose worker may still be running; see ``stop_unconfirmed``.

        A user cancellation may race the deployer's cancellation, so the reason
        string must not narrow the query.
        """
        async with self._sf() as session:
            rows = await session.execute(
                select(SubagentBatchItemRow.id).join(SubagentBatchRow, SubagentBatchRow.id == SubagentBatchItemRow.batch_id).where(conversations_access.owned_by(SubagentBatchRow, user_id), stop_unconfirmed(now or datetime.now(UTC)))
            )
            return set(rows.scalars())

    @finish_before_cancelling
    async def confirm_item_stopped(self, item_id: str, *, stop_owner: str, now: datetime) -> None:
        """Say that the worker holding the latest claim has ended. An earlier claim's word is ignored."""
        async with self._sf() as session:
            item = SubagentBatchItemRow
            await session.execute(update(item).where(item.id == item_id, item.stop_owner == stop_owner).values(stopped_at=now))
            await session.commit()

    @finish_before_cancelling
    async def hold_item_stop(self, item_id: str, *, stop_owner: str, lease_seconds: int, now: datetime) -> None:
        """A worker that lost its lease is still running: push its time out and take back its confirmation."""
        async with self._sf() as session:
            item = SubagentBatchItemRow
            latest = item.stop_owner == stop_owner
            due = grace_after(now + timedelta(seconds=lease_seconds))
            await session.execute(
                update(item)
                .where(item.id == item_id)
                .values(
                    stop_due_at=case((latest, later(item.stop_due_at, due)), else_=item.stop_due_at),
                    stopped_at=case((latest, None), else_=item.stopped_at),
                    stop_others_due_at=case((latest, item.stop_others_due_at), else_=later(item.stop_others_due_at, due)),
                )
                .execution_options(synchronize_session=False)
            )
            await session.commit()

    async def list_by_thread(self, thread_id: str, *, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        async with self._sf() as session:
            rows = list(
                (
                    await session.execute(
                        select(SubagentBatchRow)
                        .where(
                            SubagentBatchRow.thread_id == thread_id,
                            conversations_access.owned_by(SubagentBatchRow, user_id),
                        )
                        .order_by(SubagentBatchRow.created_at.desc(), SubagentBatchRow.id.desc())
                        .limit(limit)
                    )
                ).scalars()
            )
            return [await self._with_counts(session, row) for row in rows]

    async def list_items(
        self,
        batch_id: str,
        *,
        user_id: str,
        offset: int = 0,
        limit: int = 100,
        status: str | None = None,
        include_prompt: bool = False,
        include_result: bool = False,
        include_retry_token: bool = False,
    ) -> list[dict[str, Any]] | None:
        async with self._sf() as session:
            batch = await session.get(SubagentBatchRow, batch_id)
            if batch is None or not conversations_access.owned_by(batch, user_id):
                return None
            stmt = select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == batch_id)
            # Full reports and evidence reach max_result_chars each; the polled
            # item list returns only previews, so leave them out of the SELECT.
            if not include_result:
                stmt = stmt.options(defer(SubagentBatchItemRow.result, raiseload=True), defer(SubagentBatchItemRow.result_artifact, raiseload=True))
            if not include_prompt:
                stmt = stmt.options(defer(SubagentBatchItemRow.prompt, raiseload=True))
            if status is not None:
                stmt = stmt.where(SubagentBatchItemRow.status == status)
            stmt = stmt.order_by(SubagentBatchItemRow.position).offset(offset).limit(limit)
            rows = list((await session.execute(stmt)).scalars())
            retryable = include_retry_token and batch.status != "cancelled" and is_ordinary_batch_spec(batch.execution_spec)
            values = []
            for row in rows:
                value = self._item_dict(row, include_result=include_result)
                if retryable and row.status == "failed":
                    value["retry_token"] = _retry_token(row)
                if include_prompt:
                    value["prompt"] = row.prompt
                values.append(value)
            return values

    async def list_item_token_usage(
        self,
        *,
        user_id: str | None,
        thread_id: str | None = None,
        updated_since: datetime | None = None,
        thread_visibility: ColumnElement[bool] | None = None,
    ) -> list[dict[str, Any]]:
        """Token usage stored on batch items, for the usage views.

        Ordinary batch workers execute outside a run. Managed conversation
        helpers already report their tokens to the run journal. Each
        entry is one model's tokens of one item attempt: ``item_id``, the model,
        ``at`` (when that attempt's usage was written) and its input, output,
        total and cache-read tokens. Usage stored before attempts were recorded
        is one entry at the item's model, dated ``completed_at`` else
        ``updated_at``. ``updated_since`` keeps entries written at or after it.
        ``user_id=None`` means no owner filter (the caller decides who may see
        all users). Apply a caller's live thread access predicate in the same
        query as the stored usage.
        """
        stmt = (
            select(
                SubagentBatchItemRow.id,
                SubagentBatchItemRow.model_name,
                SubagentBatchItemRow.token_usage,
                SubagentBatchItemRow.completed_at,
                SubagentBatchItemRow.updated_at,
            )
            .join(SubagentBatchRow, SubagentBatchRow.id == SubagentBatchItemRow.batch_id)
            .where(SubagentBatchItemRow.token_usage.is_not(None))
        )
        if user_id is not None:
            stmt = stmt.where(conversations_access.owned_by(SubagentBatchRow, user_id))
        if thread_id is not None:
            stmt = stmt.where(SubagentBatchRow.thread_id == thread_id)
        if thread_visibility is not None:
            stmt = stmt.where(thread_visibility)
        if updated_since is not None:
            # Every usage write also sets updated_at, so this keeps all candidates;
            # the entries are filtered by their own time below.
            stmt = stmt.where(SubagentBatchItemRow.updated_at >= updated_since)
        async with self._sf() as session:
            rows = (await session.execute(stmt.where(ordinary_batch(session)))).all()
        since = updated_since.replace(tzinfo=UTC) if updated_since is not None and updated_since.tzinfo is None else updated_since
        usage = []
        for item_id, model_name, token_usage, completed_at, updated_at in rows:
            if not isinstance(token_usage, dict):
                continue
            fallback_at = completed_at or updated_at
            if fallback_at is not None and fallback_at.tzinfo is None:
                fallback_at = fallback_at.replace(tzinfo=UTC)
            for entry in _item_usage_entries(model_name, token_usage, fallback_at):
                if since is not None and (entry["at"] is None or entry["at"] < since):
                    continue
                usage.append({"item_id": item_id, **entry})
        return usage

    @staticmethod
    def _dependencies_ready():
        prerequisite = aliased(SubagentBatchItemRow)
        return (
            ~select(SubagentBatchDependencyRow.item_id)
            .join(prerequisite, prerequisite.id == SubagentBatchDependencyRow.prerequisite_id)
            .where(
                SubagentBatchDependencyRow.item_id == SubagentBatchItemRow.id,
                or_(prerequisite.status != "succeeded", prerequisite.stop_reason.is_not(None)),
            )
            .exists()
        )

    async def _fail_blocked_dependencies(self, session, batch, *, now, scope_predicate=None) -> bool:
        """Return whether any descendant changed. The caller derives the final batch status."""
        if scope_predicate is None:
            scope_predicate = ordinary_batch(session)
        prerequisite = aliased(SubagentBatchItemRow)
        blocked = (
            select(SubagentBatchDependencyRow.item_id)
            .join(prerequisite, prerequisite.id == SubagentBatchDependencyRow.prerequisite_id)
            .where(
                prerequisite.batch_id == batch.id,
                or_(prerequisite.status.in_(("failed", "cancelled")), (prerequisite.status == "succeeded") & prerequisite.stop_reason.is_not(None)),
            )
            # Keep WITH inside the IN subquery. SQLite's legacy driver starts
            # a transaction for a leading UPDATE but autocommits WITH ... UPDATE
            # when propagation is the first write of a retry or claim.
            .cte("blocked_batch_dependencies", recursive=True, nesting=True)
        )
        blocked = blocked.union(select(SubagentBatchDependencyRow.item_id).join(blocked, SubagentBatchDependencyRow.prerequisite_id == blocked.c.item_id))
        if (await session.execute(select(blocked.c.item_id).limit(1))).first() is None:
            return False
        changed = await session.execute(
            update(SubagentBatchItemRow)
            .where(
                SubagentBatchItemRow.batch_id == batch.id,
                SubagentBatchItemRow.status.in_(("pending", "queued")),
                SubagentBatchItemRow.id.in_(select(blocked.c.item_id)),
                SubagentBatchItemRow.batch_id.in_(select(SubagentBatchRow.id).where(scope_predicate)),
            )
            .values(status="failed", error="A prerequisite did not complete successfully", completed_at=now, updated_at=now, not_before=None)
            .returning(SubagentBatchItemRow.id)
            .execution_options(synchronize_session=False)
        )
        return changed.first() is not None

    @undo_before_cancelling
    async def claim_continuations(self, *, now: datetime, lease_owner: str, lease_seconds: int, limit: int = 8, exclude_batch_ids: tuple[str, ...] = ()) -> list[dict]:
        """Claim one follow-up after terminal results commit; retries retain the batch ID."""
        live_claim = (
            select(ExtensionExecutionLeaseRow.resource_id)
            .where(
                ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE,
                ExtensionExecutionLeaseRow.resource_id == SubagentBatchRow.id,
                ExtensionExecutionLeaseRow.expires_at >= now.timestamp(),
            )
            .exists()
        )
        ready = or_(SubagentBatchRow.continuation_status == "pending", (SubagentBatchRow.continuation_status == "dispatching") & ~live_claim) & ~_source_hard_stopped()
        claimed = []
        async with self._sf() as session:
            await cancel_stopped_source_batches(session, now=now, batch_statuses=("completed", "failed"), skip_locked=True)
            rows = (
                (
                    await session.execute(
                        select(SubagentBatchRow)
                        .where(ordinary_batch(session), SubagentBatchRow.status.in_(("completed", "failed")), SubagentBatchRow.id.not_in(exclude_batch_ids), ready)
                        .order_by(SubagentBatchRow.updated_at, SubagentBatchRow.completed_at, SubagentBatchRow.id)
                        .limit(limit)
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for batch in rows:
                changed = await session.execute(
                    update(SubagentBatchRow)
                    .where(SubagentBatchRow.id == batch.id, ordinary_batch(session), SubagentBatchRow.status.in_(("completed", "failed")), ready)
                    .values(continuation_status="dispatching")
                    .execution_options(synchronize_session=False)
                )
                if changed.rowcount == 1:
                    await session.refresh(batch)
                    fence = await session.get(ExtensionExecutionLeaseRow, (BATCH_CONTINUATION_NAMESPACE, batch.id), with_for_update=True)
                    expires = (now + timedelta(seconds=lease_seconds)).timestamp()
                    if fence is None:
                        fence = ExtensionExecutionLeaseRow(namespace=BATCH_CONTINUATION_NAMESPACE, resource_id=batch.id, user_id=batch.user_id, holder_id=lease_owner, epoch=1, expires_at=expires)
                        session.add(fence)
                    else:
                        fence.holder_id, fence.epoch, fence.expires_at = lease_owner, fence.epoch + 1, expires
                    claimed.append(
                        {
                            **self._execution_batch_dict(batch),
                            "status": batch.status,
                            "continuation": batch.continuation_json,
                            "execution_fence": {"namespace": BATCH_CONTINUATION_NAMESPACE, "resource_id": batch.id, "holder_id": lease_owner, "epoch": fence.epoch},
                        }
                    )
            refuse_cancelled_commit()
            await session.commit()
        return claimed

    @finish_before_cancelling
    async def finish_continuation(self, batch_id: str, *, lease_owner: str, status: str, run_id: str | None = None) -> bool:
        if status not in ("pending", "dispatched", "suppressed"):
            raise ValueError("Invalid continuation outcome")
        async with self._sf() as session:
            changed = await session.execute(
                update(SubagentBatchRow)
                .where(
                    SubagentBatchRow.id == batch_id,
                    ordinary_batch(session),
                    SubagentBatchRow.continuation_status == "dispatching",
                    select(ExtensionExecutionLeaseRow.resource_id)
                    .where(
                        ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE,
                        ExtensionExecutionLeaseRow.resource_id == batch_id,
                        ExtensionExecutionLeaseRow.holder_id == lease_owner,
                    )
                    .exists(),
                )
                .values(continuation_status=status, continuation_run_id=run_id, updated_at=datetime.now(UTC))
            )
            await session.commit()
            return changed.rowcount == 1

    async def list_continuation_batches_for_run(self, run_id: str, *, include_cancelled: bool = False) -> list[dict]:
        statuses = ("pending", "dispatching", "cancelled") if include_cancelled else ("pending", "dispatching")
        async with self._sf() as session:
            rows = (await session.execute(select(SubagentBatchRow).where(ordinary_batch(session), SubagentBatchRow.run_id == run_id, SubagentBatchRow.continuation_status.in_(statuses)))).scalars().all()
            return [self._execution_batch_dict(row) for row in rows]

    async def continuation_run_id(self, batch_id: str, *, user_id: str) -> str | None:
        async with self._sf() as session:
            return await session.scalar(select(RunRow.run_id).where(conversations_access.requested_by(RunRow, user_id), RunRow.idempotency_key == batch_continuation_key(batch_id)))

    async def suppress_thread_continuations(self, thread_id: str, *, goal_created_at: str | None = None, teardown: bool = False) -> None:
        """Called while the host owns the thread's Goal/deletion operation."""
        scope = SubagentBatchRow.thread_id == thread_id
        if goal_created_at is not None:
            scope = scope & (SubagentBatchRow.continuation_json["goal"]["created_at"].as_string() == goal_created_at) & (SubagentBatchRow.continuation_json["goal"]["status"].as_string() == "active")
        await self._suppress_continuations(scope, teardown=teardown)

    async def suppress_run_continuations(self, run_id: str) -> list[tuple[str, str]]:
        """Revoke follow-up leases and return the affected batch and owner IDs for reconciliation."""
        return await self._suppress_continuations(SubagentBatchRow.run_id == run_id)

    @finish_before_cancelling
    async def _suppress_continuations(self, scope: ColumnElement[bool], *, teardown: bool = False) -> list[tuple[str, str]]:
        async with self._sf() as session:
            if not teardown:
                scope = scope & ordinary_batch(session)
            batches = select(SubagentBatchRow.id).where(scope, SubagentBatchRow.continuation_status.in_(("pending", "dispatching")))
            # Match claim/cancel lock order: batch first, then execution fence.
            # Batches go in ID order, as in a source's terminal write.
            ids = list((await session.scalars(batches.order_by(SubagentBatchRow.id).with_for_update())).all())
            if not ids:
                return []
            suppressed = await session.execute(
                update(SubagentBatchRow)
                .where(scope, SubagentBatchRow.id.in_(ids), SubagentBatchRow.continuation_status.in_(("pending", "dispatching")))
                .values(continuation_status="suppressed")
                .returning(SubagentBatchRow.id, SubagentBatchRow.user_id)
            )
            affected = [(batch_id, user_id) for batch_id, user_id in suppressed.tuples()]
            await session.execute(
                update(ExtensionExecutionLeaseRow)
                .where(ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE, ExtensionExecutionLeaseRow.resource_id.in_([batch_id for batch_id, _ in affected]))
                .values(expires_at=0, epoch=ExtensionExecutionLeaseRow.epoch + 1)
            )
            await session.commit()
            return affected

    async def latest_run_state(self, thread_id: str, *, user_id: str) -> dict | None:
        async with self._sf() as session:
            row = (
                (
                    await session.execute(
                        select(RunRow.status, RunRow.stop_reason)
                        .where(RunRow.thread_id == thread_id, conversations_access.requested_by(RunRow, user_id), RunRow.operation_kind == "run")
                        .order_by(RunRow.created_at.desc(), RunRow.run_id.desc())
                        .limit(1)
                    )
                )
                .mappings()
                .one_or_none()
            )
            return dict(row) if row is not None else None

    @undo_before_cancelling
    async def claim_items(
        self,
        *,
        now: datetime,
        lease_owner: str,
        lease_seconds: int,
        limit: int,
        exclude_item_ids: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Recover expired attempts, then promote and claim only runnable work."""
        if limit <= 0:
            return []
        claimed: list[dict[str, Any]] = []
        async with self._sf() as session:
            # Reconcile rows left by an older writer that relied on a completion hook.
            await cancel_stopped_source_batches(session, now=now, batch_statuses=BATCH_ACTIVE_STATUSES, skip_locked=True)
            # A row that cleanup skipped can be unlocked by now. Exclude it here
            # and at each write: SQLite does not lock what this pass selects.
            source_live = ~_source_hard_stopped()
            expired_items = select(SubagentBatchItemRow.id).where(
                SubagentBatchItemRow.batch_id == SubagentBatchRow.id,
                SubagentBatchItemRow.status.in_(("leased", "running")),
                SubagentBatchItemRow.lease_expires_at < now,
                SubagentBatchItemRow.id.not_in(exclude_item_ids),
            )
            batches = list(
                (
                    await session.execute(
                        select(SubagentBatchRow)
                        .where(ordinary_batch(session), source_live, or_(SubagentBatchRow.status.in_(("queued", "running")), (SubagentBatchRow.status == "paused") & expired_items.exists()))
                        .order_by(SubagentBatchRow.created_at, SubagentBatchRow.id)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for batch in batches:
                if len(claimed) >= limit:
                    break
                runnable_batch = select(SubagentBatchRow.id).where(SubagentBatchRow.id == batch.id, ordinary_batch(session), source_live, SubagentBatchRow.status.in_(("queued", "running")))

                expired = list(
                    (
                        await session.execute(
                            select(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.batch_id == batch.id,
                                SubagentBatchItemRow.status.in_(("leased", "running")),
                                SubagentBatchItemRow.lease_expires_at < now,
                                SubagentBatchItemRow.id.not_in(exclude_item_ids),
                            )
                            .with_for_update(skip_locked=True)
                        )
                    ).scalars()
                )
                terminalized_expired = False
                for item in expired:
                    values = {"lease_owner": None, "lease_expires_at": None, "updated_at": now}
                    terminal = item.cancel_requested_at is not None or item.attempt >= batch.max_attempts
                    if item.cancel_requested_at is not None:
                        values.update(status="cancelled", completed_at=now)
                    elif item.attempt >= batch.max_attempts:
                        values.update(status="failed", error=item.error or "Execution lease expired after the maximum retry count", completed_at=now)
                    else:
                        values.update(status="queued", error="Previous worker lease expired; retrying")
                    recovered = await session.execute(
                        update(SubagentBatchItemRow)
                        .where(
                            SubagentBatchItemRow.id == item.id,
                            SubagentBatchItemRow.status.in_(("leased", "running")),
                            SubagentBatchItemRow.lease_owner == item.lease_owner,
                            SubagentBatchItemRow.lease_expires_at == item.lease_expires_at,
                            SubagentBatchItemRow.batch_id.in_(select(SubagentBatchRow.id).where(ordinary_batch(session))),
                        )
                        .values(**values)
                        .execution_options(synchronize_session=False)
                    )
                    if recovered.rowcount == 1:
                        # A heartbeat may have renewed after SQLite's unlocked
                        # expiry read. Only the unchanged expired claim is ours.
                        await session.refresh(item)
                        terminalized_expired |= terminal

                # Expired attempts can exhaust their budget even during a pause.
                blocked = await self._fail_blocked_dependencies(session, batch, now=now)
                if terminalized_expired or blocked:
                    await session.refresh(batch)
                    await self._refresh_batch_status(session, batch, now=now)

                # Pausing blocks new work, not recovery of an abandoned attempt.
                # Retryable items remain queued until an explicit resume.
                if batch.status == "paused":
                    continue

                counts = await self._counts(session, batch.id)
                live = counts["queued"] + counts["leased"] + counts["running"]
                promote_count = max(0, batch.max_live_items - live)
                if promote_count:
                    pending = list(
                        (
                            await session.execute(
                                select(SubagentBatchItemRow)
                                .where(
                                    SubagentBatchItemRow.batch_id == batch.id,
                                    SubagentBatchItemRow.status == "pending",
                                    _due(now),
                                    self._dependencies_ready(),
                                )
                                .order_by(SubagentBatchItemRow.position)
                                .limit(promote_count)
                                .with_for_update(skip_locked=True)
                            )
                        ).scalars()
                    )
                    promotable_batch = _with_capacity(session, runnable_batch, batch.id, ITEM_ACTIVE_STATUSES, batch.max_live_items)
                    for item in pending:
                        promoted = await session.execute(
                            update(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.id == item.id,
                                SubagentBatchItemRow.status == "pending",
                                _due(now),
                                self._dependencies_ready(),
                                SubagentBatchItemRow.cancel_requested_at.is_(None),
                                SubagentBatchItemRow.batch_id.in_(promotable_batch),
                            )
                            .values(status="queued", not_before=None, updated_at=now)
                            .execution_options(synchronize_session=False)
                        )
                        if promoted.rowcount == 1:
                            await session.refresh(item)

                counts = await self._counts(session, batch.id)
                batch_available = max(0, batch.max_running_items - counts["leased"] - counts["running"])
                take = min(limit - len(claimed), batch_available)
                if take <= 0:
                    continue
                runnable = list(
                    (
                        await session.execute(
                            select(SubagentBatchItemRow)
                            .where(
                                SubagentBatchItemRow.batch_id == batch.id,
                                SubagentBatchItemRow.status == "queued",
                                _due(now),
                                self._dependencies_ready(),
                                SubagentBatchItemRow.cancel_requested_at.is_(None),
                                SubagentBatchItemRow.id.not_in(exclude_item_ids),
                            )
                            .order_by(SubagentBatchItemRow.position)
                            .limit(take)
                            .with_for_update(skip_locked=True)
                        )
                    ).scalars()
                )
                expires_at = now + timedelta(seconds=lease_seconds)
                batch_claimed = False
                claimable_batch = _with_capacity(session, runnable_batch, batch.id, ("leased", "running"), batch.max_running_items)
                for item in runnable:
                    # SQLite's SELECT FOR UPDATE is unlocked: only a successful
                    # conditional write grants this pass ownership of the item.
                    won = await session.execute(
                        update(SubagentBatchItemRow)
                        .where(
                            SubagentBatchItemRow.id == item.id,
                            SubagentBatchItemRow.status == "queued",
                            _due(now),
                            self._dependencies_ready(),
                            SubagentBatchItemRow.cancel_requested_at.is_(None),
                            SubagentBatchItemRow.batch_id.in_(claimable_batch),
                        )
                        .values(
                            status="leased",
                            attempt=SubagentBatchItemRow.attempt + 1,
                            lease_owner=lease_owner,
                            lease_expires_at=expires_at,
                            started_at=now,
                            updated_at=now,
                            error=None,
                            not_before=None,
                            stop_owner=lease_owner,
                            stop_started_at=now,
                            stop_due_at=grace_after(expires_at),
                            stopped_at=None,
                            stop_others_due_at=superseded_due(now),
                        )
                        .execution_options(synchronize_session=False)
                    )
                    if won.rowcount != 1:
                        continue
                    await session.refresh(item)
                    value = self._item_dict(item)
                    value["prompt"] = item.prompt
                    value["batch"] = self._execution_batch_dict(batch)
                    claimed.append(value)
                    batch_claimed = True
                if batch_claimed:
                    await session.refresh(batch)
                    batch.status = "running"
                    batch.updated_at = now
            refuse_cancelled_commit()
            await session.commit()
        return claimed

    async def _owned_item_for_update(self, session: AsyncSession, item_id: str, lease_owner: str, *, statuses: tuple[str, ...] = ("leased", "running")) -> tuple[SubagentBatchItemRow | None, SubagentBatchRow | None]:
        # Match claim/control paths' parent-before-item lock order on PostgreSQL.
        batch_id = await session.scalar(select(SubagentBatchItemRow.batch_id).where(SubagentBatchItemRow.id == item_id))
        if batch_id is None:
            return None, None
        batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
        if batch is None or not is_ordinary_batch_spec(batch.execution_spec):
            return None, batch
        item = (
            await session.execute(
                select(SubagentBatchItemRow)
                .where(
                    SubagentBatchItemRow.id == item_id,
                    SubagentBatchItemRow.lease_owner == lease_owner,
                    SubagentBatchItemRow.status.in_(statuses),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        return item, batch

    @staticmethod
    async def _write_owned_item(session: AsyncSession, item_id: str, lease_owner: str, values: dict[str, Any], *, statuses: tuple[str, ...] = ("leased", "running")) -> bool:
        # SQLite ignores FOR UPDATE. Fence at the write itself, not only the
        # earlier SELECT; never flush a dirty ORM snapshot over a newer claim.
        result = await session.execute(
            update(SubagentBatchItemRow)
            .where(
                SubagentBatchItemRow.id == item_id,
                SubagentBatchItemRow.lease_owner == lease_owner,
                SubagentBatchItemRow.status.in_(statuses),
                SubagentBatchItemRow.batch_id.in_(select(SubagentBatchRow.id).where(ordinary_batch(session))),
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    @finish_before_cancelling
    async def renew_item_lease(self, item_id: str, *, lease_owner: str, lease_seconds: int, now: datetime) -> dict[str, bool]:
        async with self._sf() as session:
            item, batch = await self._owned_item_for_update(session, item_id, lease_owner)
            if item is None or batch is None:
                cancel_requested = batch is not None and (batch.status == "cancelled" or await session.scalar(select(SubagentBatchItemRow.cancel_requested_at).where(SubagentBatchItemRow.id == item_id)) is not None)
                return {"valid": False, "cancel_requested": cancel_requested}
            if batch.continuation_status in ("pending", "dispatching"):
                await cancel_stopped_source_batches(session, now=now, batch_id=batch.id)
                if batch.continuation_status == "cancelled":
                    await session.commit()
                    return {"valid": False, "cancel_requested": True}
            if item.cancel_requested_at is not None or batch.status == "cancelled":
                return {"valid": False, "cancel_requested": True}
            expires_at = now + timedelta(seconds=lease_seconds)
            valid = await self._write_owned_item(session, item_id, lease_owner, {"lease_expires_at": expires_at, "stop_due_at": later(SubagentBatchItemRow.stop_due_at, grace_after(expires_at)), "updated_at": now})
            cancel_requested = False
            if not valid:
                await session.refresh(item)
                await session.refresh(batch)
                cancel_requested = item.cancel_requested_at is not None or batch.status == "cancelled"
            await session.commit()
            return {"valid": valid, "cancel_requested": cancel_requested}

    async def mark_item_running(self, item_id: str, *, lease_owner: str, now: datetime) -> bool:
        async with self._sf() as session:
            item, _batch = await self._owned_item_for_update(session, item_id, lease_owner, statuses=("leased",))
            if item is None or item.cancel_requested_at is not None:
                return False
            valid = await self._write_owned_item(session, item_id, lease_owner, {"status": "running", "started_at": now, "stop_started_at": now, "updated_at": now}, statuses=("leased",))
            await session.commit()
            return valid

    @finish_before_cancelling
    async def finalize_item(
        self,
        item_id: str,
        *,
        lease_owner: str,
        succeeded: bool,
        result: str | None,
        result_preview: str | None,
        result_truncated: bool,
        error: str | None,
        stop_reason: str | None,
        token_usage: dict[str, Any] | None,
        model_name: str | None,
        completed_at: datetime,
        acceptance_verdict: AcceptanceVerdict | None = None,
        result_artifact: dict[str, Any] | None = None,
        provider_failure: ProviderFailure | None = None,
        before_tool_dispatch: bool = False,
    ) -> bool:
        async with self._sf() as session:
            item, batch = await self._owned_item_for_update(session, item_id, lease_owner)
            if item is None:
                return False
            cancelled = item.cancel_requested_at is not None or batch is None or batch.status == "cancelled"
            values = {
                "lease_owner": None,
                "lease_expires_at": None,
                "model_name": model_name,
                "stop_reason": stop_reason,
                "token_usage": _accumulate_token_usage(item.token_usage, token_usage, at=completed_at, model_name=model_name),
                "updated_at": completed_at,
                "acceptance_verdict": None,
                "result_artifact": None,
                "not_before": None,
                "provider_retries": 0,
            }
            if cancelled:
                values.update(status="cancelled", error="Cancelled by user", completed_at=completed_at)
            elif succeeded:
                values.update(
                    status="succeeded",
                    acceptance_verdict=validate_acceptance_verdict(acceptance_verdict),
                    result=result,
                    result_artifact=result_artifact,
                    result_preview=result_preview,
                    result_truncated=result_truncated,
                    error=None,
                    completed_at=completed_at,
                )
            elif provider_failure is not None:
                # Provider retries spend a separate budget. Once a tool could
                # have started, even a charged automatic retry can repeat it.
                retries = item.provider_retries + 1
                safe_to_wait = provider_failure in ("outage", "rate_limit") and before_tool_dispatch is True and stop_reason != MODEL_STREAM_INTERRUPTED_STOP_REASON
                if safe_to_wait and retries <= MAX_ITEM_PROVIDER_RETRIES:
                    values.update(
                        status="pending",
                        attempt=max(0, item.attempt - 1),
                        started_at=None,
                        error=error,
                        not_before=completed_at + provider_backoff_delay(retries),
                        provider_retries=retries,
                    )
                else:
                    values.update(status="failed", error=error, completed_at=completed_at, provider_retries=retries)
            elif item.attempt < batch.max_attempts and stop_reason != MODEL_STREAM_INTERRUPTED_STOP_REASON:
                values.update(status="queued", error=error, started_at=None)
            else:
                values.update(status="failed", error=error, completed_at=completed_at)
                if stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON:
                    values.update(result=result, result_preview=result_preview, result_truncated=result_truncated, result_artifact=result_artifact)
            if not await self._write_owned_item(session, item_id, lease_owner, values):
                return False
            if batch is not None:
                # A SQLite parent read has no row lock: preserve a concurrent
                # pause before deriving the batch projection under our write lock.
                await session.refresh(batch)
                if not cancelled:
                    _record_provider_outcome(batch, None if succeeded else provider_failure)
                # A capped completion can retain useful output but cannot
                # satisfy a dependency. Paused batches may see no later poll.
                if values["status"] in ("failed", "cancelled") or (values["status"] == "succeeded" and stop_reason is not None):
                    await self._fail_blocked_dependencies(session, batch, now=completed_at)
                await self._refresh_batch_status(session, batch, now=completed_at)
            await session.commit()
            return True

    @finish_before_cancelling
    async def requeue_item_after_admission_failure(self, item_id: str, *, lease_owner: str, error: str | None, now: datetime) -> bool:
        """Release unadmitted work without consuming its execution attempt."""
        async with self._sf() as session:
            item, batch = await self._owned_item_for_update(session, item_id, lease_owner)
            if item is None:
                return False
            cancelled = item.cancel_requested_at is not None or batch is None or batch.status == "cancelled"
            values = {"lease_owner": None, "lease_expires_at": None, "updated_at": now}
            if cancelled:
                values.update(status="cancelled", error="Cancelled by user", completed_at=now)
            else:
                values.update(status="queued", attempt=max(0, item.attempt - 1), started_at=None, error=error)
            if not await self._write_owned_item(session, item_id, lease_owner, values):
                return False
            if batch is not None:
                await session.refresh(batch)
                await self._refresh_batch_status(session, batch, now=now)
            await session.commit()
            return True

    async def _refresh_batch_status(self, session: AsyncSession, batch: SubagentBatchRow, *, now: datetime, resuming: bool = False) -> None:
        counts = await self._counts(session, batch.id)
        terminal = sum(counts[state] for state in ITEM_TERMINAL_STATUSES)
        batch.updated_at = now
        if terminal >= batch.total_items:
            if _outage_paused(batch) and not resuming:
                return
            # Settling a waiting dependency must not launch a follow-up or
            # unpause a later retry. An independent item can finish last.
            if batch.status == "paused" and not resuming and counts["failed"]:
                item = SubagentBatchItemRow
                blocked = select(item.id).where(item.batch_id == batch.id, item.status == "failed", ~self._dependencies_ready())
                if await session.scalar(blocked.exists().select()):
                    return
            if batch.status != "cancelled":
                batch.status = "failed" if counts["failed"] > 0 and counts["succeeded"] == 0 else "completed"
            batch.completed_at = now
        elif resuming:
            batch.status = "queued"
        elif batch.status not in ("paused", "cancelled"):
            batch.status = "running"

    async def pause_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="pause")

    async def resume_batch(self, batch_id: str, *, user_id: str) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="resume")

    async def cancel_batch(self, batch_id: str, *, user_id: str, reason: str = "Cancelled by user", teardown: bool = False, only_open: bool = False) -> dict[str, Any] | None:
        return await self._set_control(batch_id, user_id=user_id, action="cancel", reason=reason, teardown=teardown, only_open=only_open)

    @finish_before_cancelling
    async def _set_control(self, batch_id: str, *, user_id: str, action: str, reason: str = "Cancelled by user", teardown: bool = False, only_open: bool = False) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        async with self._sf() as session:
            on = action != "resume" or await hold_account(session, user_id)
            if (only_open or action == "pause") and session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
            if batch is None or not conversations_access.owned_by(batch, user_id):
                return None
            if not teardown and not is_ordinary_batch_spec(batch.execution_spec):
                return None
            if only_open and batch.status not in BATCH_ACTIVE_STATUSES and batch.continuation_status not in ("pending", "dispatching"):
                live_id = (
                    await session.scalar(
                        select(RunRow.run_id)
                        .where(
                            RunRow.idempotency_key == batch_continuation_key(batch.id),
                            conversations_access.requested_by(RunRow, user_id),
                            RunRow.thread_id == batch.thread_id,
                            RunRow.origin_kind == "subagent_batch",
                            RunRow.status.in_(("pending", "running")),
                        )
                        .with_for_update()
                    )
                    if batch.continuation_status == "dispatched"
                    else None
                )
                if live_id is None:
                    return None
            if action == "pause" and batch.status in ("queued", "running"):
                batch.status = "paused"
            elif action == "resume" and batch.status == "paused":
                if not on:
                    raise AccountIsOff("This account is off")
                batch.execution_spec = _without_provider_outage(batch.execution_spec)
                await self._refresh_batch_status(session, batch, now=now, resuming=True)
            elif action == "cancel":
                await _cancel_locked_batch(session, batch, reason=reason, now=now)
            batch.updated_at = now
            await session.commit()
            return await self._with_counts(session, batch)

    @finish_before_cancelling
    async def retry_item(self, batch_id: str, item_id: str, *, user_id: str, retry_token: str | None = None, confirm_interruption: bool = False) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        async with self._sf() as session:
            on = await hold_account(session, user_id)
            batch = await session.get(SubagentBatchRow, batch_id, with_for_update=True)
            if batch is None or not conversations_access.owned_by(batch, user_id):
                return None
            if not is_ordinary_batch_spec(batch.execution_spec):
                return None
            item = await session.get(SubagentBatchItemRow, item_id, with_for_update=True)
            if item is None or item.batch_id != batch_id or item.status != "failed":
                return None
            # Older clients can retry ordinary failures, but cannot acknowledge
            # possible repeated actions without reviewing this exact failure.
            if retry_token is not None and retry_token != _retry_token(item):
                return None
            if item.stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON and (retry_token is None or confirm_interruption is not True):
                return None
            # Older workers could leave waiting descendants behind, especially
            # during a pause. Record their failure while the prerequisite is
            # still failed. A lost retry rolls back these writes as well.
            await self._fail_blocked_dependencies(session, batch, now=now)
            # SQLite ignores FOR UPDATE. Advance the generation with the reset
            # so a stale read stays stale even if the next attempt fails again.
            generation = item.retry_generation
            changed = await session.execute(
                update(SubagentBatchItemRow)
                .where(
                    SubagentBatchItemRow.id == item_id,
                    SubagentBatchItemRow.batch_id == batch_id,
                    SubagentBatchItemRow.status == "failed",
                    SubagentBatchItemRow.retry_generation == generation,
                    SubagentBatchItemRow.stop_reason == item.stop_reason,
                    SubagentBatchItemRow.cancel_requested_at.is_(None),
                    SubagentBatchItemRow.lease_owner.is_(None),
                    SubagentBatchItemRow.lease_expires_at.is_(None),
                )
                .values(
                    status="pending",
                    attempt=0,
                    retry_generation=(generation or 0) + 1,
                    stop_reason=None,
                    not_before=None,
                    provider_retries=0,
                    error=None,
                    result=None,
                    result_artifact=None,
                    result_preview=None,
                    result_truncated=False,
                    acceptance_verdict=None,
                    completed_at=None,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if changed.rowcount != 1:
                return None
            await session.refresh(item)
            # The write lock now protects the parent authority and cancellation checks.
            await session.refresh(batch)
            if not conversations_access.owned_by(batch, user_id) or batch.status == "cancelled" or not is_ordinary_batch_spec(batch.execution_spec):
                return None
            if batch.continuation_status in ("pending", "dispatching"):
                batch.continuation_status = "pending"
                await session.flush()
                await session.execute(
                    update(ExtensionExecutionLeaseRow)
                    .where(ExtensionExecutionLeaseRow.namespace == BATCH_CONTINUATION_NAMESPACE, ExtensionExecutionLeaseRow.resource_id == batch.id)
                    .values(expires_at=0, epoch=ExtensionExecutionLeaseRow.epoch + 1)
                )
            if batch.status != "paused":
                batch.status = "queued"
                batch.completed_at = None
                batch.updated_at = now
            if not on:
                raise AccountIsOff("This account is off")
            await session.commit()
            return self._item_dict(item)
