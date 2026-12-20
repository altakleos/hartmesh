"""An administrator's on-demand probe of a blocked key, or of a blocked model on one key.

Same guard as ``company_model_keys`` (browser session, administrator role),
sharing its budget of probes per minute (``reserve_check``). The probe is
``provider_keys.model_checks``: a key-wide entry is probed through the earliest
listed row the key serves; a per-model entry, through every key of that
model's row (``key_states.targets_asked``); a key noted as refusing for no
known reason (the id is then the note's), through the earliest row it
serves. Success closes that entry, and ends the key's note. Failure records
nothing, so the pause and the next scheduled probe stay as they were, and
nothing here opens an entry. Responses give the kind the probe met (none when
it met none), the provider's HTTP status and its code, scrubbed of keys as
``call_failures`` reads it; never a key or the provider's words.
"""

import asyncio
from time import time as _clock

from fastapi import APIRouter, Depends, HTTPException

from app.gateway.provider_keys import company, model_checks
from app.gateway.provider_keys import key_states as store
from app.gateway.routers.auth import require_session_source
from app.gateway.routers.company_model_keys import _admin, _sessions
from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.key_states import CheckOutcome, CheckTarget

PREFIX = "/api/model-states"
ERRORS = {
    "missing": "This has already been resolved. Refresh the page.",
    "unchecked": "Nothing offered uses this key now, so it cannot be checked.",
}

router = APIRouter(prefix=PREFIX, tags=["model-states"], dependencies=[Depends(require_session_source), Depends(_admin)])


def _refuse(code: str, status: int) -> None:
    raise HTTPException(status, detail={"code": code, "message": ERRORS[code]})


async def _outcome(target: CheckTarget, sessions) -> CheckOutcome:
    """The check of *target*: the one in flight for its key, joined, or one of its own."""
    future = key_states.request_check(target)
    if future is None:
        # No receiver in this process (a Gateway that has not finished its start): checked here.
        return await model_checks.check(target, sessions)
    return await asyncio.shield(asyncio.wrap_future(future))


def _answer(outcome: CheckOutcome, model: str | None) -> dict:
    """What the check found: a kind only where it met one, else none, beside the provider's status and code."""
    return {
        "works": outcome.works,
        "kind": outcome.kind,
        "status": outcome.status,
        "code": outcome.code,
        "at": outcome.at.isoformat(),
        "model": model,
    }


@router.post("/{state_id}/check")
async def check_again(state_id: str):
    """Check again a state, or a key noted as refusing for no known reason (*state_id* is then the note's id)."""
    sessions = _sessions()
    config = (await asyncio.to_thread(get_app_config)).without_states()
    found = await store.checked_again(sessions, state_id)
    if found is not None:
        state, held = found
        targets, model = key_states.targets_asked(config, state, held), state.model
    elif (noted := await store.noted_key(sessions, state_id)) is not None:
        target = key_states.target_of_key(config, noted)
        targets, model = ([target] if target is not None else []), None
    else:
        _refuse("missing", 404)
    if not targets:
        _refuse("unchecked", 409)
    await company.reserve_check(sessions, _clock())
    outcomes = await asyncio.gather(*(_outcome(target, sessions) for target in targets))
    first = _answer(outcomes[0], model)
    # Each further key of the row: whether that model replies through it.
    others = [_answer(outcome, target.model) for target, outcome in zip(targets[1:], outcomes[1:], strict=True)]
    return {**first, "others": others}
