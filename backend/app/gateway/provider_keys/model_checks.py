"""Sending a probe message through one key to one model, and recording what it shows.

Only what such a probe finds opens, alters or closes an entry of ``key_states``.
The harness asks for one (``deerflow.config.key_states.request_check``) with a
purpose:

- ``confirm`` follows a person's failed call whose provider signalled a used-up
  quota, a turned-away key or a withdrawn model, or whose model DeerFlow
  stopped retrying. An entry of that kind is opened, timed by the probe, only
  when the probe fails for the very same reason;
- ``due`` comes at a run's start once an entry's pause is over. Success closes
  it; the same failure again doubles the pause; a failure of a different kind
  turns the entry into that kind, timed from that kind's initial pause. A
  key-wide entry whose probe is silent, or fails with no sign, counts as the
  same failure. A due probe records only while the entry keeps the due time
  it was sent for;
- ``asked`` comes from an administrator or an operator. Success closes the
  entry; a failure records nothing;
- ``unsigned`` follows a person's call refused with no sign to explain it
  (never a rejected request). When the probe is refused the same way, the
  Gateway writes a note on the key: refusing for no known reason, its status
  and code kept. Notes are not states and drop nothing. A reply through the
  key, from a person's call or any probe, ends the note.

A check that could not be built sends nothing and records nothing.

The client is made as ``probe`` makes one for a candidate key: the named entry
alone in a one-model configuration, through the model factory, so an address
a company typed in gets the clients that refuse private addresses. It streams
and stops as soon as any content arrives, reasoning counted. It tries once
(the SDK's retries disabled), and ``CHECK_SECONDS`` bounds it twice: as the
client's timeout and around the whole exchange, however long the row would
let its calls run. A failure is classified exactly as a person's call is
(``call_failures``, with the provider's signs).

The probe text is fixed and carries no one's data. Each probe writes a single
log line (outcome, HTTP status, provider code, and which key: its setting, or
``a company's key``), with no key and none of the provider's text.

``register`` runs once per installation, in the Gateway that loaded the
entries, and sends every probe on that Gateway's own loop.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from concurrent.futures import Future
from typing import Any

from deerflow.config import key_states
from deerflow.config.key_states import KEY_KINDS, CheckOutcome, CheckTarget, StateKind

logger = logging.getLogger(__name__)

# The whole of what a check sends.
MESSAGE = "This is a connection check. Reply with the single word: ready."
CHECK_SECONDS = 30.0
# Names model clients give their timeout besides ``timeout``; the check's own replaces them.
_TIMEOUT_FIELDS = ("request_timeout", "default_request_timeout", "timeout")


class _NoAnswer(Exception):
    """The stream ended without a piece of an answer."""


class _NotBuilt(Exception):
    """The entry the check names could not be built as a client that sends."""


def _client(target: CheckTarget, key: str | None = None):
    """The client the check sends with; with *key*, proven to carry it, as a probe's client is."""
    from app.gateway.provider_keys.probe import _ConfigWithOneModel, carries
    from deerflow.config.model_config import ModelConfig
    from deerflow.models.factory import create_chat_model
    from deerflow.models.unanswered import UnansweredChatModel

    found = target.config.get_model_config(target.entry) if target.config is not None else None
    if found is None:
        raise _NotBuilt("entry")
    fields = {name: value for name, value in found.model_dump(exclude_none=True).items() if name not in _TIMEOUT_FIELDS}
    entry = ModelConfig(**{**fields, "fallbacks": []})
    client = create_chat_model(
        entry.name,
        app_config=_ConfigWithOneModel(target.config, entry),
        attach_tracing=False,
        client_retries=False,
        model_overrides={"timeout": CHECK_SECONDS},
    )
    if isinstance(client, UnansweredChatModel):
        # Never built through a configuration of one model; a check through one would send nothing.
        raise _NotBuilt("unanswered")
    if key is not None and not carries(client, key):
        # The client would ask with another key (its SDK's own reading of the environment, say).
        raise _NotBuilt("key_not_used")
    return client, found


def _kind_of(error: BaseException, provider_id: str | None, secrets: tuple[str, ...]) -> tuple[StateKind | None, int | None, str | None, bool]:
    """The state a failed check meets, with the model provider's status and code, and whether it refused the key with no sign.

    No kind for a refusal or rejection with no sign.
    """
    from deerflow.models.call_failures import deerflow_reading, provider_named, public_class, read_failure, refused_without_sign

    if isinstance(error, TimeoutError | _NoAnswer):
        return "not_answering", None, None, False
    failure = read_failure(error, provider_named(provider_id), secrets=secrets)
    if failure.sign in ("limit_reached", "key_refused"):
        # A limit or a refusal of one model alone is no state: states of a key are kept for the whole key.
        return (None if failure.of == "model" else key_states.STATE_OF_CLASS[failure.sign]), failure.status, failure.code, False
    if failure.sign == "no_longer_offered":
        return "gone", failure.status, failure.code, False
    reading = deerflow_reading(error)
    if public_class(failure, reading) == "did_not_answer":
        return "not_answering", failure.status, failure.code, False
    return None, failure.status, failure.code, refused_without_sign(failure, reading)


async def send(target: CheckTarget, *, key: str | None = None) -> CheckOutcome:
    """Send the check *target* names and read what came back; nothing is written.

    With *key*, the check is refused unless the client carries that key.
    """
    from langchain_core.messages import HumanMessage

    from deerflow.agents.middlewares.model_switch_middleware import _carries_content
    from deerflow.models.call_failures import row_facts, secrets_of

    provider_id = row_facts(target.config, target.entry)[0] if target.config is not None else None
    secrets: tuple[str, ...] = ()
    try:
        async with asyncio.timeout(CHECK_SECONDS):
            client, _ = await asyncio.to_thread(_client, target, key)
            secrets = secrets_of(client)
            async for piece in client.astream([HumanMessage(content=MESSAGE)], config={"callbacks": []}):
                if _carries_content(piece):
                    break
            else:
                raise _NoAnswer()
    except _NotBuilt as error:
        outcome = CheckOutcome(works=False, kind=None, at=key_states.clock(), code=f"not_built_{error.args[0]}")
        _log(target, outcome)
        return outcome
    except Exception as error:  # noqa: BLE001 - every failure is a finding about the key, and its words are never passed on
        kind, status, code, refused = _kind_of(error, provider_id, secrets)
        outcome = CheckOutcome(works=False, kind=kind, at=key_states.clock(), status=status, code=code or ("timeout" if isinstance(error, TimeoutError) else None), refused=refused)
        _log(target, outcome)
        return outcome
    outcome = CheckOutcome(works=True, kind=None, at=key_states.clock())
    _log(target, outcome)
    return outcome


def _log(target: CheckTarget, outcome: CheckOutcome) -> None:
    from app.gateway.provider_keys.key_states import _subject_text

    result = "works" if outcome.works else f"fails ({outcome.kind or ('refused, no sign' if outcome.refused else 'no state')})"
    logger.info(
        "Model key check (%s): %s, model %s, %s (HTTP %s, code %s).",
        target.purpose,
        _subject_text(target.key),
        target.model,
        result,
        outcome.status if outcome.status is not None else "none",
        outcome.code or "none",
    )


def _subject_model(target: CheckTarget, kind: str | None) -> str | None:
    return None if kind in KEY_KINDS else target.model


async def check(target: CheckTarget, sessions: Any = None) -> CheckOutcome:
    """Send the check and write what it found, as its purpose says."""
    from app.gateway.provider_keys import key_states as store
    from deerflow.models.call_failures import row_facts

    outcome = await send(target)
    if sessions is None:
        from deerflow.persistence.engine import get_session_factory

        sessions = get_session_factory()
    if sessions is None:
        logger.warning("Model key check: no database to record it in.")
        return outcome
    provider_id = row_facts(target.config, target.entry)[0] if target.config is not None else None
    try:
        await _record(store, sessions, target, outcome, provider_id)
    except Exception as error:  # noqa: BLE001 - a check left unrecorded leaves the states as they were
        logger.warning("Model key check could not be recorded (%s).", type(error).__name__)
    return outcome


def sent_nothing(outcome: CheckOutcome) -> bool:
    """Whether a check could not be built, so nothing reached the model provider: it finds nothing about the key."""
    return not outcome.works and (outcome.code or "").startswith("not_built_")


async def _record(store, sessions: Any, target: CheckTarget, outcome: CheckOutcome, provider_id: str | None) -> None:
    if sent_nothing(outcome):
        return
    if outcome.works and target.key in key_states.noted():
        # An answer through a noted key, whatever the check was for: its note ends.
        await store.end_note(sessions, target.key)
    held_kind = target.kind
    if target.purpose == "unsigned":
        if not outcome.works and outcome.refused:
            await store.note(sessions, target.config, target.key, model=target.model, provider=provider_id, status=outcome.status, code=outcome.code, at=outcome.at)
        return
    if target.purpose == "confirm":
        if not outcome.works and held_kind is not None and outcome.kind == held_kind:
            await store.begin(sessions, target.config, target.key, held_kind, model=_subject_model(target, held_kind), provider=provider_id, by="check", at=outcome.at)
        return
    subject_model = _subject_model(target, held_kind)
    if target.purpose == "asked":
        if outcome.works and held_kind is not None:
            await store.end(sessions, target.key, model=subject_model, by="operator", at=outcome.at)
        return
    # Due: the state checked again, recorded only while it still has the due time the check was sent for.
    if held_kind is None:
        return
    if outcome.works:
        await store.end(sessions, target.key, model=subject_model, by="check", at=outcome.at, seen=target.seen)
        return
    found = outcome.kind or held_kind
    if held_kind in KEY_KINDS and outcome.kind in (None, "not_answering"):
        # A used-up or turned-away key may stay silent, or answer an unsigned failure, to a probe:
        # that is no sign it has recovered, so it counts as a repeat and no model is set aside instead.
        # A signed withdrawal is about the model alone: the key's state ends and that model's begins.
        found = held_kind
    if (found in KEY_KINDS) == (held_kind in KEY_KINDS):
        # A failure that maps to no kind (an unsigned refusal or a rejection) counts as a repeat.
        await store.change(sessions, target.config, target.key, found, model=subject_model, by="check", at=outcome.at, seen=target.seen)
        return
    # A model's entry whose key now has a key-wide sign: close it and open the key's, with its initial pause.
    if await store.end(sessions, target.key, model=subject_model, by="check", at=outcome.at, seen=target.seen):
        await store.begin(sessions, target.config, target.key, found, model=_subject_model(target, found), provider=provider_id, by="check", at=outcome.at)


def register(loop: asyncio.AbstractEventLoop, sessions: Any = None) -> None:
    """Send every check the harness asks for on *loop*, from any thread; nobody waits on that loop for one.

    Each runs in an empty context: nothing of the person's run whose call
    asked for it (trace, user, run id) goes with the probe.
    """
    from app.gateway.provider_keys import key_states as store

    def on_loop(coroutine) -> Future:
        return contextvars.Context().run(asyncio.run_coroutine_threadsafe, coroutine, loop)

    async def end_note(key) -> None:
        try:
            await store.end_note(sessions or _sessions(), key)
        except Exception as error:  # noqa: BLE001 - the note stays until the next answer
            logger.warning("Model key note could not be ended (%s).", type(error).__name__)

    key_states.set_check_receiver(lambda target: on_loop(check(target, sessions)), answered=lambda key: on_loop(end_note(key)))


def _sessions() -> Any:
    from deerflow.persistence.engine import get_session_factory

    return get_session_factory()


def unregister() -> None:
    key_states.reset_check_receiver()
