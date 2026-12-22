"""Drive human-requested employee job items inside their one admitted run."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.subagents.batch_lease import join_batch_cleanup, wait_for_terminal_cleanup

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _BackgroundResult:
    result: Any
    snapshot: Callable[[], dict[str, Any]] | None
    cleanup_deadline: float | None


@dataclass
class BoundBatchItems:
    repository: Any
    batch_id: str
    run_id: str
    thread_id: str
    user_id: str
    instance_id: str
    work_seconds: int = 900
    _final_started: bool = field(default=False, init=False)
    unsettled_interruption: bool = field(default=False, init=False)
    deadline_summary: dict[str, int | list[int]] | None = field(default=None, init=False)

    _deadline: datetime | None = field(default=None, init=False)
    _background_results: dict[str, _BackgroundResult] = field(default_factory=dict, init=False, repr=False, compare=False)

    def observe_background_result(self, item_id, result, *, snapshot=None, cleanup_deadline=None):
        # The executor updates this holder in place even while the poller sleeps.
        # Acceptance can also suspend after the registry entry was removed.
        self._background_results[item_id] = _BackgroundResult(result, snapshot, cleanup_deadline)

    def _observed_result(self, item_id):
        observation = self._background_results.get(item_id)
        return observation.result if observation is not None else None

    def items_open(self):
        return self._deadline is not None and datetime.now(UTC) < self._deadline

    async def _execute_item(self, execute, item, may_drain):
        try:
            outcome = await execute(item)
            # Only a retryable failure can release another attempt while a
            # late guard is still pending. Store completed reports promptly.
            attempts_left = item.get("attempt", 0) < item["batch"].get("max_attempts", 1)
            if not outcome["succeeded"] and attempts_left and outcome.get("stop_reason") != MODEL_STREAM_INTERRUPTED_STOP_REASON:
                await wait_for_terminal_cleanup(self._observed_result(item["id"]))
            return outcome
        except (Exception, asyncio.CancelledError):
            observation = self._background_results.get(item["id"])
            if observation is not None and may_drain():
                # Recovery can replay even a last attempt when the poller
                # failed. Use only the time left in the poller's grace period.
                _, cancellation = await join_batch_cleanup(wait_for_terminal_cleanup(observation.result, unwinding=True, until=observation.cleanup_deadline))
                if cancellation is not None:
                    raise cancellation
            raise

    def _with_latest_evidence(self, item_id, fields):
        observation = self._background_results.get(item_id)
        if observation is not None and observation.snapshot is not None:
            # Cleanup publishes cumulative usage. Keep the original report,
            # acceptance and any larger total already captured by the poller.
            snapshot = observation.snapshot()
            if fields.get("stop_reason") == MODEL_STREAM_INTERRUPTED_STOP_REASON and not fields.get("result") and snapshot.get("result"):
                fields = {**fields, **{key: snapshot[key] for key in ("result", "result_preview", "result_truncated", "result_artifact") if key in snapshot}}
            latest = snapshot.get("token_usage")
            previous = fields.get("token_usage")
            if latest and (not previous or latest.get("total_tokens", 0) > previous.get("total_tokens", 0)):
                return {**fields, "token_usage": latest}
        return fields

    async def _finish_item(self, item_id, *, stopped, finish_attempts, **fields):
        result = self._observed_result(item_id)
        if result is not None and result.stream_interrupted:
            fields["stop_reason"] = MODEL_STREAM_INTERRUPTED_STOP_REASON
        if not fields["succeeded"]:
            fields = self._with_latest_evidence(item_id, fields)
        finish_attempts[item_id] = 1
        try:
            return await self.repository.finish_bound_item(self.batch_id, item_id, **fields)
        except Exception:
            if fields.get("stop_reason") != MODEL_STREAM_INTERRUPTED_STOP_REASON or stopped() or not self.items_open():
                raise
            # Retry only the evidence write. The repository checks the same run,
            # running item and lease under lock, even after a lost commit response.
            finish_attempts[item_id] = 2
            return await self.repository.finish_bound_item(self.batch_id, item_id, **fields)

    def _interruptions(self, active, *, eligible=None):
        interruptions = {}
        for task, item_id in active.items():
            if eligible is not None and item_id not in eligible:
                continue
            if task.done() and not task.cancelled() and task.exception() is None:
                outcome = task.result()
                if isinstance(outcome, dict) and outcome.get("stop_reason") == MODEL_STREAM_INTERRUPTED_STOP_REASON:
                    interruptions[item_id] = self._with_latest_evidence(item_id, outcome)
                    continue
            observation = self._background_results.get(item_id)
            if observation is not None and observation.result.stream_interrupted:
                interruptions[item_id] = observation.snapshot() if observation.snapshot is not None else {}
        return interruptions

    async def _drain_items(self, active, owner, identity, may_drain, finish_attempts, *, receipt=None, saved=None):
        # Cancellation and timeout share a single drain. The cutoff receipt
        # authorizes enrichment of retired items, never a return to running.
        eligible = receipt.owned_items if receipt else None
        failed = False
        for task in active:
            task.cancel()
        pending = set(active)
        candidates = active
        attempted = dict(saved or {})
        while candidates:
            interruptions = self._interruptions(candidates, eligible=eligible)
            self.unsettled_interruption |= bool(interruptions)
            # A cancelled finish may already have spent one or both writes.
            evidence = {item_id: snapshot for item_id, snapshot in interruptions.items() if finish_attempts.get(item_id, 0) < 2 and snapshot != attempted.get(item_id)}
            if evidence and may_drain():
                attempted.update(evidence)
                try:
                    if receipt:
                        await self._save_deadline_report(identity, receipt, evidence, may_drain)
                    else:
                        await self._save_early_report(identity, owner, evidence, may_drain, finish_attempts)
                except Exception:
                    failed = True
                    # The worker still carries the stop guard into run settlement.
                    logger.warning("Could not save interrupted item evidence for conversation job %s", self.batch_id)
            if not pending:
                break
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            # A holder may publish more while another helper drains. Recheck
            # those holders once more before returning the group to the worker.
            candidates = {task: active[task] for task in done} if pending else active

        active.clear()
        if receipt and failed:
            raise RuntimeError("Could not save the interrupted deadline report.")

    async def _save_early_report(self, identity, owner, evidence, may_drain, finish_attempts):
        # Only repeat storage, under the same run, lease and deadline checks.
        # The first write may have committed without an acknowledgement.
        # New partials or usage published during drain are separate snapshots.
        try:
            await self.repository.record_bound_interruption_evidence(self.batch_id, **identity, lease_owner=owner, interrupted_items=evidence)
        except Exception:
            retry = {item_id: fields for item_id, fields in evidence.items() if item_id not in finish_attempts}
            if not retry or not may_drain():
                raise
            await self.repository.record_bound_interruption_evidence(self.batch_id, **identity, lease_owner=owner, interrupted_items=retry)

    async def _save_deadline_report(self, identity, receipt, evidence, may_drain):
        for attempt in range(2):
            try:
                return await self.repository.record_bound_deadline_interruptions(self.batch_id, **identity, receipt=receipt, interrupted_items=evidence)
            except Exception:
                # Retry only this idempotent write under the same receipt.
                if attempt or not may_drain():
                    raise

    async def _commit_cutoff(self, identity, owner, now, interruptions, may_drain):
        for attempt in range(2):
            try:
                return await self.repository.timeout_bound_items(self.batch_id, **identity, now=now, lease_owner=owner, interrupted_items=interruptions)
            except Exception:
                # The first commit may have succeeded without acknowledgement.
                if attempt or not may_drain():
                    raise

    async def run_items(self, execute, *, stopped: Callable[[], bool], may_drain: Callable[[], bool] | None = None):
        # Gateway shutdown stops normal work. The owner can still observe
        # cleanup within the poller budget and settle interrupted evidence.
        may_drain = may_drain or (lambda: not stopped())
        identity = {"run_id": self.run_id, "thread_id": self.thread_id, "user_id": self.user_id}
        owner = uuid4().hex
        active = {}
        finish_attempts = {}
        try:
            while not stopped():
                batch = await self.repository.get_bound_run(self.batch_id, **identity, work_seconds=self.work_seconds)
                if batch is None or stopped():
                    break
                if self._final_started:
                    return
                now = datetime.now(UTC)
                if not active and not batch["unfinished"]:
                    if not await self.repository.begin_bound_final(self.batch_id, **identity, now=now):
                        break
                    self._final_started = True
                    if positions := batch["timed_out_positions"]:
                        counts = batch["counts"]
                        self.deadline_summary = {
                            "succeeded": counts.get("succeeded", 0),
                            "failed": counts.get("failed", 0),
                            "timed_out_item_positions": positions,
                        }
                    return
                self._deadline = batch["items_deadline"]
                remaining = (self._deadline - now).total_seconds()
                if remaining <= 0:
                    interruptions = self._interruptions(active)
                    # Do not lose the receipt if shutdown overlaps the commit.
                    receipt, cancellation = await join_batch_cleanup(self._commit_cutoff(identity, owner, now, interruptions, may_drain))
                    if receipt:
                        _, during_drain = await join_batch_cleanup(self._drain_items(active, owner, identity, may_drain, finish_attempts, receipt=receipt, saved=interruptions))
                        cancellation = cancellation or during_drain
                    if cancellation is not None:
                        raise cancellation
                    if not receipt or stopped():
                        break
                    self.unsettled_interruption = False
                    self._background_results.clear()
                    continue
                slots = batch["max_running_items"] - len(active)
                if slots > 0:
                    items = await self.repository.claim_bound_items(self.batch_id, **identity, lease_owner=owner, now=now, limit=slots)
                    if stopped() or datetime.now(UTC) >= batch["items_deadline"]:
                        continue
                    for item in items:
                        active[asyncio.create_task(self._execute_item(execute, item, may_drain))] = item["id"]
                if not active:
                    await asyncio.sleep(min(remaining, 0.25))
                    continue
                await asyncio.wait(active, timeout=min(remaining, 0.5), return_when=asyncio.FIRST_COMPLETED)
                for task, item_id in list(active.items()):
                    if task.done() and not stopped():
                        completed_at = datetime.now(UTC)
                        if completed_at >= batch["items_deadline"]:
                            break
                        outcome = task.result()
                        if not await self._finish_item(item_id, stopped=stopped, finish_attempts=finish_attempts, **identity, lease_owner=owner, **outcome, completed_at=completed_at):
                            raise RuntimeError("The conversation job was interrupted.")
                        # A settled failure can queue another attempt under this same item ID.
                        finish_attempts.pop(item_id, None)
                        self._background_results.pop(item_id, None)
                        del active[task]
            raise RuntimeError("The conversation job is no longer admitted.")
        finally:
            self._deadline = None
            try:
                _, cancellation = await join_batch_cleanup(self._drain_items(active, owner, identity, may_drain, finish_attempts))
            finally:
                self._background_results.clear()
            if cancellation is not None:
                raise cancellation
