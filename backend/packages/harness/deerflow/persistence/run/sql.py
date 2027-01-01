"""SQLAlchemy-backed RunStore implementation.

Each method acquires and releases its own short-lived session.
Run status updates happen from background workers that may live
minutes -- we don't hold connections across long execution.
"""

from __future__ import annotations

import copy
import json
import sys
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, and_, case, column, delete, func, literal, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from deerflow.access import conversations as conversations_access
from deerflow.persistence.readers import lent_or_own
from deerflow.persistence.run.model import CompletedRunSnapshotRow, RunChangeClockRow, RunModelAnswerRow, RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountIsOff, hold_account
from deerflow.runtime.run_origin import origin_kind_of
from deerflow.runtime.runs.store.base import (
    SETTLED_TOKEN_RUN_STATUSES,
    CancelRequest,
    CancelTarget,
    LeaseRenewal,
    RunIdempotencyConflict,
    RunStore,
    StatusFinalization,
    canonical_run_created_at,
    normalize_run_created_at_iso,
)
from deerflow.runtime.user_context import AUTO, _AutoSentinel, resolve_user_id
from deerflow.scheduler.runtime import ScheduledLaunchClaim
from deerflow.utils.file_io import await_drained
from deerflow.utils.storable_text import without_nul
from deerflow.utils.time import coerce_iso


def _lease_expired_or_null(lease_col, cutoff: datetime):
    """SQLAlchemy filter: True when the lease is NULL or has expired past *cutoff*."""
    return or_(lease_col.is_(None), lease_col < cutoff)


def _without_inventory_capture():
    """Legacy terminal writers cannot bypass the opted-in atomic pair."""
    return func.coalesce(RunRow.kwargs_json["output_capture"]["version"].as_integer(), 0) != 2


def _captures_inventory(values):
    intent = values.get("output_capture") if isinstance(values, dict) else None
    return isinstance(intent, dict) and type(intent.get("version")) is int and intent["version"] == 2


def _origin_kind(operation_kind: str, metadata: Any) -> str | None:
    """Denormalized ``runs.origin_kind``: the server-owned origin of an agent run.

    Thread operations (checkpoint writes, deletes) never carry one, and a run
    without a well-formed ``deerflow_origin`` stays NULL (interactive/legacy).
    """
    return origin_kind_of(metadata) if operation_kind == "run" else None


class RunRepository(RunStore):
    supports_terminal_recovery = True
    supports_source_batch_cancellation = True
    supports_cancel_attribution = True
    supports_cancel_details = True
    supports_output_receipts = True
    supports_output_inventory = True
    supports_event_producer_fencing = True
    supports_run_inputs = True
    supports_queued_files = True

    async def mutate_run_inputs(self, run_id, change, *, user_id=None, owner_worker_id=None, delivery=None):
        from deerflow.runtime.runs.inputs import InputConflict, empty_input_state

        async with self._sf() as session:
            # An input append rewrites ``run_inputs_json`` only, so it publishes
            # no change position and no changed-run cursor observes it -- like a
            # progress snapshot, it is not a lifecycle-discovery signal, and
            # ``delete``/``delete_by_thread`` likewise stay off the clock
            # (#5516). It does read before it writes, though, so SQLite still
            # needs its write lock up front; ``BEGIN IMMEDIATE`` takes it
            # directly instead of borrowing it from a discarded clock bump.
            if session.bind.dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            row = (await session.execute(select(RunRow).where(RunRow.run_id == run_id).with_for_update())).scalar_one_or_none()
            if row is None or (user_id is not None and not conversations_access.requested_by(row, user_id)):
                raise InputConflict("Run not found")
            if owner_worker_id is not None:
                lease = row.lease_expires_at
                if row.owner_worker_id != owner_worker_id or (lease is not None and lease.replace(tzinfo=UTC) <= datetime.now(UTC)):
                    raise InputConflict("Run ownership changed")
            state = copy.deepcopy(row.run_inputs_json or empty_input_state())
            change(state, self._row_to_dict(row))
            if delivery is not None:
                # A completed receipt and the exact child message are one commit.
                # A terminal, cancelled or reclaimed worker cannot publish either.
                child = (await session.execute(select(RunRow).where(RunRow.run_id == delivery.run_id).with_for_update())).scalar_one_or_none()
                if child is None or not conversations_access.requested_by(child, user_id) or child.thread_id != row.thread_id:
                    raise InputConflict("Attachment run not found")
                changed = await session.execute(
                    update(RunRow)
                    .where(
                        RunRow.run_id == delivery.run_id,
                        RunRow.status == "running",
                        RunRow.cancel_action.is_(None),
                        RunRow.owner_worker_id == delivery.worker_id,
                        RunRow.lease_expires_at.is_(None) | self._live_lease_predicate(session),
                    )
                    .values(kwargs_json={**(child.kwargs_json or {}), "input": self._safe_json(delivery.message_input)})
                    .execution_options(synchronize_session=False)
                )
                if changed.rowcount != 1:
                    raise InputConflict("Attachment run ownership changed")
            state = self._safe_json(state)
            row.run_inputs_json = state
            await session.commit()
            return copy.deepcopy(state)

    async def list_input_runs(self, thread_id, *, user_id=None, limit=10):
        from deerflow.runtime.runs.inputs import MAX_VISIBLE_INPUTS, unresolved_file_receipts

        async with self._sf() as session:
            query = select(RunRow).where(RunRow.thread_id == thread_id, RunRow.run_inputs_json["items"][0]["id"].as_string().is_not(None))
            if user_id is not None:
                query = query.where(conversations_access.requested_by(RunRow, user_id))
            query = query.order_by(RunRow.created_at.desc(), RunRow.run_id.desc())
            recent = (await session.scalars(query.limit(limit))).all()
            result = [self._row_to_dict(row) for row in recent]
            if not recent or limit is None or len(recent) < limit:
                return result
            # Restrict the second query to this owner's older thread rows.
            # SQL filters out settled stages before the bounded result is read.
            last = recent[-1]
            items = RunRow.run_inputs_json["items"]
            expand = func.json_array_elements if session.bind.dialect.name == "postgresql" else func.json_each
            entries = expand(items).table_valued(column("value", JSON))
            file = entries.c.value
            unresolved = select(1).select_from(entries).where(file["attachment_stage"]["id"].as_string().is_not(None), file["status"].as_string().not_in(("applied", "cancelled"))).exists()
            older = query.where(or_(RunRow.created_at < last.created_at, and_(RunRow.created_at == last.created_at, RunRow.run_id < last.run_id)), unresolved).limit(MAX_VISIBLE_INPUTS)
            return result + [unresolved_file_receipts(self._row_to_dict(row)) for row in await session.scalars(older)]

    async def active_input_run(self, thread_id, *, user_id=None):
        async with self._sf() as session:
            query = select(RunRow.run_id).where(RunRow.thread_id == thread_id, RunRow.status.in_(("pending", "running")), RunRow.cancel_action.is_(None), RunRow.run_inputs_json["closed"].as_boolean().is_(False))
            if user_id is not None:
                query = query.where(conversations_access.requested_by(RunRow, user_id))
            return (await session.execute(query.order_by(RunRow.created_at.desc(), RunRow.run_id.desc()).limit(1))).scalar_one_or_none()

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, on_thread_admission=None, on_run_admitted=None) -> None:
        self._sf = session_factory
        self._on_thread_admission = on_thread_admission
        self._on_run_admitted = on_run_admitted

    @asynccontextmanager
    async def _terminal_session(self):
        # AsyncSession.__aexit__ shields close() but does not drain its task if
        # the caller is cancelled. Own the complete exit across repeated cancel.
        context = self._sf()
        session = await context.__aenter__()
        try:
            yield session
        except BaseException:
            await await_drained(context.__aexit__(*sys.exc_info()))
            raise
        else:
            await await_drained(context.__aexit__(None, None, None))

    @staticmethod
    async def _next_change_seq(session: AsyncSession) -> int:
        dialect = session.bind.dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert
        else:  # pragma: no cover - configured databases are SQLite/Postgres
            raise RuntimeError(f"unsupported run-change clock dialect: {dialect}")
        await session.execute(insert(RunChangeClockRow).values(id=1, value=0).on_conflict_do_nothing(index_elements=[RunChangeClockRow.id]))
        value = await session.scalar(update(RunChangeClockRow).where(RunChangeClockRow.id == 1).values(value=RunChangeClockRow.value + 1).returning(RunChangeClockRow.value))
        if value is None:
            raise RuntimeError("run-change clock did not return a position")
        return int(value)

    @staticmethod
    def _live_lease_predicate(session: AsyncSession, lease=RunRow.lease_expires_at):
        # PostgreSQL clock_timestamp is evaluated after the row lock below,
        # unlike transaction-start now(). SQLite evaluates its clock at UPDATE.
        if session.bind.dialect.name == "postgresql":
            return lease > func.clock_timestamp()
        return func.julianday(lease) > func.julianday("now")

    @staticmethod
    async def _lock_owned_row(session: AsyncSession, run_id: str) -> None:
        if session.bind.dialect.name == "postgresql":
            await session.execute(select(RunRow.run_id).where(RunRow.run_id == run_id).with_for_update())

    @staticmethod
    def _normalize_model_name(model_name: str | None) -> str | None:
        """Normalize model_name for storage: strip whitespace, truncate to 128 chars."""
        if model_name is None:
            return None
        if not isinstance(model_name, str):
            model_name = str(model_name)
        normalized = model_name.strip()
        if len(normalized) > 128:
            normalized = normalized[:128]
        return normalized

    @staticmethod
    def _safe_json(obj: Any) -> Any:
        """Ensure obj is JSON-serializable. Falls back to model_dump() or str().

        A NUL is left out: PostgreSQL keeps one in JSON, but then refuses every
        query that reads a field of it, the one that ends the run included.
        """
        if obj is None:
            return None
        if isinstance(obj, str):
            return without_nul(obj)
        if isinstance(obj, (int, float, bool)):
            return obj
        if isinstance(obj, dict):
            return {without_nul(k) if isinstance(k, str) else k: RunRepository._safe_json(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [RunRepository._safe_json(v) for v in obj]
        if hasattr(obj, "model_dump"):
            try:
                return RunRepository._safe_json(obj.model_dump())
            except Exception:
                pass
        if hasattr(obj, "dict"):
            try:
                return RunRepository._safe_json(obj.dict())
            except Exception:
                pass
        try:
            json.dumps(obj)
            return obj
        except (TypeError, ValueError):
            return without_nul(str(obj))

    @staticmethod
    def _row_to_dict(row: RunRow) -> dict[str, Any]:
        d = row.to_dict()
        # Remap JSON columns to match RunStore interface
        d["metadata"] = d.pop("metadata_json", {})
        d["kwargs"] = d.pop("kwargs_json", {})
        d["run_inputs"] = d.pop("run_inputs_json", None)
        d["idempotency_request"] = d.pop("idempotency_request_json", None)
        # Convert datetime to ISO string for consistency with MemoryRunStore.
        # SQLite drops tzinfo on read despite ``DateTime(timezone=True)`` —
        # ``coerce_iso`` normalizes naive datetimes as UTC.
        for key in ("created_at", "updated_at", "lease_expires_at", "cancel_requested_at"):
            val = d.get(key)
            if isinstance(val, datetime):
                d[key] = coerce_iso(val)
        return d

    async def put(
        self,
        run_id,
        *,
        thread_id,
        assistant_id=None,
        user_id: str | None | _AutoSentinel = AUTO,
        model_name: str | None = None,
        status="pending",
        operation_kind: str = "run",
        multitask_strategy="reject",
        metadata=None,
        kwargs=None,
        error=None,
        stop_reason: str | None = None,
        goal_verdict: dict[str, Any] | None = None,
        created_at=None,
        follow_up_to_run_id=None,
        owner_worker_id: str | None = None,
        lease_expires_at: str | None = None,
        idempotency_key: str | None = None,
        evidence_origin: str = "unknown",
        evidence_agent_id: str | None = None,
        idempotency_request: dict[str, Any] | None = None,
    ):
        """Insert or update a run row.

        ``RunManager`` retries ``put`` after transient SQLite failures.  Making
        this operation idempotent prevents a successful-but-unacknowledged first
        commit from turning the retry into a primary-key failure.
        """
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.put")
        now = datetime.now(UTC)
        created = datetime.fromisoformat(created_at) if created_at else now
        lease_dt = datetime.fromisoformat(lease_expires_at) if lease_expires_at else None
        values = {
            "thread_id": thread_id,
            "evidence_origin": evidence_origin,
            "evidence_agent_id": evidence_agent_id,
            "assistant_id": assistant_id,
            "user_id": resolved_user_id,
            "model_name": self._normalize_model_name(model_name),
            "status": status,
            "operation_kind": operation_kind,
            "multitask_strategy": multitask_strategy,
            "metadata_json": self._safe_json(metadata) or {},
            "kwargs_json": self._safe_json(kwargs) or {},
            "error": error,
            "stop_reason": stop_reason,
            "goal_verdict": self._safe_json(goal_verdict),
            "follow_up_to_run_id": follow_up_to_run_id,
            "owner_worker_id": owner_worker_id,
            "lease_expires_at": lease_dt,
            "idempotency_key": idempotency_key,
            "idempotency_request_json": self._safe_json(idempotency_request),
            "origin_kind": _origin_kind(operation_kind, metadata),
            "updated_at": now,
        }
        async with self._sf() as session:
            on = operation_kind != "run" or status not in ("pending", "running") or await hold_account(session, resolved_user_id)
            values["change_seq"] = await self._next_change_seq(session)
            row = await session.get(RunRow, run_id)
            from deerflow.runtime.runs.output import OutputEvidenceError

            if _captures_inventory(row.kwargs_json if row is not None else values["kwargs_json"]):
                if row is None and status in {"success", "error", "timeout", "interrupted"} or row is not None and any(getattr(row, key) != values[key] for key in ("status", "kwargs_json", "user_id", "thread_id", "owner_worker_id")):
                    raise OutputEvidenceError() from None
            if row is None:
                if not on:
                    raise AccountIsOff("This account is off")
                # Explicit None writes JSON null. Reserve SQL NULL for runs
                # from before answer history, including on a retried put.
                row = RunRow(run_id=run_id, model_record=None, created_at=created, evidence_seal_state="pending", run_incarnation=uuid4().hex, producer_epoch=uuid4().hex, producer_state="open", **values)
                session.add(row)
            else:
                for key, value in values.items():
                    setattr(row, key, value)
            await session.flush()
            admitted = self._row_to_dict(row)
            await session.commit()
            return admitted

    async def seal_evidence(self, run_id: str, *, owner_worker_id: str, receipt) -> bool:
        """Persist a completed drain and changed-run position in one fenced transaction."""
        from deerflow.runtime.events.evidence import JournalSealReceipt

        if not isinstance(receipt, JournalSealReceipt) or receipt.session_factory is not self._sf or receipt.run_id != run_id:
            return False
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.thread_id == receipt.thread_id,
                    RunRow.owner_worker_id == owner_worker_id,
                    or_(RunRow.lease_expires_at.is_(None), RunRow.lease_expires_at > datetime.now(UTC)),
                    RunRow.evidence_retention_revision == receipt.retention_revision,
                    RunRow.status.in_(("success", "error", "timeout", "interrupted")),
                    RunRow.evidence_seal_state == "pending",
                )
                .values(evidence_seal_state="sealed", evidence_revision=uuid4().hex, evidence_upper_seq=receipt.upper_event_seq, evidence_event_count=receipt.event_count, change_seq=change_seq)
            )
            await session.commit()
            return result.rowcount != 0

    async def mark_evidence_partial(self, run_id: str, *, owner_worker_id: str, error: str) -> bool:
        """Make a failed seal discoverable without changing business outcome."""
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.owner_worker_id == owner_worker_id,
                    or_(RunRow.lease_expires_at.is_(None), RunRow.lease_expires_at > datetime.now(UTC)),
                    RunRow.evidence_seal_state == "pending",
                )
                .values(evidence_seal_state="partial", evidence_seal_error=without_nul(error)[:512], evidence_revision=uuid4().hex, change_seq=change_seq)
            )
            await session.commit()
            return result.rowcount != 0

    async def get(
        self,
        run_id,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.get")
        return await await_drained(self._get_owned(run_id, resolved_user_id=resolved_user_id))

    async def _get_owned(self, run_id, *, resolved_user_id):
        """Keep the complete read and session alive until native work settles."""
        async with self._terminal_session() as session:
            row = await session.get(RunRow, run_id)
            if row is None:
                return None
            if resolved_user_id is not None and not conversations_access.requested_by(row, resolved_user_id):
                return None
            return self._row_to_dict(row)

    async def get_by_idempotency_key(self, key):
        async with self._sf() as session:
            row = (await session.execute(select(RunRow).where(RunRow.idempotency_key == key))).scalar_one_or_none()
            return self._row_to_dict(row) if row is not None else None

    async def get_in_session(
        self,
        session: AsyncSession,
        run_id: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        """Read through a compatible caller transaction without another checkout.

        Keep custom ``get`` implementations and differently bound databases
        on their normal read path. The caller owns this session's lifetime.
        """
        if type(self).get is not RunRepository.get or session.bind is not self._sf.kw.get("bind"):
            return await self.get(run_id, user_id=user_id)
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.get")
        row = await session.get(RunRow, run_id)
        if row is None or (resolved_user_id is not None and not conversations_access.requested_by(row, resolved_user_id)):
            return None
        return self._row_to_dict(row)

    async def list_changed(
        self,
        *,
        after_change_seq: int,
        after_run_id: str,
        user_id: str | None | _AutoSentinel = AUTO,
        limit: int = 100,
        visibility: ColumnElement[bool] | None = None,
    ) -> list[dict[str, Any]]:
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.list_changed")
        stmt = select(RunRow).where(
            RunRow.operation_kind == "run",
            or_(
                RunRow.change_seq > after_change_seq,
                and_(RunRow.change_seq == after_change_seq, RunRow.run_id > after_run_id),
            ),
        )
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))
        if visibility is not None:
            stmt = stmt.where(visibility)
        stmt = stmt.order_by(RunRow.change_seq.asc(), RunRow.run_id.asc()).limit(limit)
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(row) for row in result.scalars()]

    async def latest_change(self, *, user_id: str, visibility: ColumnElement[bool] | None = None) -> tuple[int, str] | None:
        """The caller's newest run-change position ``(change_seq, run_id)``, or ``None``.

        Seeds the activity feed cursor: one backward seek on
        ``ix_runs_user_change_seq``. ``user_id`` is always an explicit owner id.
        """
        stmt = select(RunRow.change_seq, RunRow.run_id).where(conversations_access.requested_by(RunRow, user_id)).order_by(RunRow.change_seq.desc(), RunRow.run_id.desc()).limit(1)
        if visibility is not None:
            stmt = stmt.where(visibility)
        async with self._sf() as session:
            row = (await session.execute(stmt)).first()
        return (int(row.change_seq), str(row.run_id)) if row is not None else None

    async def list_by_thread(
        self,
        thread_id,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
        limit=100,
        before_created_at: str | None = None,
        before_run_id: str | None = None,
    ):
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.list_by_thread")
        stmt = select(RunRow).where(RunRow.thread_id == thread_id, RunRow.operation_kind == "run")
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))
        if before_created_at and before_run_id:
            cursor_dt = datetime.fromisoformat(normalize_run_created_at_iso(before_created_at))
            if cursor_dt.tzinfo is None:
                cursor_dt = cursor_dt.replace(tzinfo=UTC)
            else:
                cursor_dt = cursor_dt.astimezone(UTC)
            stmt = stmt.where(
                or_(
                    RunRow.created_at < cursor_dt,
                    and_(RunRow.created_at == cursor_dt, RunRow.run_id < before_run_id),
                )
            )
        # Keyset pages filter on (created_at, run_id) after thread_id. Existing
        # indexes are (thread_id) and (thread_id, status), so each page still
        # sorts matching rows. A covering (thread_id, created_at, run_id) index
        # is a follow-up if deep paging shows up in profiles.
        stmt = stmt.order_by(RunRow.created_at.desc(), RunRow.run_id.desc()).limit(limit)
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(r) for r in result.scalars()]

    async def list_by_thread_created_at(self, thread_id, *, user_id, created_at):
        timestamp = datetime.fromisoformat(canonical_run_created_at(created_at))
        async with self._sf() as session:
            result = await session.execute(select(RunRow).where(RunRow.thread_id == thread_id, conversations_access.requested_by(RunRow, user_id), RunRow.created_at == timestamp))
            return [self._row_to_dict(row) for row in result.scalars()]

    async def hidden_for_candidates(self, thread_id, candidates, live, *, user_id, session=None):
        """Project only visibility facts relevant to one bounded journal batch.

        A source can have arbitrarily many attempts. Stream those facts and
        retain just its newest edit, plus failed attempts in this batch.
        """
        if not candidates:
            return set()
        source = RunRow.metadata_json["regenerate_from_run_id"].as_string()
        kind = RunRow.metadata_json["replay_kind"].as_string()
        # The newest edit can be overridden in memory. Keep enough runners-up
        # for that case without binding an unbounded list of live identifiers.
        edit_first = case((kind == "edit", 1), else_=0)
        rank = func.row_number().over(partition_by=source, order_by=(edit_first.desc(), RunRow.created_at.desc(), RunRow.run_id.desc()))
        succeeded = func.max(case((and_(RunRow.operation_kind == "run", RunRow.status == "success"), 1), else_=0)).over(partition_by=source)
        facts = select(RunRow.run_id, source.label("source"), kind.label("kind"), succeeded.label("succeeded"), RunRow.status, RunRow.created_at, rank.label("position")).where(
            RunRow.thread_id == thread_id,
            source.is_not(None),
            source != "",
            or_(source.in_(candidates), and_(kind == "edit", RunRow.run_id.in_(candidates))),
        )
        if user_id is not None:
            facts = facts.where(conversations_access.requested_by(RunRow, user_id))
        ranked = facts.subquery().c
        query = select(ranked.run_id, ranked.source, ranked.kind, ranked.succeeded, ranked.status, ranked.created_at).where(or_(ranked.position <= 1 + len(live), ranked.run_id.in_(candidates))).order_by(ranked.position.desc())
        successful, failed, latest = set(), set(), {}

        def edit(run_id, original, status, created):
            if run_id in candidates and status in {"error", "timeout", "interrupted"}:
                failed.add(run_id)
            if original in candidates and (original not in latest or created >= latest[original][0]):
                latest[original] = created, status

        async with lent_or_own(session, self._sf) as reader:
            rows = await reader.stream(query.execution_options(yield_per=32))
            try:
                async for run_id, original, replay, succeeded, status, created in rows:
                    if succeeded and original in candidates:
                        successful.add(original)
                    if replay == "edit" and run_id not in live:
                        edit(run_id, original, status, coerce_iso(created))
            finally:
                await rows.close()

        # Regeneration uses the last live attempt in registry order. Edits
        # replace the matching persisted run and compete by creation time.
        for run_id, (original, replay, operation, status, created) in live.items():
            if not isinstance(original, str) or not original:
                continue
            if operation == "run" and original in candidates:
                successful.discard(original)
                if status == "success":
                    successful.add(original)
            if replay == "edit":
                edit(run_id, original, status, created)
        return successful | failed | {key for key, (_, status) in latest.items() if status in {"pending", "running", "success"}}

    async def list_successful_regenerate_sources(
        self,
        thread_id,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.list_successful_regenerate_sources")
        source = RunRow.metadata_json["regenerate_from_run_id"].as_string()
        stmt = select(source).where(
            RunRow.thread_id == thread_id,
            RunRow.operation_kind == "run",
            RunRow.status == "success",
            source.is_not(None),
            source != "",
        )
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))
        async with self._sf() as session:
            result = await session.execute(stmt)
            return {value for value in result.scalars() if isinstance(value, str) and value}

    async def list_edit_regenerate_runs(
        self,
        thread_id,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.list_edit_regenerate_runs")
        replay_kind = RunRow.metadata_json["replay_kind"].as_string()
        source = RunRow.metadata_json["regenerate_from_run_id"].as_string()
        stmt = select(RunRow).where(
            RunRow.thread_id == thread_id,
            replay_kind == "edit",
            source.is_not(None),
            source != "",
        )
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))
        stmt = stmt.order_by(RunRow.created_at.asc())
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(row) for row in result.scalars()]

    async def get_many_by_thread(
        self,
        thread_id,
        run_ids,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        if not run_ids:
            return {}
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.get_many_by_thread")
        stmt = select(RunRow).where(RunRow.thread_id == thread_id, RunRow.operation_kind == "run", RunRow.run_id.in_(run_ids))
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))
        async with self._sf() as session:
            result = await session.execute(stmt)
            return {row.run_id: self._row_to_dict(row) for row in result.scalars()}

    @staticmethod
    def _terminal_values(status, error, stop_reason):
        # No lifecycle-reason allowlist: capacity and extension reasons remain
        # valid. Validate column shape before opening a SQL transaction.
        if status not in {"success", "error", "timeout", "interrupted"}:
            raise ValueError("Invalid terminal status")
        if error is not None and not isinstance(error, str):
            raise ValueError("Invalid terminal error")
        if stop_reason is not None and (not isinstance(stop_reason, str) or len(stop_reason) > 50):
            raise ValueError("Invalid terminal reason")
        return {"status": status, "error": error, "stop_reason": stop_reason, "updated_at": datetime.now(UTC)}

    async def finalize_owned(
        self,
        run_id,
        *,
        owner_worker_id,
        expected_change_seq,
        expected_status,
        expected_cancel_action,
        require_lease,
        status,
        error=None,
        stop_reason=None,
        output_receipt=None,
        inventory_evidence=None,
        goal_verdict=None,
        source_hard_stop=None,
    ) -> bool:
        """Own a requested seal through native SQL work and transaction exit."""
        fields = {
            "owner_worker_id": owner_worker_id,
            "expected_change_seq": expected_change_seq,
            "expected_status": expected_status,
            "expected_cancel_action": expected_cancel_action,
            "require_lease": require_lease,
            "status": status,
            "error": error,
            "stop_reason": stop_reason,
        }
        if source_hard_stop is not None:
            fields["source_hard_stop"] = source_hard_stop
        if inventory_evidence is not None:
            fields["inventory_evidence"] = inventory_evidence
        if goal_verdict is not None:
            fields["goal_verdict"] = goal_verdict
        if output_receipt is not None:
            from deerflow.runtime.runs.output import validate_receipt_status
            from deerflow.runtime.runs.terminal import TerminalWriteFailure, exception_classification

            try:
                fields["output_receipt"] = validate_receipt_status(output_receipt, status)
            except Exception as exc:
                raise TerminalWriteFailure("validation_refused", exception_classification(exc)) from None
            return await await_drained(self._finalize_owned(run_id, **fields))
        return await self._finalize_owned(run_id, **fields)

    async def _finalize_owned(
        self,
        run_id,
        *,
        owner_worker_id,
        expected_change_seq,
        expected_status,
        expected_cancel_action,
        require_lease,
        status,
        error=None,
        stop_reason=None,
        output_receipt=None,
        inventory_evidence=None,
        goal_verdict=None,
        source_hard_stop=None,
    ) -> bool:
        """CAS finalization, with explicit pre-commit versus ambiguous failure phases."""
        from deerflow.runtime.runs.output import OUTPUT_EVIDENCE_KEY, OutputEvidenceError, capture_from_kwargs, receipt_from_kwargs, receipt_to_dict
        from deerflow.runtime.runs.terminal import TerminalWriteFailure, exception_classification

        try:
            values = self._terminal_values(status, error, stop_reason)
            if goal_verdict is not None:
                values["goal_verdict"] = self._safe_json(goal_verdict)
            if expected_status not in {"pending", "running", "interrupted"} or not owner_worker_id or type(expected_change_seq) is not int:
                raise ValueError("Invalid terminal fence")
            wanted = None
            if inventory_evidence is not None and output_receipt is None:
                raise OutputEvidenceError()
            if output_receipt is not None:
                from deerflow.runtime.runs.output import validate_receipt_status

                wanted = validate_receipt_status(output_receipt, status)
        except Exception as exc:
            raise TerminalWriteFailure("validation_refused", exception_classification(exc)) from None

        try:
            async with self._terminal_session() as session:
                committing = False
                try:
                    values["change_seq"] = await self._next_change_seq(session)
                    if wanted is not None:
                        # Preserve the established global clock -> run-row lock
                        # order. Receipt JSON is merged only from this locked row.
                        row = await session.scalar(select(RunRow).where(RunRow.run_id == run_id).with_for_update().execution_options(populate_existing=True))
                        if (
                            row is None
                            or not conversations_access.requested_by(row, wanted.owner_user_id)
                            or row.thread_id != wanted.thread_id
                            or row.run_id != wanted.run_id
                            or row.operation_kind != "run"
                            or capture_from_kwargs(row.kwargs_json) is None
                            or wanted.kind == "text"
                            and row.cancel_action is not None
                        ):
                            return False
                        intent = capture_from_kwargs(row.kwargs_json)
                        if intent.version == 2:
                            from deerflow.runtime.runs.output_inventory import INVENTORY_EVIDENCE_KEY, inventory_evidence_from_kwargs, inventory_evidence_to_dict, validate_inventory_pair

                            wanted, inventory_evidence = validate_inventory_pair(wanted, inventory_evidence, status=status)
                            saved_inventory = inventory_evidence_from_kwargs(row.kwargs_json)
                        elif inventory_evidence is not None:
                            return False
                        else:
                            saved_inventory = None
                        saved = receipt_from_kwargs(row.kwargs_json)
                        if intent.version == 2 and (saved is None) != (saved_inventory is None):
                            return False
                        if saved is not None:
                            try:
                                validate_receipt_status(saved, row.status)
                                if intent.version == 2:
                                    validate_inventory_pair(saved, saved_inventory, status=row.status)
                            except OutputEvidenceError:
                                return False
                        if row.status in {"success", "error", "timeout", "interrupted"}:
                            if not (
                                row.status == "interrupted"
                                and status == "error"
                                and row.cancel_action == "rollback"
                                and wanted.kind == "unavailable"
                                and wanted.reason == "cancelled"
                                and saved == wanted
                                and saved_inventory == inventory_evidence
                            ):
                                return False
                        elif saved is not None:
                            return False
                        elif intent.version == 2 and not self._inventory_transition_authorized(inventory_evidence, wanted, expected_cancel_action, owner_worker_id, expected_change_seq, expected_status, status, row.cancel_actor_kind):
                            return False
                        values["kwargs_json"] = {**deepcopy(row.kwargs_json), OUTPUT_EVIDENCE_KEY: receipt_to_dict(wanted)}
                        if intent.version == 2:
                            values["kwargs_json"][INVENTORY_EVIDENCE_KEY] = inventory_evidence_to_dict(inventory_evidence)
                    conditions = [
                        RunRow.run_id == run_id,
                        RunRow.owner_worker_id == owner_worker_id,
                        RunRow.change_seq == expected_change_seq,
                        RunRow.status == expected_status,
                        RunRow.cancel_action == expected_cancel_action,
                    ]
                    if wanted is None:
                        conditions.append(_without_inventory_capture())
                    if require_lease:
                        # PostgreSQL now() is frozen at transaction start. A
                        # writer waiting for a lock must use the current clock.
                        clock = func.clock_timestamp() if session.bind.dialect.name == "postgresql" else func.strftime("%Y-%m-%d %H:%M:%f", "now")
                        conditions.append(RunRow.lease_expires_at > clock)
                    else:
                        conditions.append(RunRow.lease_expires_at.is_(None))
                    result = await session.execute(update(RunRow).where(*conditions).values(**values).returning(RunRow.run_id))
                    matched = result.first() is not None
                    if matched:
                        from deerflow.runtime.runs.delivery import DELIVERY_INCOMPLETE_STOP_REASON
                        from deerflow.runtime.runs.schemas import GOAL_RUN_HARD_STOP_REASONS

                        delivery_hard_stop = status == "error" and stop_reason == DELIVERY_INCOMPLETE_STOP_REASON and source_hard_stop in GOAL_RUN_HARD_STOP_REASONS
                        if stop_reason in GOAL_RUN_HARD_STOP_REASONS or delivery_hard_stop:
                            from deerflow.persistence.subagent_batches.sql import cancel_stopped_source_batches

                            await cancel_stopped_source_batches(session, now=values["updated_at"], run_id=run_id, delivery_hard_stop=delivery_hard_stop)
                    committing = True
                    await session.commit()
                    return matched
                except Exception as exc:
                    outcome = "unknown"
                    if not committing:
                        try:
                            await await_drained(session.rollback())
                        except Exception:
                            pass
                        else:
                            outcome = "rolled_back"
                    raise TerminalWriteFailure(outcome, exception_classification(exc)) from None
        except TerminalWriteFailure:
            raise
        except Exception as exc:
            raise TerminalWriteFailure("unknown", exception_classification(exc)) from None

    @staticmethod
    def _inventory_transition_authorized(inventory, output, action, owner_worker_id, change_seq, status, terminal_status, actor_kind=None):
        if inventory.kind == "event":
            return True
        from deerflow.runtime.runs.inventory_finalization import InventoryFinalizationAttempt, _current_inventory_authority

        authority = _current_inventory_authority()
        if inventory.reason == "prestart_not_enumerated":
            return (
                isinstance(authority, tuple)
                and len(authority) == 4
                and authority[0] == "prestart"
                and authority[2:] == (output, inventory)
                and authority[1].startup_phase.value == "closed"
                and authority[1].prestart_outcome.reason == output.reason
            )
        return (
            inventory.reason == "cancellation_after_inventory_not_enumerated"
            and isinstance(authority, InventoryFinalizationAttempt)
            and authority._decision is not None
            and (owner_worker_id, change_seq, status) == authority._decision._basis[:3]
            and authority._cleanup is not None
            and authority._cleanup.action == authority._decision.action
            and terminal_status == ("interrupted" if authority._cleanup.action == "interrupt" and actor_kind != "operator" else "error")
            and authority._action_bound
            and action == authority._action_basis
            and authority._output == output
            and authority._inventory == inventory
        )

    async def update_status(self, run_id, status, *, error=None, stop_reason=None, goal_verdict=None, owner_worker_id=None) -> bool:
        values: dict[str, Any] = {"status": status, "updated_at": datetime.now(UTC)}
        if error is not None:
            values["error"] = error
        if stop_reason is not None:
            values["stop_reason"] = stop_reason
        if goal_verdict is not None:
            values["goal_verdict"] = self._safe_json(goal_verdict)
        # Guard: only transition rows that are still active. ``interrupted`` is
        # included because the rollback path goes ``running → interrupted``
        # (cancel acknowledged) then ``interrupted → error`` (task finalize).
        # ``error`` and ``success`` remain locked so a peer's takeover (or a
        # completed run) cannot be overwritten by a late writer.
        async with self._sf() as session:
            values["change_seq"] = await self._next_change_seq(session)
            conditions = [RunRow.run_id == run_id, RunRow.status.in_(("pending", "running", "interrupted"))]
            if status in {"success", "error", "timeout", "interrupted"}:
                # Legacy terminal writers cannot bypass the opted-in atomic pair.
                conditions.append(_without_inventory_capture())
            if owner_worker_id is not None:
                await self._lock_owned_row(session, run_id)
                conditions.extend([RunRow.owner_worker_id == owner_worker_id, self._live_lease_predicate(session)])
                if status != "error":
                    conditions.append(RunRow.status.in_(("pending", "running")))
                if status == "success":
                    conditions.append(RunRow.cancel_action.is_(None))
            result = await session.execute(update(RunRow).where(*conditions).values(**values))
            await session.commit()
            return result.rowcount != 0

    async def start_run(self, run_id: str) -> bool:
        """Start only a still-pending run; cancelled rows must not be resurrected."""
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.status == "pending",
                    RunRow.cancel_action.is_(None),
                )
                .values(status="running", updated_at=datetime.now(UTC), change_seq=change_seq)
            )
            await session.commit()
            return result.rowcount != 0

    async def update_model_name(self, run_id, model_name):
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            await session.execute(
                update(RunRow)
                .where(RunRow.run_id == run_id)
                .values(
                    model_name=self._normalize_model_name(model_name),
                    updated_at=datetime.now(UTC),
                    change_seq=change_seq,
                )
            )
            await session.commit()

    async def delete(
        self,
        run_id,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ):
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.delete")
        async with self._sf() as session:
            if session.bind.dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            row = await session.get(RunRow, run_id, with_for_update=True)
            if row is None:
                return
            if resolved_user_id is not None and not conversations_access.requested_by(row, resolved_user_id):
                return
            await session.execute(delete(CompletedRunSnapshotRow).where(CompletedRunSnapshotRow.run_id == run_id))
            if row.model_record is not None:
                await session.execute(delete(RunModelAnswerRow).where(RunModelAnswerRow.run_id == run_id))
            await session.delete(row)
            await session.commit()

    async def delete_by_thread(
        self,
        thread_id: str,
        *,
        user_id: str | None | _AutoSentinel = AUTO,
    ) -> int:
        """Delete a thread's historical runs, keeping internal operation rows.

        Only ``operation_kind == "run"`` rows are removed. The same table holds
        durable thread-operation reservations (checkpoint writes, artifact
        writes, branches and thread deletions) that their own release path owns
        through ``delete_thread_operation``; deleting the reservation currently
        protecting a thread deletion would drop the cross-worker exclusion in
        the middle of that request.

        The bulk delete deliberately does not bump the run-change clock, matching
        the single-row :meth:`delete` and keeping thread cleanup away from
        ``run_change_clock`` (#5516). ``user_id`` follows the same three-state
        convention as the rest of this repository: ``AUTO`` reads the request
        context (raising when there is none), an explicit id scopes the delete,
        and ``None`` skips the owner filter for migration/CLI callers.
        """
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.delete_by_thread")

        conditions = [
            RunRow.thread_id == thread_id,
            RunRow.operation_kind == "run",
        ]
        if resolved_user_id is not None:
            conditions.append(conversations_access.requested_by(RunRow, resolved_user_id))

        async with self._sf() as session:
            if session.bind.dialect.name == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            # The run-row lock serializes snapshot creation and cleanup on PG;
            # SQLite's immediate transaction supplies the equivalent fence.
            # Acquire locks in a separate statement: READ COMMITTED must take a
            # fresh snapshot after waiting for an in-flight snapshot creator.
            await session.execute(select(RunRow.run_id).where(*conditions).with_for_update())
            await session.execute(delete(CompletedRunSnapshotRow).where(CompletedRunSnapshotRow.run_id.in_(select(RunRow.run_id).where(*conditions))))
            # An answer and its parent model_record are committed together.
            count, histories = (await session.execute(select(func.count(), func.count(RunRow.model_record)).select_from(RunRow).where(*conditions))).one()
            if histories:
                await session.execute(delete(RunModelAnswerRow).where(RunModelAnswerRow.run_id.in_(select(RunRow.run_id).where(*conditions))))
            if count:
                await session.execute(delete(RunRow).where(*conditions))
            await session.commit()
            return count

    async def delete_thread_operation(self, run_id: str, *, user_id: str | None) -> None:
        """Release a reservation using its captured owner, not request context."""
        await self.delete(run_id, user_id=user_id)

    async def release_owned_checkpoint_reservation(self, run_id: str, *, user_id: str, thread_id: str, owner_worker_id: str, expected_change_seq: int) -> bool:
        """Own one conditional release, including native commit/session exit."""
        if any(type(value) is not str or not value for value in (run_id, user_id, thread_id, owner_worker_id)) or type(expected_change_seq) is not int or expected_change_seq < 0:
            raise ValueError("Checkpoint reservation release scope is invalid") from None
        return await await_drained(self._release_owned_checkpoint_reservation(run_id, user_id=user_id, thread_id=thread_id, owner_worker_id=owner_worker_id, expected_change_seq=expected_change_seq))

    async def _release_owned_checkpoint_reservation(self, run_id: str, *, user_id: str, thread_id: str, owner_worker_id: str, expected_change_seq: int) -> bool:
        async with self._terminal_session() as session:
            # Preserve the global writer order even though the deleted row
            # has no remaining change position to publish.
            await self._next_change_seq(session)
            result = await session.execute(
                delete(RunRow).where(
                    RunRow.run_id == run_id,
                    conversations_access.requested_by(RunRow, user_id),
                    RunRow.thread_id == thread_id,
                    RunRow.operation_kind == "checkpoint_write",
                    RunRow.owner_worker_id == owner_worker_id,
                    RunRow.change_seq == expected_change_seq,
                    RunRow.status == "pending",
                    RunRow.cancel_action.is_(None),
                )
            )
            await session.commit()
            return result.rowcount == 1

    async def list_pending(self, *, before=None):
        if before is None:
            before_dt = datetime.now(UTC)
        elif isinstance(before, datetime):
            before_dt = before
        else:
            before_dt = datetime.fromisoformat(before)
        stmt = select(RunRow).where(RunRow.operation_kind == "run", RunRow.status == "pending", RunRow.created_at <= before_dt).order_by(RunRow.created_at.asc())
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(r) for r in result.scalars()]

    async def list_active_by_user(self, user_id: str) -> list[dict[str, Any]]:
        """Return this account's runs that are still ``pending`` or ``running``."""
        stmt = select(RunRow).where(RunRow.operation_kind == "run", conversations_access.requested_by(RunRow, user_id), RunRow.status.in_(("pending", "running"))).order_by(RunRow.created_at.asc())
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(row) for row in result.scalars()]

    async def list_inflight_by_metadata(self, key: str, value: str | None = None) -> list[dict[str, Any]]:
        """Read currently leased runs for an operator, independent of task registries.

        Filter literal JSON keys in Python after selecting the active leased set.
        This preserves missing/null and empty-string semantics on both databases.
        """
        stmt = select(RunRow).where(RunRow.operation_kind == "run", RunRow.status.in_(("pending", "running")), RunRow.lease_expires_at > datetime.now(UTC)).order_by(RunRow.created_at.asc(), RunRow.run_id.asc())
        async with self._sf() as session:
            rows = (await session.execute(stmt)).scalars()
            return [self._row_to_dict(row) for row in rows if isinstance(row.metadata_json, dict) and key in row.metadata_json and (value is None or row.metadata_json[key] == value)]

    async def list_inflight(self, *, before=None):
        """Return persisted active runs for startup recovery."""
        if before is None:
            before_dt = datetime.now(UTC)
        elif isinstance(before, datetime):
            before_dt = before
        else:
            before_dt = datetime.fromisoformat(before)
        stmt = (
            select(RunRow)
            .where(
                RunRow.status.in_(("pending", "running")),
                RunRow.created_at <= before_dt,
            )
            .order_by(RunRow.created_at.asc())
        )
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(r) for r in result.scalars()]

    async def _borrowed_inflight(self, session):
        """Private complete recovery snapshot under the caller's existing transaction."""
        if not session.in_transaction() or not session.is_active or session.bind is not self._sf.kw.get("bind"):
            raise ValueError("Run recovery requires the same active borrowed database transaction")
        statement = select(RunRow).where(RunRow.status.in_(("pending", "running"))).order_by(RunRow.run_id).limit(100001).execution_options(populate_existing=True)
        rows = (await session.scalars(statement)).all()
        if len(rows) > 100000:
            raise ValueError("Complete inflight recovery snapshot exceeds its limit")
        # A peer's future-dated creation time cannot hide its active lease.
        return [self._row_to_dict(row) for row in rows]

    async def last_model_label(self, row: str) -> str | None:
        item = RunModelAnswerRow
        async with self._sf() as session:
            # Use the prefix index, then compare the original name for ties.
            prefix = func.substr(item.row, text("1"), text("255"))
            return await session.scalar(select(item.display_name).where(prefix == row[:255], item.row == row).order_by(item.at.desc(), item.id.desc()).limit(1))

    async def answer_history(self, run_ids: list[str]) -> dict[str, list[dict]]:
        item = RunModelAnswerRow
        rows = {}
        async with self._sf() as session:
            query = select(item.run_id, item.message_id, item.row, item.model_provider, item.key_kind).where(item.run_id.in_(run_ids)).order_by(item.at, item.id)
            for row in (await session.execute(query)).mappings():
                answer = dict(row)
                rows.setdefault(answer.pop("run_id"), []).append(answer)
        return rows

    async def update_run_completion(
        self,
        run_id: str,
        *,
        status: str,
        require_terminal: bool = False,
        owner_worker_id: str | None = None,
        total_input_tokens: int = 0,
        total_output_tokens: int = 0,
        total_tokens: int = 0,
        llm_call_count: int = 0,
        lead_agent_tokens: int = 0,
        subagent_tokens: int = 0,
        middleware_tokens: int = 0,
        token_usage_by_model: dict[str, dict[str, int]] | None = None,
        model_record: dict | None = None,
        model_answers: list[dict] | None = None,
        message_count: int = 0,
        last_ai_message: str | None = None,
        first_human_message: str | None = None,
        error: str | None = None,
        expected_owner_worker_id: str | None = None,
        goal_verdict: dict[str, Any] | None = None,
    ) -> bool:
        """Update status + token usage + convenience fields on run completion.

        Returns ``False`` when the row is missing or already has a conflicting
        terminal outcome. ``expected_owner_worker_id`` is HartMesh's spelling of
        ``require_terminal=True, owner_worker_id=...``.
        """
        if expected_owner_worker_id is not None:
            require_terminal, owner_worker_id = True, expected_owner_worker_id
        values: dict[str, Any] = {
            "status": status,
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_tokens": total_tokens,
            "llm_call_count": llm_call_count,
            "lead_agent_tokens": lead_agent_tokens,
            "subagent_tokens": subagent_tokens,
            "middleware_tokens": middleware_tokens,
            "token_usage_by_model": self._safe_json(token_usage_by_model) or {},
            "message_count": message_count,
            "updated_at": datetime.now(UTC),
        }
        if last_ai_message is not None:
            values["last_ai_message"] = last_ai_message[:2000]
        if first_human_message is not None:
            values["first_human_message"] = first_human_message[:2000]
        if model_record is not None:
            values["model_record"] = self._safe_json(model_record)
        if not require_terminal and error is not None:
            values["error"] = error
        if not require_terminal and goal_verdict is not None:
            values["goal_verdict"] = self._safe_json(goal_verdict)
        allowed_sources = ["pending", "running"]
        if status not in allowed_sources:
            allowed_sources.append(status)
        if status == "error" and "interrupted" not in allowed_sources:
            allowed_sources.append("interrupted")
        if require_terminal and status in ("pending", "running"):
            return False
        async with self._sf() as session:
            values["change_seq"] = await self._next_change_seq(session)
            conditions = [RunRow.run_id == run_id]
            if require_terminal:
                # The worker already confirmed terminal persistence. Completion
                # is metadata-only and cannot recreate or re-terminalize a row.
                conditions.extend([RunRow.status == status, RunRow.owner_worker_id == owner_worker_id])
            else:
                # Legacy terminal writers cannot bypass the opted-in atomic pair.
                conditions.extend([RunRow.status.in_(tuple(allowed_sources)), _without_inventory_capture()])
            result = await session.execute(
                update(RunRow)
                .where(
                    *conditions,
                )
                .values(**values)
            )
            if result.rowcount and model_record is not None:
                # The guarded update holds the run lock through commit. Replaying
                # a completion after an ambiguous commit must not double-count it.
                await session.execute(delete(RunModelAnswerRow).where(RunModelAnswerRow.run_id == run_id))
                owner = await session.scalar(select(RunRow.user_id).where(RunRow.run_id == run_id))
                for answer in model_answers or ():
                    session.add(RunModelAnswerRow(run_id=run_id, user_id=owner, **answer))
            await session.commit()
            return result.rowcount != 0

    async def update_run_progress(
        self,
        run_id: str,
        *,
        total_input_tokens: int | None = None,
        total_output_tokens: int | None = None,
        total_tokens: int | None = None,
        llm_call_count: int | None = None,
        lead_agent_tokens: int | None = None,
        subagent_tokens: int | None = None,
        middleware_tokens: int | None = None,
        token_usage_by_model: dict[str, dict[str, int]] | None = None,
        message_count: int | None = None,
        last_ai_message: str | None = None,
        first_human_message: str | None = None,
    ) -> None:
        """Update token usage + convenience fields while a run is still active."""
        values: dict[str, Any] = {"updated_at": datetime.now(UTC)}
        optional_counters = {
            "total_input_tokens": total_input_tokens,
            "total_output_tokens": total_output_tokens,
            "total_tokens": total_tokens,
            "llm_call_count": llm_call_count,
            "lead_agent_tokens": lead_agent_tokens,
            "subagent_tokens": subagent_tokens,
            "middleware_tokens": middleware_tokens,
            "message_count": message_count,
        }
        for key, value in optional_counters.items():
            if value is not None:
                values[key] = value
        if token_usage_by_model is not None:
            values["token_usage_by_model"] = self._safe_json(token_usage_by_model) or {}
        if last_ai_message is not None:
            values["last_ai_message"] = last_ai_message[:2000]
        if first_human_message is not None:
            values["first_human_message"] = first_human_message[:2000]
        async with self._sf() as session:
            await session.execute(update(RunRow).where(RunRow.run_id == run_id, RunRow.status == "running").values(**values))
            await session.commit()

    async def aggregate_tokens_by_thread(
        self,
        thread_id: str,
        *,
        include_active: bool = False,
        user_id: str | None | _AutoSentinel = AUTO,
        by_row: bool = False,
    ) -> dict[str, Any]:
        """Aggregate token usage for a thread.

        ``by_model`` is reduced in Python from each row's ``token_usage_by_model``
        JSON column so subagent / middleware tokens land on the model that
        actually produced them (issue #3645). Rows written before that column
        existed fall back to ``RunRow.model_name`` + ``RunRow.total_tokens``,
        preserving the legacy lead-only behavior instead of dropping the data.

        Headline totals (``total_tokens``, ``total_input_tokens``,
        ``total_output_tokens``) and the ``by_caller`` bucket are summed from
        their own columns and are therefore unaffected by the JSON column being
        empty.
        """
        statuses = (*SETTLED_TOKEN_RUN_STATUSES, "running") if include_active else SETTLED_TOKEN_RUN_STATUSES
        _completed = RunRow.status.in_(statuses)
        _thread = RunRow.thread_id == thread_id
        _run_operation = RunRow.operation_kind == "run"
        resolved_user_id = resolve_user_id(user_id, method_name="RunRepository.aggregate_tokens_by_thread")

        stmt = select(
            RunRow.model_name,
            RunRow.total_tokens,
            RunRow.total_input_tokens,
            RunRow.total_output_tokens,
            RunRow.lead_agent_tokens,
            RunRow.subagent_tokens,
            RunRow.middleware_tokens,
            RunRow.model_record.label("usage") if by_row else RunRow.token_usage_by_model.label("usage"),
        ).where(_thread, _run_operation, _completed)
        if resolved_user_id is not None:
            stmt = stmt.where(conversations_access.requested_by(RunRow, resolved_user_id))

        async with self._sf() as session:
            rows = (await session.execute(stmt)).all()

        total_tokens = total_input = total_output = total_runs = 0
        lead_agent = subagent = middleware = 0
        by_model: dict[str, dict] = {}
        for r in rows:
            total_runs += 1
            total_tokens += r.total_tokens
            total_input += r.total_input_tokens
            total_output += r.total_output_tokens
            lead_agent += r.lead_agent_tokens
            subagent += r.subagent_tokens
            middleware += r.middleware_tokens

            # Legacy runs lack attribution. Their tokens remain in the totals.
            usage_by_model = (r.usage or {}).get("rows") if by_row else r.usage
            if usage_by_model:
                for model, usage in usage_by_model.items():
                    entry = by_model.setdefault(model, {"tokens": 0, "runs": 0})
                    entry["tokens"] += usage.get("total_tokens", 0)
                    entry["runs"] += 1
            elif not by_row:
                model = r.model_name or "unknown"
                entry = by_model.setdefault(model, {"tokens": 0, "runs": 0})
                entry["tokens"] += r.total_tokens
                entry["runs"] += 1

        return {
            "total_tokens": total_tokens,
            "total_input_tokens": total_input,
            "total_output_tokens": total_output,
            "total_runs": total_runs,
            "by_model": by_model,
            "by_caller": {
                "lead_agent": lead_agent,
                "subagent": subagent,
                "middleware": middleware,
            },
        }

    # ------------------------------------------------------------------
    # Multi-worker run ownership methods
    # ------------------------------------------------------------------

    async def update_lease(
        self,
        run_id: str,
        *,
        owner_worker_id: str,
        lease_expires_at: str,
        allow_interrupted: bool = False,
    ) -> bool:
        lease_dt = datetime.fromisoformat(lease_expires_at)
        values: dict[str, Any] = {
            "owner_worker_id": owner_worker_id,
            "lease_expires_at": lease_dt,
            "updated_at": datetime.now(UTC),
        }
        async with self._sf() as session:
            await self._lock_owned_row(session, run_id)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.owner_worker_id == owner_worker_id,
                    RunRow.status.in_(("pending", "running", "interrupted") if allow_interrupted else ("pending", "running")),
                    self._live_lease_predicate(session),
                    self._live_lease_predicate(session, literal(lease_dt)),
                )
                .values(**values)
            )
            await session.commit()
            return result.rowcount != 0

    async def renew_lease(
        self,
        run_id: str,
        *,
        owner_worker_id: str,
        lease_expires_at: str,
        allow_interrupted: bool = False,
    ) -> LeaseRenewal:
        """Renew the owner lease and read cancellation intent atomically."""
        lease_dt = datetime.fromisoformat(lease_expires_at)
        async with self._sf() as session:
            await self._lock_owned_row(session, run_id)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.owner_worker_id == owner_worker_id,
                    RunRow.status.in_(("pending", "running", "interrupted") if allow_interrupted else ("pending", "running")),
                    self._live_lease_predicate(session),
                    self._live_lease_predicate(session, literal(lease_dt)),
                )
                .values(
                    lease_expires_at=lease_dt,
                    updated_at=datetime.now(UTC),
                )
                .returning(RunRow.run_id, RunRow.cancel_action, RunRow.cancel_actor_kind)
            )
            row = result.first()
            await session.commit()
        if row is None:
            return LeaseRenewal(renewed=False)
        return LeaseRenewal(renewed=True, cancel_action=row.cancel_action, cancel_actor_kind=row.cancel_actor_kind)

    @staticmethod
    def _cancel_scope(target: CancelTarget | None):
        if target is None:
            return ()
        return (
            RunRow.operation_kind == "run",
            RunRow.thread_id == target.thread_id,
            conversations_access.requested_by(RunRow, target.user_id),
            RunRow.run_incarnation == target.run_incarnation,
            RunRow.owner_worker_id == target.owner_worker_id,
        )

    async def interrupt_held_synth_runs(self, instance_id, worker_id, run_ids):
        async with self._sf() as session, session.begin():
            return await self.interrupt_synth_runs(session, instance_id, held=(worker_id, run_ids))

    @classmethod
    def _live_synth_runs(cls, session, instance_id: str):
        from deerflow.persistence.agent_instances.model import AgentConversationRow

        # Older run metadata may contain a caller's choice of synth. Require
        # the durable conversation binding even for worker-held targets.
        return (
            select(RunRow.run_id, RunRow.cancel_action)
            .join(AgentConversationRow, AgentConversationRow.thread_id == RunRow.thread_id)
            .where(
                AgentConversationRow.instance_id == instance_id,
                RunRow.operation_kind == "run",
                RunRow.metadata_json["agent_instance_id"].as_string() == instance_id,
                RunRow.status.in_(("pending", "running")),
                RunRow.lease_expires_at.is_(None) | cls._live_lease_predicate(session),
            )
            .order_by(RunRow.run_id)
        )

    @classmethod
    async def live_synth_run_ids(cls, session, instance_id: str) -> list[str]:
        return list(await session.scalars(cls._live_synth_runs(session, instance_id)))

    @classmethod
    async def interrupt_synth_runs(cls, session, instance_id: str, *, held=None) -> list[str]:
        """Order an interrupt while the caller holds the synth's home.

        Take the clock before the run locks, as in request_cancel. A worker
        that committed its result first is no longer a target. Preserve any
        prior cancellation, including a rollback still being settled.
        """
        sequence = await cls._next_change_seq(session)
        query = cls._live_synth_runs(session, instance_id).with_for_update()
        if held is not None:
            worker, ids = held
            query = query.where(RunRow.owner_worker_id == worker, RunRow.run_id.in_(ids))
        rows = (await session.execute(query)).all()
        now = datetime.now(UTC)
        for identifier, action in rows:
            if action is None:
                await session.execute(update(RunRow).where(RunRow.run_id == identifier).values(cancel_action="interrupt", cancel_actor_kind="operator", cancel_requested_at=now, change_seq=sequence, updated_at=now))
                sequence = await cls._next_change_seq(session)
        return [identifier for identifier, _ in rows]

    async def request_cancel(
        self, run_id: str, *, action: str, execution_fence=None, user_id=None, requested_by: str | None = None, return_details: bool = False, require_live_lease: bool = False, target: CancelTarget | None = None, batch_shutdown: bool = False
    ) -> str | CancelRequest | None:
        """Atomically persist the first cancellation action on an active run."""
        if action not in ("interrupt", "rollback"):
            raise ValueError(f"Unsupported cancellation action: {action}")
        if batch_shutdown and (action != "interrupt" or requested_by is not None or not require_live_lease or target is None):
            raise ValueError("Batch shutdown requires an owner-fenced interrupt")
        now = datetime.now(UTC)
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            if execution_fence is not None:
                from deerflow.persistence.extension_leases.fence import lock_execution_fence

                await lock_execution_fence(session, execution_fence, user_id)
            conditions = [RunRow.run_id == run_id, RunRow.status.in_(("pending", "running")), *self._cancel_scope(target)]
            if execution_fence is not None:
                conditions.append(conversations_access.requested_by(RunRow, user_id))
            if require_live_lease:
                await self._lock_owned_row(session, run_id)
                conditions.extend((RunRow.owner_worker_id.is_not(None), self._live_lease_predicate(session)))
            attribution = {}
            if batch_shutdown or requested_by is not None:
                actor = "gateway" if batch_shutdown else case((conversations_access.requested_by(RunRow, requested_by), "requester"), else_="manager")
                attribution["cancel_actor_kind"] = case(
                    (RunRow.cancel_requested_at.is_(None), actor),
                    else_=RunRow.cancel_actor_kind,
                )
            # A duplicate must not advance the version under a worker's
            # terminal CAS. Return the original action and actor unchanged.
            fields = (RunRow.cancel_action, RunRow.cancel_actor_kind)
            result = await session.execute(
                update(RunRow)
                .where(*conditions, RunRow.cancel_action.is_(None))
                .values(cancel_action=action, cancel_requested_at=func.coalesce(RunRow.cancel_requested_at, now), updated_at=now, change_seq=change_seq, **attribution)
                .returning(*fields)
            )
            row = result.first()
            if row is None:
                row = (await session.execute(select(*fields).where(*conditions))).first()
            await session.commit()
        if row is None or row.cancel_action is None:
            return None
        return CancelRequest(row.cancel_action, row.cancel_actor_kind) if return_details else row.cancel_action

    async def finalize_if_not_cancelled(
        self,
        run_id: str,
        *,
        status: str,
        error: str | None = None,
        stop_reason: str | None = None,
        goal_verdict: dict[str, Any] | None = None,
        owner_worker_id: str | None = None,
    ) -> StatusFinalization:
        """Atomically let completion win only before cancellation."""
        values: dict[str, Any] = {
            "status": status,
            "updated_at": datetime.now(UTC),
        }
        if error is not None:
            values["error"] = error
        if stop_reason is not None:
            values["stop_reason"] = stop_reason
        if goal_verdict is not None:
            values["goal_verdict"] = self._safe_json(goal_verdict)

        async with self._sf() as session:
            values["change_seq"] = await self._next_change_seq(session)
            conditions = [RunRow.run_id == run_id, RunRow.status.in_(("pending", "running")), RunRow.cancel_action.is_(None)]
            if owner_worker_id is not None:
                await self._lock_owned_row(session, run_id)
                conditions.extend([RunRow.owner_worker_id == owner_worker_id, self._live_lease_predicate(session)])
            result = await session.execute(
                update(RunRow)
                .where(
                    *conditions,
                    _without_inventory_capture(),
                )
                .values(**values)
                .returning(RunRow.run_id)
            )
            if result.first() is not None:
                await session.commit()
                return StatusFinalization(finalized=True)

            cancellation_conditions = [RunRow.run_id == run_id]
            if owner_worker_id is not None:
                cancellation_conditions.extend([RunRow.owner_worker_id == owner_worker_id, RunRow.status.in_(("pending", "running")), self._live_lease_predicate(session)])
            current = await session.execute(select(RunRow.cancel_action, RunRow.cancel_actor_kind).where(*cancellation_conditions))
            cancellation = current.first()
            await session.commit()
            return StatusFinalization(
                finalized=False,
                cancel_action=cancellation.cancel_action if cancellation else None,
                cancel_actor_kind=cancellation.cancel_actor_kind if cancellation else None,
            )

    async def merge_owned_metadata(self, run_id: str, metadata: dict[str, Any], *, owner_worker_id: str) -> bool:
        """Merge metadata keys only while this owner holds a live lease on an active row."""
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            await self._lock_owned_row(session, run_id)
            current = await session.scalar(select(RunRow.metadata_json).where(RunRow.run_id == run_id))
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.owner_worker_id == owner_worker_id,
                    RunRow.status.in_(("pending", "running")),
                    self._live_lease_predicate(session),
                )
                .values(
                    metadata_json={**(current or {}), **(self._safe_json(metadata) or {})},
                    updated_at=datetime.now(UTC),
                    change_seq=change_seq,
                )
            )
            await session.commit()
            return result.rowcount != 0

    async def claim_for_takeover(
        self,
        run_id: str,
        *,
        grace_seconds: int,
        error: str,
        stop_reason: str | None = None,
        target: CancelTarget | None = None,
        status: str = "error",
    ) -> bool:
        # Scope includes the actual SQL operation, commit response and session
        # exit. Cancellation cannot detach a cursor/commit from its owner.
        return await await_drained(self._claim_for_takeover_owned(run_id, grace_seconds=grace_seconds, error=error, stop_reason=stop_reason, target=target, status=status))

    @staticmethod
    def _failed_capture_kwargs(row: RunRow, *, inventory_reason: str) -> dict[str, Any] | None:
        """Build a lost-owner seal from the locked original row, without I/O."""
        from deerflow.runtime.runs.output import OUTPUT_CAPTURE_KEY, OUTPUT_EVIDENCE_KEY, OutputEvidenceError, UnavailableOutputReceipt, capture_from_kwargs, receipt_from_kwargs

        values = row.kwargs_json
        if not isinstance(values, dict):
            raise OutputEvidenceError()
        if OUTPUT_CAPTURE_KEY not in values:
            return None
        try:
            intent = capture_from_kwargs(values)
            if row.operation_kind != "run" or row.status not in {"pending", "running"} or receipt_from_kwargs(values) is not None:
                raise OutputEvidenceError()
            # A cancel_action is only a request. Expiry cannot attest that the
            # old execution performed cancellation, rollback or tool cleanup.
            receipt = UnavailableOutputReceipt(version=1, kind="unavailable", owner_user_id=row.user_id, thread_id=row.thread_id, run_id=row.run_id, input_message_id=None, reason="failed")
            result = {**deepcopy(values), OUTPUT_EVIDENCE_KEY: receipt.model_dump(mode="json")}
            if intent.version == 2:
                from deerflow.runtime.runs.output_inventory import INVENTORY_EVIDENCE_KEY, build_unavailable_inventory_evidence, inventory_evidence_from_kwargs, inventory_evidence_to_dict

                if inventory_evidence_from_kwargs(values) is not None:
                    raise OutputEvidenceError()
                result[INVENTORY_EVIDENCE_KEY] = inventory_evidence_to_dict(build_unavailable_inventory_evidence(receipt, status="error", reason=inventory_reason))
            return result
        except Exception:
            raise OutputEvidenceError() from None

    async def _claim_for_takeover_owned(self, run_id, *, grace_seconds, error, stop_reason, target, status):
        values: dict[str, Any] = {
            "status": status,
            "producer_state": "revoked",
            "producer_epoch": uuid4().hex,
            "error": error,
            "evidence_seal_state": "partial",
            "evidence_seal_error": "Worker lease expired without a completed journal seal.",
            "updated_at": datetime.now(UTC),
        }
        if stop_reason is not None:
            values["stop_reason"] = stop_reason
        async with self._terminal_session() as session:
            values["change_seq"] = await self._next_change_seq(session)
            row = await session.scalar(select(RunRow).where(RunRow.run_id == run_id, *self._cancel_scope(target)).with_for_update())
            if row is None or row.status not in {"pending", "running"}:
                return False
            failed_kwargs = self._failed_capture_kwargs(row, inventory_reason="lease_takeover_not_enumerated")
            if failed_kwargs is not None:
                values["kwargs_json"] = failed_kwargs
            cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)
            result = await session.execute(
                update(RunRow)
                .where(
                    RunRow.run_id == run_id,
                    RunRow.status.in_(("pending", "running")),
                    _lease_expired_or_null(RunRow.lease_expires_at, cutoff),
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
            return result.rowcount != 0

    async def recover_unsealed_evidence(
        self,
        *,
        before: str | None = None,
        grace_seconds: int = 10,
        exclude_run_ids: tuple[str, ...] = (),
    ) -> int:
        """Publish crash-interrupted terminal seals without changing business status.

        Clock-first locking matches other run mutations. The bounded scan and
        conditional update run in one transaction, so a renewed lease wins.
        """
        before_dt = datetime.fromisoformat(before) if isinstance(before, str) else before or datetime.now(UTC)
        cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)
        predicates = (
            RunRow.operation_kind == "run",
            RunRow.status.in_(("success", "error", "timeout", "interrupted")),
            RunRow.evidence_seal_state == "pending",
            RunRow.created_at <= before_dt,
            _lease_expired_or_null(RunRow.lease_expires_at, cutoff),
            RunRow.run_id.not_in(exclude_run_ids),
        )
        async with self._sf() as session:
            change_seq = await self._next_change_seq(session)
            candidates = tuple((await session.scalars(select(RunRow.run_id).where(*predicates).order_by(RunRow.created_at, RunRow.run_id).limit(200))).all())
            if not candidates:
                await session.rollback()
                return 0
            result = await session.execute(
                update(RunRow)
                .where(RunRow.run_id.in_(candidates), *predicates)
                .values(
                    evidence_seal_state="partial",
                    evidence_seal_error="Worker lease expired without a completed journal seal.",
                    evidence_revision=uuid4().hex,
                    change_seq=change_seq,
                )
            )
            await session.commit()
            return result.rowcount

    async def list_inflight_with_expired_lease(
        self,
        *,
        before: str | None = None,
        grace_seconds: int = 10,
    ) -> list[dict[str, Any]]:
        if before is None:
            before_dt = datetime.now(UTC)
        elif isinstance(before, datetime):
            before_dt = before
        else:
            before_dt = datetime.fromisoformat(before)
        cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)
        stmt = (
            select(RunRow)
            .where(
                RunRow.status.in_(("pending", "running")),
                RunRow.created_at <= before_dt,
                _lease_expired_or_null(RunRow.lease_expires_at, cutoff),
            )
            .order_by(RunRow.created_at.asc())
        )
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(r) for r in result.scalars()]

    async def create_thread_operation_atomic(
        self,
        run_id: str,
        *,
        thread_id: str,
        owner_worker_id: str,
        lease_expires_at: str | None,
        operation_kind: str = "run",
        multitask_strategy: str = "reject",
        assistant_id: str | None = None,
        user_id: str | None | _AutoSentinel = AUTO,
        model_name: str | None = None,
        metadata: dict[str, Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        created_at: str | None = None,
        grace_seconds: int = 10,
        idempotency_key: str | None = None,
        evidence_origin: str = "unknown",
        evidence_agent_id: str | None = None,
        idempotency_request: dict[str, Any] | None = None,
        execution_fence=None,
        scheduled_launch_claim: ScheduledLaunchClaim | None = None,
        service_question_claim=None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Atomically admit a thread operation and settle eligible predecessors.

        A run fails closed on ownership: an omitted or ``None`` owner is the
        request user, and without one the admission raises rather than storing
        a run nobody owns. A non-run reservation (a checkpoint write or a
        history seed) keeps upstream's reading (#7619): an explicit ``None`` is
        an ownerless row, which a legacy ownerless thread's seeding needs and
        which executes nothing.
        """
        fail_closed = user_id is None and operation_kind == "run"
        resolved_user_id = resolve_user_id(AUTO if fail_closed else user_id, method_name="RunRepository.create_thread_operation_atomic")
        return await await_drained(
            self._create_thread_operation_atomic_owned(
                run_id,
                thread_id=thread_id,
                owner_worker_id=owner_worker_id,
                lease_expires_at=lease_expires_at,
                operation_kind=operation_kind,
                multitask_strategy=multitask_strategy,
                assistant_id=assistant_id,
                user_id=resolved_user_id,
                model_name=model_name,
                metadata=metadata,
                kwargs=kwargs,
                created_at=created_at,
                grace_seconds=grace_seconds,
                idempotency_key=idempotency_key,
                evidence_origin=evidence_origin,
                evidence_agent_id=evidence_agent_id,
                idempotency_request=idempotency_request,
                execution_fence=execution_fence,
                scheduled_launch_claim=scheduled_launch_claim,
                service_question_claim=service_question_claim,
            )
        )

    async def _create_thread_operation_atomic_owned(
        self,
        run_id,
        *,
        thread_id,
        owner_worker_id,
        lease_expires_at,
        operation_kind,
        multitask_strategy,
        assistant_id,
        user_id,
        model_name,
        metadata,
        kwargs,
        created_at,
        grace_seconds,
        idempotency_key,
        evidence_origin="unknown",
        evidence_agent_id=None,
        idempotency_request=None,
        execution_fence=None,
        scheduled_launch_claim=None,
        service_question_claim=None,
    ):
        """Atomically create a run with cross-process thread-uniqueness.

        - For ``reject``: INSERT, let the partial unique index enforce
          single-active-run. Returns ``(row_dict, [])`` on success, raises
          ``IntegrityError`` on conflict.
        - For ``interrupt`` / ``rollback``: SELECT FOR UPDATE inflight
          rows for the thread, cancel them (unless their lease is still valid),
          then INSERT the new row — all in one transaction. Returns
          ``(row_dict, claimed_row_dicts)``.

        Returns:
            Tuple of ``(new_run_dict, claimed_run_dicts)``.
        """
        from deerflow.persistence.subagent_batches.bound import BoundBatchExecutionFence, bind_run_admission
        from deerflow.runtime.runs.manager import ConflictError

        now = datetime.now(UTC)
        created = datetime.fromisoformat(created_at) if created_at else now
        lease_dt = datetime.fromisoformat(lease_expires_at) if lease_expires_at else None
        cutoff = now - timedelta(seconds=grace_seconds)

        values = {
            "thread_id": thread_id,
            "run_incarnation": uuid4().hex,
            "producer_epoch": uuid4().hex,
            "producer_state": "open",
            "evidence_origin": evidence_origin,
            "evidence_agent_id": evidence_agent_id,
            "evidence_seal_state": "pending",
            "assistant_id": assistant_id,
            "user_id": user_id,
            "model_name": self._normalize_model_name(model_name),
            "status": "pending",
            "operation_kind": operation_kind,
            "multitask_strategy": multitask_strategy,
            "metadata_json": self._safe_json(metadata) or {},
            "kwargs_json": self._safe_json(kwargs) or {},
            "owner_worker_id": owner_worker_id,
            "lease_expires_at": lease_dt,
            "idempotency_key": idempotency_key,
            "idempotency_request_json": self._safe_json(idempotency_request),
            "origin_kind": _origin_kind(operation_kind, metadata),
            "created_at": created,
            "updated_at": now,
        }

        async with self._terminal_session() as session:
            if isinstance(execution_fence, BoundBatchExecutionFence) and session.get_bind().dialect.name == "postgresql":
                # A conversation comes before the account, and this run asks for it below.
                await session.execute(select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id == thread_id).with_for_update())
            # Anything else that reserves the conversation executes nothing, and a deletion needs it.
            on = operation_kind != "run" or await hold_account(session, user_id)
            if scheduled_launch_claim is not None:
                from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow

                # Recovery locks the occurrence before inspecting its durable run.
                # Serialize with that decision through the run INSERT and commit.
                if session.get_bind().dialect.name == "postgresql":
                    await session.execute(select(ScheduledTaskRunRow.id).where(ScheduledTaskRunRow.id == scheduled_launch_claim.occurrence_id).with_for_update())
            # Keep the global clock -> run-row lock order used by every other
            # mutator. One position covers this atomic set of changes; run_id
            # provides deterministic ordering within the position.
            change_seq = await self._next_change_seq(session)
            if execution_fence is not None:
                from deerflow.persistence.extension_leases.fence import lock_execution_fence

                if isinstance(execution_fence, BoundBatchExecutionFence) and self._on_thread_admission is None:
                    raise ConflictError("This run store cannot admit conversation jobs")
                if self._on_thread_admission is not None:
                    await bind_run_admission(session, execution_fence, run_id=run_id, thread_id=thread_id, user_id=user_id, key=idempotency_key, origin=values["origin_kind"], metadata=metadata)
                # ``user_id`` arrives already resolved by the public wrapper.
                await lock_execution_fence(session, execution_fence, user_id)
            claimed: list[dict[str, Any]] = []

            # Resolve a committed admission before considering a new interrupt.
            # In particular, a peer retry must not lose to its own live capture.
            if idempotency_key is not None:
                existing = (await session.execute(select(RunRow).where(RunRow.idempotency_key == idempotency_key).with_for_update())).scalar_one_or_none()
                if existing is not None:
                    raise RunIdempotencyConflict(self._row_to_dict(existing))

            if scheduled_launch_claim is not None:
                # The clock write above also reserves the SQLite writer. Check the
                # lease against database time after waiting for either lock.
                current = await session.scalar(
                    select(ScheduledTaskRunRow.id).where(
                        ScheduledTaskRunRow.id == scheduled_launch_claim.occurrence_id,
                        ScheduledTaskRunRow.thread_id == thread_id,
                        ScheduledTaskRunRow.status == "launching",
                        ScheduledTaskRunRow.lease_owner == scheduled_launch_claim.lease_owner,
                        ScheduledTaskRunRow.attempt_count == scheduled_launch_claim.attempt_count,
                        self._live_lease_predicate(session, ScheduledTaskRunRow.lease_expires_at),
                    )
                )
                if current is None:
                    raise ConflictError("Scheduled launch claim is no longer current")
            if service_question_claim is not None:
                from deerflow.persistence.service_questions.sql import claim_in_admission

                # Committed with the run, or not at all: the row alone sends an answer once.
                await claim_in_admission(session, service_question_claim, run_id)

            if self._on_thread_admission is not None:
                await self._on_thread_admission(session, thread_id=thread_id, admitted_batch=execution_fence.resource_id if isinstance(execution_fence, BoundBatchExecutionFence) else None)
            if multitask_strategy in ("interrupt", "rollback"):
                stmt = (
                    select(RunRow)
                    .where(
                        RunRow.thread_id == thread_id,
                        RunRow.status.in_(("pending", "running")),
                    )
                    .with_for_update()
                )
                result = await session.execute(stmt)
                for row in result.scalars():
                    failed_kwargs = self._failed_capture_kwargs(row, inventory_reason="replacement_not_enumerated")
                    lease_expired = False
                    if row.lease_expires_at is not None:
                        # SQLite drops tzinfo on read despite
                        # ``DateTime(timezone=True)`` (see ``_row_to_dict``).
                        # Treat naive values as UTC — same convention as
                        # ``coerce_iso`` — so the Python-side comparison
                        # against the aware ``cutoff`` does not raise
                        # ``TypeError: can't compare offset-naive and
                        # offset-aware datetimes`` when heartbeat is enabled
                        # on SQLite.
                        row_lease = row.lease_expires_at
                        if row_lease.tzinfo is None:
                            row_lease = row_lease.replace(tzinfo=UTC)
                        lease_expired = row_lease < cutoff
                        if failed_kwargs is not None and not lease_expired:
                            raise ConflictError(f"Thread {thread_id} has a live captured run")
                        if row_lease >= cutoff and row.owner_worker_id != owner_worker_id:
                            # Live run owned by another worker — we cannot
                            # interrupt it and the partial unique index would
                            # reject our INSERT anyway. Surface as
                            # ConflictError so the caller gets a clean signal
                            # instead of a retry loop on IntegrityError.
                            raise ConflictError(f"Thread {thread_id} already has an active run owned by another worker")
                    if row.operation_kind != "run" and not lease_expired:
                        raise ConflictError(f"Thread {thread_id} has an active checkpoint write")
                    if row.owner_worker_id != owner_worker_id:
                        # The replaced producer loses its event authority
                        # whichever way its row settles.
                        row.producer_state = "revoked"
                        row.producer_epoch = uuid4().hex
                    if failed_kwargs is not None:
                        row.status = "error"
                        row.error = "Run reclaimed before replacement because its execution ownership is no longer current."
                        row.kwargs_json = failed_kwargs
                    else:
                        row.status = "interrupted"
                        row.error = "Cancelled by newer run"
                        if multitask_strategy == "rollback" and row.owner_worker_id == owner_worker_id and not conversations_access.requested_by(row, user_id):
                            raise ConflictError("Only the sender can roll back this run")
                        if row.cancel_action is None:
                            # A foreign, expired executor cannot restore its checkpoint.
                            row.cancel_action = multitask_strategy if row.owner_worker_id == owner_worker_id else "interrupt"
                            row.cancel_requested_at = row.cancel_requested_at or now
                        row.owner_worker_id = owner_worker_id
                    row.updated_at = now
                    row.change_seq = change_seq
                    claimed.append(self._row_to_dict(row))

            values["change_seq"] = change_seq
            new_row = RunRow(run_id=run_id, model_record=None, **values)
            session.add(new_row)
            try:
                await session.flush()
                if not on:
                    raise AccountIsOff("This account is off")
                if self._on_run_admitted is not None and operation_kind == "run":
                    await self._on_run_admitted(session, thread_id=thread_id, user_id=user_id)
                admitted = self._row_to_dict(new_row)
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                if idempotency_key is not None:
                    existing = (await session.execute(select(RunRow).where(RunRow.idempotency_key == idempotency_key))).scalar_one_or_none()
                    if existing is not None:
                        raise RunIdempotencyConflict(self._row_to_dict(existing)) from exc
                raise

            return admitted, claimed
