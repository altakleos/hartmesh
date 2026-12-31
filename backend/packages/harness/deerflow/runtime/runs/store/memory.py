"""In-memory RunStore. Used when database.backend=memory (default) and in tests.

Equivalent to the original RunManager._runs dict behavior.
"""

from __future__ import annotations

import copy
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import islice
from typing import Any

from deerflow.access import conversations as conversations_access
from deerflow.runtime.runs.store.base import (
    SETTLED_TOKEN_RUN_STATUSES,
    CancelRequest,
    CancelTarget,
    LeaseRenewal,
    RunIdempotencyConflict,
    RunStore,
    StatusFinalization,
    canonical_run_created_at,
    run_is_before_cursor,
    run_sort_key,
)


class MemoryRunStore(RunStore):
    supports_cancel_details = True
    supports_cancel_attribution = True
    supports_run_inputs = True
    supports_queued_files = True

    async def mutate_run_inputs(self, run_id, change, *, user_id=None, owner_worker_id=None, delivery=None):
        from deerflow.runtime.runs.inputs import InputConflict, empty_input_state

        row = self._runs.get(run_id)
        if row is None or (user_id is not None and not conversations_access.record_of(row, user_id)):
            raise InputConflict("Run not found")
        if owner_worker_id is not None:
            lease = row.get("lease_expires_at")
            if row.get("owner_worker_id") != owner_worker_id or (lease and datetime.fromisoformat(lease).replace(tzinfo=UTC) <= datetime.now(UTC)):
                raise InputConflict("Run ownership changed")
        state = copy.deepcopy(row.get("run_inputs") or empty_input_state())
        change(state, row)
        if delivery is not None:
            child = self._runs.get(delivery.run_id)
            if (
                child is None
                or not conversations_access.record_of(child, user_id)
                or child["thread_id"] != row["thread_id"]
                or child["status"] != "running"
                or child.get("cancel_action")
                or child.get("owner_worker_id") != delivery.worker_id
            ):
                raise InputConflict("Attachment run is no longer active")
            if child.get("lease_expires_at") and not self._live_owner(child, delivery.worker_id):
                raise InputConflict("Attachment run ownership changed")
            child["kwargs"] = {**child.get("kwargs", {}), "input": copy.deepcopy(delivery.message_input)}
        row["run_inputs"] = state
        return copy.deepcopy(state)

    async def list_input_runs(self, thread_id, *, user_id=None, limit=10):
        from deerflow.runtime.runs.inputs import MAX_VISIBLE_INPUTS, unresolved_file_receipts

        rows = [x for x in await self.list_by_thread(thread_id, user_id=user_id, limit=len(self._runs_by_thread.get(thread_id, {}))) if (x.get("run_inputs") or {}).get("items")]
        recent = rows[:limit]
        if not recent or limit is None:
            return copy.deepcopy(recent)
        older = (unresolved_file_receipts(row) for row in rows[limit:])
        return copy.deepcopy(recent + list(islice((row for row in older if row["run_inputs"]["items"]), MAX_VISIBLE_INPUTS)))

    async def active_input_run(self, thread_id, *, user_id=None):
        for run_id in reversed(self._runs_by_thread.get(thread_id, {})):
            row = self._runs[run_id]
            if (user_id is None or conversations_access.record_of(row, user_id)) and row.get("status") in ("pending", "running") and row.get("run_inputs") is not None and not row["run_inputs"]["closed"] and not row.get("cancel_action"):
                return run_id
        return None

    def __init__(self) -> None:
        self._runs: dict[str, dict[str, Any]] = {}
        self._answer_details: dict[str, list[dict]] = {}
        self._change_seq = 0
        # Secondary index: thread_id -> insertion-ordered run_id set (a dict is
        # used as an ordered set), maintained in lockstep with ``_runs`` so
        # per-thread queries avoid O(total in-memory runs) full scans. Mirrors
        # the index ``RunManager`` keeps over its own in-memory records.
        self._runs_by_thread: dict[str, dict[str, None]] = {}
        # Secondary index: idempotency_key -> insertion-ordered run_id set,
        # maintained in lockstep with ``_runs`` so duplicate-key checks in
        # ``create_thread_operation_atomic`` avoid O(total in-memory runs) full scans.
        self._runs_by_idempotency_key: dict[str, dict[str, None]] = {}

    def _index_run(self, run_id: str, thread_id: str, *, idempotency_key: str | None = None) -> None:
        """Register *run_id* under *thread_id* (and *idempotency_key* if set) in the secondary indexes."""
        self._runs_by_thread.setdefault(thread_id, {})[run_id] = None
        if idempotency_key is not None:
            self._runs_by_idempotency_key.setdefault(idempotency_key, {})[run_id] = None

    def _unindex_idempotency_key(self, run_id: str, idempotency_key: str | None) -> None:
        """Drop *run_id* from the *idempotency_key* bucket, removing the bucket when empty."""
        if idempotency_key is None:
            return
        key_bucket = self._runs_by_idempotency_key.get(idempotency_key)
        if key_bucket is not None:
            key_bucket.pop(run_id, None)
            if not key_bucket:
                self._runs_by_idempotency_key.pop(idempotency_key, None)

    def _unindex_run(self, run_id: str, thread_id: str, *, idempotency_key: str | None = None) -> None:
        """Drop *run_id* from secondary index buckets, removing empty buckets."""
        self._answer_details.pop(run_id, None)
        bucket = self._runs_by_thread.get(thread_id)
        if bucket is not None:
            bucket.pop(run_id, None)
            if not bucket:
                self._runs_by_thread.pop(thread_id, None)
        self._unindex_idempotency_key(run_id, idempotency_key)

    def _next_change_seq(self) -> int:
        self._change_seq += 1
        return self._change_seq

    def _mark_changed(self, run: dict[str, Any]) -> None:
        run["change_seq"] = self._next_change_seq()

    async def put(
        self,
        run_id,
        *,
        thread_id,
        assistant_id=None,
        user_id=None,
        model_name=None,
        status="pending",
        operation_kind="run",
        multitask_strategy="reject",
        metadata=None,
        kwargs=None,
        error=None,
        stop_reason=None,
        goal_verdict=None,
        created_at=None,
        owner_worker_id=None,
        lease_expires_at=None,
        idempotency_key=None,
        evidence_origin="unknown",
        evidence_agent_id=None,
        idempotency_request=None,
    ):
        now = datetime.now(UTC).isoformat()
        existing = self._runs.get(run_id)
        self._runs[run_id] = {
            "run_id": run_id,
            "thread_id": thread_id,
            "assistant_id": assistant_id,
            "evidence_origin": evidence_origin,
            "evidence_agent_id": evidence_agent_id,
            "user_id": user_id,
            "model_name": model_name,
            "status": status,
            "operation_kind": operation_kind,
            "multitask_strategy": multitask_strategy,
            "metadata": metadata or {},
            "kwargs": kwargs or {},
            "error": error,
            "stop_reason": stop_reason,
            "goal_verdict": copy.deepcopy(goal_verdict),
            "created_at": created_at or now,
            "updated_at": now,
            "owner_worker_id": owner_worker_id,
            "lease_expires_at": lease_expires_at,
            "idempotency_key": idempotency_key,
            "idempotency_request": copy.deepcopy(idempotency_request),
            # ``put`` is an idempotent snapshot write. Preserve a cancellation
            # request that may have raced a retry of an earlier snapshot.
            "cancel_actor_kind": existing.get("cancel_actor_kind") if existing else None,
            "cancel_action": existing.get("cancel_action") if existing else None,
            "cancel_requested_at": existing.get("cancel_requested_at") if existing else None,
            "run_inputs": copy.deepcopy(existing.get("run_inputs")) if existing else None,
            **({"model_record": existing["model_record"]} if existing and "model_record" in existing and existing["thread_id"] == thread_id else {}),
        }
        # Move membership only after the replacement snapshot was built; a
        # failed copy must leave the prior row and its indexes intact.
        if existing is not None:
            if existing["thread_id"] != thread_id:
                self._unindex_run(run_id, existing["thread_id"])
            old_idem_key = existing.get("idempotency_key")
            if old_idem_key is not None and old_idem_key != idempotency_key:
                self._unindex_idempotency_key(run_id, old_idem_key)
        self._mark_changed(self._runs[run_id])
        self._index_run(run_id, thread_id, idempotency_key=idempotency_key)

    async def get(self, run_id, *, user_id=None):
        run = self._runs.get(run_id)
        if run is None:
            return None
        if user_id is not None and not conversations_access.record_of(run, user_id):
            return None
        return run

    async def get_by_idempotency_key(self, key):
        return next((run for run in self._runs.values() if run.get("idempotency_key") == key), None)

    async def list_changed(
        self,
        *,
        after_change_seq: int,
        after_run_id: str,
        user_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        cursor = (after_change_seq, after_run_id)
        results = [run for run in self._runs.values() if run.get("operation_kind", "run") == "run" and (user_id is None or conversations_access.record_of(run, user_id)) and (int(run.get("change_seq") or 0), run["run_id"]) > cursor]
        results.sort(key=lambda run: (int(run.get("change_seq") or 0), run["run_id"]))
        return results[:limit]

    async def list_by_thread(
        self,
        thread_id,
        *,
        user_id=None,
        limit=100,
        before_created_at=None,
        before_run_id=None,
    ):
        # Use the thread index for an O(runs-in-thread) lookup instead of
        # scanning every run. ``self._runs.get`` is defense-in-depth: it drops a
        # stale id still in the index but already gone from ``_runs``.
        run_ids = self._runs_by_thread.get(thread_id)
        if not run_ids:
            return []
        results = [
            run
            for run_id in run_ids
            if (run := self._runs.get(run_id)) is not None
            and run.get("operation_kind", "run") == "run"
            and (user_id is None or conversations_access.record_of(run, user_id))
            and run_is_before_cursor(
                run.get("created_at"),
                run["run_id"],
                before_created_at=before_created_at,
                before_run_id=before_run_id,
            )
        ]
        results.sort(key=lambda r: run_sort_key(r.get("created_at"), r["run_id"]), reverse=True)
        return results[:limit]

    async def list_by_thread_created_at(self, thread_id, *, user_id, created_at):
        target = canonical_run_created_at(created_at)
        matches = []
        for run_id in self._runs_by_thread.get(thread_id, ()):
            row = self._runs[run_id]
            if not conversations_access.record_of(row, user_id):
                continue
            try:
                if canonical_run_created_at(row["created_at"]) == target:
                    matches.append(row)
            except (TypeError, ValueError):
                continue
        return matches

    async def list_successful_regenerate_sources(self, thread_id, *, user_id=None):
        run_ids = self._runs_by_thread.get(thread_id) or ()
        sources: set[str] = set()
        for run_id in run_ids:
            run = self._runs.get(run_id)
            if run is None or run.get("operation_kind", "run") != "run" or run.get("status") != "success":
                continue
            if user_id is not None and not conversations_access.record_of(run, user_id):
                continue
            source = (run.get("metadata") or {}).get("regenerate_from_run_id")
            if isinstance(source, str) and source:
                sources.add(source)
        return sources

    async def list_edit_regenerate_runs(self, thread_id, *, user_id=None):
        run_ids = self._runs_by_thread.get(thread_id) or ()
        results = []
        for run_id in run_ids:
            run = self._runs.get(run_id)
            if run is None:
                continue
            if user_id is not None and not conversations_access.record_of(run, user_id):
                continue
            metadata = run.get("metadata") or {}
            source = metadata.get("regenerate_from_run_id")
            if metadata.get("replay_kind") == "edit" and isinstance(source, str) and source:
                results.append(run)
        results.sort(key=lambda r: r["created_at"])
        return results

    async def get_many_by_thread(self, thread_id, run_ids, *, user_id=None):
        thread_run_ids = self._runs_by_thread.get(thread_id) or ()
        return {
            run_id: run for run_id in thread_run_ids if run_id in run_ids and (run := self._runs.get(run_id)) is not None and run.get("operation_kind", "run") == "run" and (user_id is None or conversations_access.record_of(run, user_id))
        }

    async def update_status(self, run_id, status, *, error=None, stop_reason=None, goal_verdict=None, owner_worker_id=None):
        run = self._runs.get(run_id)
        if run is None:
            return False
        if owner_worker_id is not None and not self._live_owner(run, owner_worker_id):
            return False
        if owner_worker_id is not None and run["status"] == "interrupted" and status != "error":
            return False
        if owner_worker_id is not None and status == "success" and (run["status"] not in ("pending", "running") or run.get("cancel_action") is not None):
            return False
        # Guard: only transition rows that are still active. ``interrupted``
        # is included for the rollback path (``interrupted → error`` finalize).
        if run["status"] not in ("pending", "running", "interrupted"):
            return False
        run["status"] = status
        if error is not None:
            run["error"] = error
        if stop_reason is not None:
            run["stop_reason"] = stop_reason
        if goal_verdict is not None:
            run["goal_verdict"] = copy.deepcopy(goal_verdict)
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return True

    async def start_run(self, run_id) -> bool:
        run = self._runs.get(run_id)
        if run is None or run["status"] != "pending" or run.get("cancel_action") is not None:
            return False
        run["status"] = "running"
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return True

    async def update_model_name(self, run_id, model_name):
        if run_id in self._runs:
            self._runs[run_id]["model_name"] = model_name
            self._runs[run_id]["updated_at"] = datetime.now(UTC).isoformat()
            self._mark_changed(self._runs[run_id])

    async def delete(self, run_id, *, user_id=None):
        run = self._runs.pop(run_id, None)
        if run is not None:
            self._unindex_run(run_id, run["thread_id"], idempotency_key=run.get("idempotency_key"))

    async def delete_by_thread(self, thread_id: str, *, user_id=None) -> int:
        """Delete a thread's historical runs, keeping internal operation rows.

        Mirrors ``RunRepository.delete_by_thread``: only ``operation_kind ==
        "run"`` rows are removed, so durable thread-operation reservations keep
        protecting the thread until their own release path drops them.
        """
        removed = 0
        for run_id in list(self._runs_by_thread.get(thread_id, {})):
            run = self._runs.get(run_id)
            if run is None or run.get("operation_kind", "run") != "run":
                continue
            if user_id is not None and not conversations_access.record_of(run, user_id):
                continue
            self._runs.pop(run_id, None)
            self._unindex_run(run_id, run["thread_id"], idempotency_key=run.get("idempotency_key"))
            removed += 1
        return removed

    async def last_model_label(self, row: str) -> str | None:
        matches = (item for items in self._answer_details.values() for item in items if item["row"] == row)
        latest = max(matches, key=lambda item: item.get("at") or datetime.min.replace(tzinfo=UTC), default=None)
        return latest["display_name"] if latest else None

    async def answer_history(self, run_ids: list[str]) -> dict[str, list[dict]]:
        fields = ("message_id", "row", "key_kind", "model_provider")
        return {rid: [{k: answer[k] for k in fields} for answer in self._answer_details[rid]] for rid in run_ids if rid in self._answer_details}

    async def update_run_completion(self, run_id, *, status, require_terminal=False, owner_worker_id=None, **kwargs):
        run = self._runs.get(run_id)
        if run is None:
            return False
        current_status = run.get("status")
        if require_terminal and (status in ("pending", "running") or current_status != status or run.get("owner_worker_id") != owner_worker_id):
            return False
        allowed_sources = {"pending", "running", status}
        if status == "error":
            allowed_sources.add("interrupted")
        if current_status not in allowed_sources:
            return False
        run["status"] = status
        answers = kwargs.pop("model_answers", None)
        if kwargs.get("model_record") is not None:
            self._answer_details[run_id] = copy.deepcopy(answers or [])
        for key, value in kwargs.items():
            if require_terminal and key in ("error", "stop_reason", "goal_verdict"):
                continue
            if value is not None:
                run[key] = copy.deepcopy(value) if key == "goal_verdict" else value
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return True

    async def update_run_progress(self, run_id, **kwargs):
        if run_id in self._runs and self._runs[run_id].get("status") == "running":
            for key, value in kwargs.items():
                if value is not None:
                    self._runs[run_id][key] = value
            self._runs[run_id]["updated_at"] = datetime.now(UTC).isoformat()

    async def list_pending(self, *, before=None):
        now = before or datetime.now(UTC).isoformat()
        results = [r for r in self._runs.values() if r.get("operation_kind", "run") == "run" and r["status"] == "pending" and r["created_at"] <= now]
        results.sort(key=lambda r: r["created_at"])
        return results

    async def list_inflight(self, *, before=None):
        now = before or datetime.now(UTC).isoformat()
        results = [r for r in self._runs.values() if r["status"] in ("pending", "running") and r["created_at"] <= now]
        results.sort(key=lambda r: r["created_at"])
        return results

    async def _borrowed_inflight(self, _session):
        """Private loop-owned complete recovery snapshot; no second SQL checkout."""
        rows = [row for row in self._runs.values() if row["status"] in ("pending", "running")]
        if len(rows) > 100000:
            raise ValueError("Complete inflight recovery snapshot exceeds its limit")
        return deepcopy(sorted(rows, key=lambda row: row["run_id"]))

    async def aggregate_tokens_by_thread(self, thread_id: str, *, include_active: bool = False, user_id: str | None = None, by_row: bool = False) -> dict[str, Any]:
        statuses = (*SETTLED_TOKEN_RUN_STATUSES, "running") if include_active else SETTLED_TOKEN_RUN_STATUSES
        # Use the thread index for an O(runs-in-thread) lookup instead of
        # scanning every run in the process (mirrors ``list_by_thread``).
        run_ids = self._runs_by_thread.get(thread_id) or ()
        completed = [
            run for run_id in run_ids if (run := self._runs.get(run_id)) is not None and run.get("operation_kind", "run") == "run" and run.get("status") in statuses and (user_id is None or conversations_access.record_of(run, user_id))
        ]
        by_model: dict[str, dict] = {}
        for r in completed:
            usage_by_model = (r.get("model_record") or {}).get("rows") if by_row else r.get("token_usage_by_model")
            if usage_by_model:
                for model, usage in usage_by_model.items():
                    entry = by_model.setdefault(model, {"tokens": 0, "runs": 0})
                    entry["tokens"] += usage.get("total_tokens", 0)
                    entry["runs"] += 1
            elif not by_row:
                # Fallback for rows written before per-model accounting landed:
                # attribute the whole run to its single ``model_name``. Keeps
                # the legacy lead-only behavior for old data instead of
                # silently dropping it.
                model = r.get("model_name") or "unknown"
                entry = by_model.setdefault(model, {"tokens": 0, "runs": 0})
                entry["tokens"] += r.get("total_tokens", 0)
                entry["runs"] += 1
        return {
            "total_tokens": sum(r.get("total_tokens", 0) for r in completed),
            "total_input_tokens": sum(r.get("total_input_tokens", 0) for r in completed),
            "total_output_tokens": sum(r.get("total_output_tokens", 0) for r in completed),
            "total_runs": len(completed),
            "by_model": by_model,
            "by_caller": {
                "lead_agent": sum(r.get("lead_agent_tokens", 0) for r in completed),
                "subagent": sum(r.get("subagent_tokens", 0) for r in completed),
                "middleware": sum(r.get("middleware_tokens", 0) for r in completed),
            },
        }

    # ------------------------------------------------------------------
    # Multi-worker run ownership methods
    # ------------------------------------------------------------------

    @staticmethod
    def _live_owner(run, owner_worker_id) -> bool:
        from deerflow.utils.time import is_lease_expired

        return run.get("owner_worker_id") == owner_worker_id and not is_lease_expired(run.get("lease_expires_at"), grace_seconds=0)

    async def merge_owned_metadata(self, run_id, metadata, *, owner_worker_id):
        run = self._runs.get(run_id)
        if run is None or run["status"] not in ("pending", "running") or not self._live_owner(run, owner_worker_id):
            return False
        run["metadata"] = {**(run.get("metadata") or {}), **copy.deepcopy(metadata)}
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return True

    async def update_lease(
        self,
        run_id: str,
        *,
        owner_worker_id: str,
        lease_expires_at: str,
        allow_interrupted: bool = False,
    ) -> bool:
        run = self._runs.get(run_id)
        if run is None:
            return False
        if run["status"] not in (("pending", "running", "interrupted") if allow_interrupted else ("pending", "running")):
            return False
        if not self._live_owner(run, owner_worker_id):
            return False
        if datetime.fromisoformat(lease_expires_at) <= datetime.now(UTC):
            return False
        run["owner_worker_id"] = owner_worker_id
        run["lease_expires_at"] = lease_expires_at
        run["updated_at"] = datetime.now(UTC).isoformat()
        return True

    async def renew_lease(
        self,
        run_id: str,
        *,
        owner_worker_id: str,
        lease_expires_at: str,
        allow_interrupted: bool = False,
    ) -> LeaseRenewal:
        # Delegate through ``update_lease`` so lightweight subclasses and tests
        # that override the legacy primitive keep the same behavior.
        renewed = await self.update_lease(
            run_id,
            owner_worker_id=owner_worker_id,
            lease_expires_at=lease_expires_at,
            **({"allow_interrupted": True} if allow_interrupted else {}),
        )
        if not renewed:
            return LeaseRenewal(renewed=False)
        run = self._runs.get(run_id)
        return LeaseRenewal(
            renewed=True,
            cancel_action=run.get("cancel_action") if run is not None else None,
            cancel_actor_kind=run.get("cancel_actor_kind") if run is not None else None,
        )

    async def request_cancel(
        self, run_id: str, *, action: str, requested_by: str | None = None, return_details: bool = False, require_live_lease: bool = False, target: CancelTarget | None = None, batch_shutdown: bool = False
    ) -> str | CancelRequest | None:
        if action not in ("interrupt", "rollback"):
            raise ValueError(f"Unsupported cancellation action: {action}")
        if batch_shutdown and (action != "interrupt" or requested_by is not None or not require_live_lease or target is None):
            raise ValueError("Batch shutdown requires an owner-fenced interrupt")
        run = self._runs.get(run_id)
        if run is None or run["status"] not in ("pending", "running"):
            return None
        if target is not None and not target.matches(run):
            return None
        if require_live_lease and (not run.get("owner_worker_id") or not self._live_owner(run, run["owner_worker_id"])):
            return None
        if run.get("cancel_action") is None:
            if batch_shutdown and run.get("cancel_requested_at") is None:
                run["cancel_actor_kind"] = "gateway"
            elif requested_by is not None and run.get("cancel_requested_at") is None:
                run["cancel_actor_kind"] = "requester" if conversations_access.record_of(run, requested_by) else "manager"
            run["cancel_action"] = action
            run["updated_at"] = datetime.now(UTC).isoformat()
            run["cancel_requested_at"] = run.get("cancel_requested_at") or run["updated_at"]
            self._mark_changed(run)
        if return_details:
            return CancelRequest(run["cancel_action"], run.get("cancel_actor_kind"))
        return run["cancel_action"]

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
        run = self._runs.get(run_id)
        if run is None:
            return StatusFinalization(finalized=False)
        if owner_worker_id is not None and (run["status"] not in ("pending", "running") or not self._live_owner(run, owner_worker_id)):
            return StatusFinalization(finalized=False)
        if run.get("cancel_action") is not None:
            return StatusFinalization(
                finalized=False,
                cancel_action=run["cancel_action"],
                cancel_actor_kind=run.get("cancel_actor_kind"),
            )
        if run["status"] not in ("pending", "running"):
            return StatusFinalization(finalized=False)
        run["status"] = status
        if error is not None:
            run["error"] = error
        if stop_reason is not None:
            run["stop_reason"] = stop_reason
        if goal_verdict is not None:
            run["goal_verdict"] = copy.deepcopy(goal_verdict)
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return StatusFinalization(finalized=True)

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
        from deerflow.utils.time import is_lease_expired

        run = self._runs.get(run_id)
        if run is None or target is not None and not target.matches(run):
            return False
        if run["status"] not in ("pending", "running"):
            return False
        lease = run.get("lease_expires_at")
        if not is_lease_expired(lease, grace_seconds=grace_seconds):
            return False
        run["status"] = status
        run["error"] = error
        if stop_reason is not None:
            run["stop_reason"] = stop_reason
        run["updated_at"] = datetime.now(UTC).isoformat()
        self._mark_changed(run)
        return True

    async def list_inflight_with_expired_lease(
        self,
        *,
        before: str | None = None,
        grace_seconds: int = 10,
    ) -> list[dict[str, Any]]:
        now_dt = datetime.fromisoformat(before) if before else datetime.now(UTC)
        cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)
        results = []
        for r in self._runs.values():
            if r["status"] not in ("pending", "running"):
                continue
            created_at = r.get("created_at", "")
            if not created_at:
                continue
            try:
                created_dt = datetime.fromisoformat(created_at)
            except (ValueError, TypeError):
                continue
            if created_dt > now_dt:
                continue
            lease = r.get("lease_expires_at")
            if lease is None:
                # Pre-ownership rows: no lease means orphaned
                results.append(r)
            else:
                try:
                    lease_dt = datetime.fromisoformat(lease)
                    # Treat naive values as UTC — same convention as
                    # ``coerce_iso`` in the SQL store, so the comparison
                    # against the aware ``cutoff`` does not raise
                    # ``TypeError`` when heartbeat is enabled on SQLite
                    # (which drops tzinfo on read).
                    if lease_dt.tzinfo is None:
                        lease_dt = lease_dt.replace(tzinfo=UTC)
                    if lease_dt < cutoff:
                        results.append(r)
                except (ValueError, TypeError):
                    results.append(r)
        results.sort(key=lambda r: r["created_at"])
        return results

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
        user_id: str | None = None,
        model_name: str | None = None,
        metadata: dict[str, Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        created_at: str | None = None,
        grace_seconds: int = 10,
        idempotency_key: str | None = None,
        evidence_origin: str = "unknown",
        evidence_agent_id: str | None = None,
        idempotency_request: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        from deerflow.runtime.runs.manager import ConflictError

        now = datetime.now(UTC).isoformat()
        cutoff = datetime.now(UTC) - timedelta(seconds=grace_seconds)

        if idempotency_key is not None:
            for existing_id in self._runs_by_idempotency_key.get(idempotency_key, ()):
                existing = self._runs.get(existing_id)
                if existing is not None and existing.get("idempotency_key") == idempotency_key:
                    raise RunIdempotencyConflict(existing)

        # For reject: check if any active run exists in this thread.
        if multitask_strategy == "reject":
            for existing_id in self._runs_by_thread.get(thread_id, ()):
                r = self._runs.get(existing_id)
                if r is not None and r["status"] in ("pending", "running"):
                    raise ConflictError(f"Thread {thread_id} already has an active run")

        # For interrupt/rollback: claim inflight runs in this thread.
        # Two-pass so the memory path mirrors the SQL store's transactional
        # semantics — if any candidate is a live run owned by another worker
        # we must raise ConflictError WITHOUT having already mutated earlier
        # candidates. Mutating inline would leave the store in a half-
        # interrupted state on raise, diverging from SQL where a raise rolls
        # the whole transaction back.
        claimed = []
        change_seq: int | None = None
        if multitask_strategy in ("interrupt", "rollback"):
            candidates: list[dict[str, Any]] = []
            for existing_id in self._runs_by_thread.get(thread_id, ()):
                r = self._runs.get(existing_id)
                if r is None or r["status"] not in ("pending", "running"):
                    continue
                lease_expired = False
                existing_lease = r.get("lease_expires_at")
                if existing_lease is not None:
                    try:
                        lease_dt = datetime.fromisoformat(existing_lease)
                        # Treat naive values as UTC — same convention as
                        # the SQL store and ``coerce_iso``, so the
                        # comparison against the aware ``cutoff`` does not
                        # raise ``TypeError``.
                        if lease_dt.tzinfo is None:
                            lease_dt = lease_dt.replace(tzinfo=UTC)
                        lease_expired = lease_dt < cutoff
                        if lease_dt >= cutoff and r.get("owner_worker_id") != owner_worker_id:
                            # Live run owned by another worker — cannot
                            # interrupt, and the partial unique index would
                            # reject the INSERT anyway. Surface as ConflictError
                            # so the caller gets a clean signal. Raise before
                            # any mutation so the store is left untouched.
                            raise ConflictError(f"Thread {thread_id} already has an active run owned by another worker")
                    except (ValueError, TypeError):
                        pass
                if r.get("operation_kind", "run") != "run" and not lease_expired:
                    raise ConflictError(f"Thread {thread_id} has an active checkpoint write")
                if multitask_strategy == "rollback" and r.get("owner_worker_id") == owner_worker_id and not conversations_access.record_of(r, user_id):
                    raise ConflictError("Only the sender can roll back this run")
                candidates.append(r)
            # One position covers this atomic set of changes, with ``run_id``
            # ordering ties. The SQL store allocates the same single value for
            # the set from its singleton clock (``runtime/AGENTS.md``); marking
            # each row separately split one interrupt-and-replace into two
            # positions in the ``(change_seq, run_id)`` cursor consumers page
            # with. Allocate after the raise-only scan above so a rejected
            # operation does not consume a position.
            change_seq = self._next_change_seq()
            for r in candidates:
                r["status"] = "interrupted"
                r["error"] = "Cancelled by newer run"
                if r.get("cancel_action") is None:
                    # Only the original executor can restore its checkpoint.
                    r["cancel_action"] = multitask_strategy if r.get("owner_worker_id") == owner_worker_id else "interrupt"
                    r["cancel_requested_at"] = r.get("cancel_requested_at") or now
                r["owner_worker_id"] = owner_worker_id
                r["updated_at"] = now
                r["change_seq"] = change_seq
                claimed.append(r)

        new_row = {
            "run_id": run_id,
            "thread_id": thread_id,
            "assistant_id": assistant_id,
            "evidence_origin": evidence_origin,
            "evidence_agent_id": evidence_agent_id,
            "user_id": user_id,
            "model_name": model_name,
            "status": "pending",
            "operation_kind": operation_kind,
            "multitask_strategy": multitask_strategy,
            "metadata": metadata or {},
            "kwargs": kwargs or {},
            "error": None,
            "owner_worker_id": owner_worker_id,
            "lease_expires_at": lease_expires_at,
            "idempotency_key": idempotency_key,
            "idempotency_request": copy.deepcopy(idempotency_request),
            "cancel_action": None,
            "cancel_actor_kind": None,
            "cancel_requested_at": None,
            "created_at": created_at or now,
            "updated_at": now,
        }
        if change_seq is None:
            change_seq = self._next_change_seq()
        new_row["change_seq"] = change_seq
        previous = self._runs.get(run_id)
        if previous is not None:
            if previous["thread_id"] != thread_id:
                self._unindex_run(run_id, previous["thread_id"])
            prev_idem_key = previous.get("idempotency_key")
            if prev_idem_key is not None and prev_idem_key != idempotency_key:
                self._unindex_idempotency_key(run_id, prev_idem_key)
        self._runs[run_id] = new_row
        self._index_run(run_id, thread_id, idempotency_key=idempotency_key)
        # Commit acknowledgments must not change when a later writer mutates
        # the in-memory row while the caller is waiting to receive this result.
        return copy.deepcopy(new_row), copy.deepcopy(claimed)
