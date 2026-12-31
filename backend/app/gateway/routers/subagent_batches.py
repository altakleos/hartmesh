"""Owner-scoped progress and control API for durable subagent batches."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.gateway.agent_conversations import require_conversation
from app.gateway.authz import require_cancel_permission_if, require_permission
from app.gateway.deps import (
    get_current_user,
    get_subagent_batch_repo,
    get_subagent_batch_service,
)
from app.gateway.hidden_context import administrator_session
from deerflow.access import batches as batch_access
from deerflow.models.call_failures import person_view_of_subagent_error
from deerflow.utils.thinking import without_inline_thinking
from deerflow.utils.thread_id import ThreadId

router = APIRouter(prefix="/api/threads/{thread_id}/subagent-batches", tags=["subagent-batches"])
_ITEM_STATUSES = {"pending", "queued", "leased", "running", "succeeded", "failed", "cancelled"}
# A full row holds up to max_result_chars of report plus as much evidence JSON:
# 2M characters at the config ceiling. Export loads one page into memory (and
# decodes its JSON on the event loop) before streaming it, so keep pages small.
_RESULTS_EXPORT_PAGE_SIZE = 10


def _as_read(request: Request, item: dict) -> dict:
    """*item* with its ``error`` as the session reads it (``person_view_of_subagent_error``); the row is unchanged."""
    if not isinstance(item, dict) or item.get("error") is None or administrator_session(request):
        return item
    return {**item, "error": person_view_of_subagent_error(item["error"], item.get("status"))}


def _synths(request: Request, thread_id: str) -> bool:
    """Whether the read rule found this a synth's conversation, where nobody is shown thinking."""
    return getattr(getattr(request, "state", None), "agent_conversation_thread_id", None) == thread_id


def _without_thinking(item: dict) -> dict:
    """*item* of a synth's batch with its report as people read it, also one stored with thinking."""
    words = {key: without_inline_thinking(item[key]) or None for key in ("report", "result", "result_preview") if isinstance(item.get(key), str)}
    if "result_preview" in words and "result" in words:
        # Cut from the whole report: the start of a stored one can be thinking only.
        words["result_preview"] = (words["result"] or "")[: len(item["result_preview"])] or None
    return {**item, **words}


async def _user_id(request: Request) -> str:
    user_id = await get_current_user(request)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user_id


async def _owned_batch(request: Request, thread_id: str, batch_id: str, *, action: str | None = None) -> tuple[object, str, dict]:
    repo = get_subagent_batch_repo(request)
    user_id = await _user_id(request)
    batch = await repo.get_batch(batch_id, user_id=user_id)
    if batch is None or not batch_access.in_thread(batch, thread_id):
        raise HTTPException(status_code=404, detail="Subagent batch not found")
    if action and batch.get("read_only") and not (action == "cancel" and "cancel" in batch.get("controls", [])):
        raise HTTPException(status_code=409, detail="This batch is read-only on this Gateway")
    return repo, user_id, batch


async def _visible_controls(request: Request, thread_id: str, batches: list[dict]) -> list[dict]:
    """The owner's progress remains readable after control permission is lost."""
    if not any(batch.get("controls") for batch in batches):
        return batches
    auth = getattr(request.state, "auth", None)
    can_cancel = getattr(request.app.state, "subagent_batches_available", False) and (auth is None or (auth.has_permission("threads", "write") and auth.has_permission("runs", "cancel")))
    if can_cancel:
        try:
            can_cancel = await require_conversation(request, thread_id)
        except HTTPException as error:
            if error.status_code != 404:
                raise
            can_cancel = False
    return batches if can_cancel else [{**batch, "controls": []} if batch.get("controls") else batch for batch in batches]


@router.get("")
@require_permission("threads", "read", owner_check=True)
async def list_batches(thread_id: ThreadId, request: Request, limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    repo = get_subagent_batch_repo(request)
    rows = await repo.list_by_thread(thread_id, user_id=await _user_id(request), limit=limit)
    return await _visible_controls(request, thread_id, rows)


@router.get("/{batch_id}")
@require_permission("threads", "read", owner_check=True)
async def get_batch(thread_id: ThreadId, batch_id: str, request: Request) -> dict:
    _repo, _user_id_value, batch = await _owned_batch(request, thread_id, batch_id)
    return (await _visible_controls(request, thread_id, [batch]))[0]


@router.get("/{batch_id}/items")
@require_permission("threads", "read", owner_check=True)
async def list_batch_items(
    thread_id: ThreadId,
    batch_id: str,
    request: Request,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    status: str | None = Query(None),
) -> list[dict]:
    if status is not None and status not in _ITEM_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown batch item status")
    repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id)
    synth = _synths(request, thread_id)
    items = await repo.list_items(batch_id, user_id=user_id, offset=offset, limit=limit, status=status, include_result=synth, include_retry_token=True) or []
    if synth:  # The whole report was read for the preview only; the list stays without it.
        items = [{key: value for key, value in _without_thinking(item).items() if key not in ("result", "result_artifact")} for item in items]
    return [_as_read(request, item) for item in items]


@router.get("/{batch_id}/items/{position}")
@require_permission("threads", "read", owner_check=True)
async def get_batch_item(
    thread_id: ThreadId,
    batch_id: str,
    request: Request,
    position: int = Path(..., ge=0),
) -> dict:
    _repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id)
    item = await get_subagent_batch_service(request).read_browser_batch_item(
        batch_id=batch_id,
        user_id=user_id,
        thread_id=thread_id,
        position=position,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Subagent batch item not found")
    return _as_read(request, _without_thinking(item) if _synths(request, thread_id) else item)


@router.post("/{batch_id}/pause")
@require_permission("threads", "write", owner_check=True)
async def pause_batch(thread_id: ThreadId, batch_id: str, request: Request) -> dict:
    repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id, action="pause")
    return await repo.pause_batch(batch_id, user_id=user_id)


@router.post("/{batch_id}/resume")
@require_permission("threads", "write", owner_check=True)
async def resume_batch(thread_id: ThreadId, batch_id: str, request: Request) -> dict:
    repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id, action="resume")
    return await repo.resume_batch(batch_id, user_id=user_id)


@router.post("/{batch_id}/cancel")
@require_permission("threads", "write", owner_check=True)
async def cancel_batch(thread_id: ThreadId, batch_id: str, request: Request) -> dict:
    if not getattr(request.app.state, "subagent_batches_available", False):
        raise HTTPException(status_code=503, detail="Subagent batch worker is not running")
    _repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id, action="cancel")
    require_cancel_permission_if(request, _batch.get("continuation_status") is not None)
    attribution = {"requester_stop": True} if _batch.get("follow_up") else {}
    result = await get_subagent_batch_service(request).cancel_batch(batch_id=batch_id, user_id=user_id, **attribution)
    if result is None:
        raise HTTPException(status_code=404, detail="Subagent batch not found")
    return result


class RetryBatchItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    retry_token: str = Field(min_length=1, max_length=128)
    confirm_interruption: bool = False


@router.post("/{batch_id}/items/{item_id}/retry")
@require_permission("threads", "write", owner_check=True)
async def retry_batch_item(thread_id: ThreadId, batch_id: str, item_id: str, request: Request, body: RetryBatchItem | None = None) -> dict:
    repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id, action="retry")
    item = await repo.retry_item(batch_id, item_id, user_id=user_id, **(body.model_dump() if body else {}))
    if item is None:
        if body is not None:
            raise HTTPException(status_code=409, detail={"code": "batch_item_retry_conflict", "message": "This item could not be retried. Check the latest result before trying again."})
        raise HTTPException(status_code=409, detail="Only failed items of a batch that is not cancelled can be retried. An interrupted item also needs its retry token and a confirmation")
    return item


@router.get("/{batch_id}/results.jsonl")
@require_permission("threads", "read", owner_check=True)
async def export_batch_results(thread_id: ThreadId, batch_id: str, request: Request) -> StreamingResponse:
    repo, user_id, _batch = await _owned_batch(request, thread_id, batch_id)

    async def lines() -> AsyncIterator[bytes]:
        offset = 0
        while True:
            page = await repo.list_items(
                batch_id,
                user_id=user_id,
                offset=offset,
                limit=_RESULTS_EXPORT_PAGE_SIZE,
                include_result=True,
            )
            if not page:
                break
            for item in page:
                shown = _without_thinking(item) if _synths(request, thread_id) else item
                yield (json.dumps(_as_read(request, shown), ensure_ascii=False, default=str) + "\n").encode()
            offset += len(page)

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{batch_id}-results.jsonl"'},
    )
