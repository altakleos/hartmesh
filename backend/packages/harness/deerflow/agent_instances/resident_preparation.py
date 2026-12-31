"""Opt-in preparation; physical effects remain owned through cancellation."""

import asyncio
import logging
import time
from contextlib import ExitStack
from uuid import uuid4

from deerflow.agent_instances import upgrade_move
from deerflow.agent_instances.contract import AgentDenied, Refusal, ResidentFilesBusy, ResidentFilesFull, ResidentStartFailed, ResidentStartingElsewhere
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.runtime.turn_phases import TurnPhase, phase_span
from deerflow.sandbox.acquisition_stop import acquisition_stopped
from deerflow.spaces.attachments import AttachmentPending, ResourceMount, RetainedAttachment
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.provision import SPACE_MIN_FREE_BYTES, SPACE_MIN_FREE_INODES
from deerflow.spaces.service import SpaceOperationPending
from deerflow.utils.file_io import await_drained, run_file_io

logger = logging.getLogger(__name__)
RESUME_RETRIES = 3
RESUME_RETRY_SECONDS = 2


async def _check_hold(execution):
    from deerflow.agent_instances.contract import ExecutionUnavailable

    probe = getattr(execution.authority.instances, "operator_hold", None)
    if probe is not None and await run_file_io(probe):
        raise ExecutionUnavailable("operator-hold")


async def _check_order(execution, environment, residents, session=None):
    if environment.run_record is not None:
        await residents.run_manager.check_operator_stop(environment.run_record, execution.instance.id, session=session)
    await _check_hold(execution)


async def _validate(execution, environment):
    try:
        if environment.run_record is not None and execution.work is None:
            await execution.validate(environment)
        else:
            # Task readiness is recorded after preparation.
            await execution.authority.validate(execution)
    except SpaceOperationPending as exc:
        raise ResidentFilesBusy(execution.instance.name, cause=exc.cause) from exc
    except BackingUnavailable as exc:
        raise ResidentStartFailed(execution.instance.name) from exc


async def require_moved(files, instance):
    """Refuse a run while the Home's earlier files wait to be moved: nothing may write to it meanwhile."""
    try:
        await upgrade_move.require_moved(files, instance)
    except Refusal:
        raise
    except Exception as exc:
        raise ResidentStartFailed(instance.name) from exc


def home_is_full(quota):
    return quota["available_bytes"] < SPACE_MIN_FREE_BYTES or quota["available_inodes"] < SPACE_MIN_FREE_INODES


async def require_free_room(files, instance, reader_id=None):
    """Refuse a run whose Home is too full to work in, warm workspace or not.

    The refusal says what frees room in the form for *reader_id*, the person the run answers.
    """
    await require_moved(files, instance)
    try:
        quota = await files.quota(actor=instance.principal, space_id=instance.home_id)
    except (AgentDenied, Refusal):
        raise
    except SpaceOperationPending as exc:
        raise ResidentFilesBusy(instance.name, cause=exc.cause) from exc
    except Exception as exc:
        raise ResidentStartFailed(instance.name) from exc
    if home_is_full(quota):
        from deerflow.agent_instances.areas import files_full

        raise await files_full(getattr(getattr(files, "registry", None), "_sf", None), instance, reader_id, ResidentFilesFull(instance.name))


async def _retained(execution, residents, mounts, attached):
    facts = await mounts.retained_attachment(attached.id)
    if (
        not isinstance(facts, RetainedAttachment)
        or facts.id != attached.id
        or facts.actor != execution.instance.principal
        or facts.host_id != mounts.provider.host_id
        or facts.resources != (ResourceMount(execution.instance.home_id, execution.home_generation, "home", True),)
        or (getattr(attached, "container_id", None) is not None and facts.container_id != attached.container_id)
    ):
        raise AttachmentPending("Preparation does not match its detached immutable facts")
    return facts


async def _require_usable(residents, mounts, attached, facts):
    merged = residents.retained.get(attached.id)
    if facts.phase != "active" or merged is None or merged.phase != "active" or merged.container_id != attached.container_id:
        await mounts.contain_host(attached.id, "start-failed")
        raise AttachmentPending("The returned attachment is no longer confirmed active")


async def _claim_existing(execution, residents, mounts, attached, *, attempt_id=None, require_active=True):
    if not residents._restoration_started:
        residents.claimed(execution.instance, attached.id, attempt_id=attempt_id)
        return
    facts = await _retained(execution, residents, mounts, attached)
    residents.retain(facts)
    if require_active:
        await _require_usable(residents, mounts, attached, facts)
    if facts.phase == "active":
        residents.associate(execution.instance, residents.retained[facts.id], generation=execution.home_generation, attempt_id=attempt_id)


async def _transfer_preparation(execution, residents, mounts, preparation, attached, *, attempt_id=None, require_active=False):
    if not residents._restoration_started:
        return residents.preparation_claimed(execution.instance, preparation, attached.id, attempt_id=attempt_id)
    facts = await _retained(execution, residents, mounts, attached)
    transferred = residents.preparation_retained(execution.instance, preparation, facts, attempt_id=attempt_id)
    if transferred and require_active:
        await _require_usable(residents, mounts, attached, facts)
    return transferred


async def _resume(execution, residents, mounts, resources, run_id):
    from deerflow.spaces.docker import ResidentShellCapacityUnknown

    instance = execution.instance
    for retry in range(RESUME_RETRIES + 1):
        await _check_hold(execution)
        if acquisition_stopped():
            raise asyncio.CancelledError
        try:
            # resume's filesystem offload is not itself shielded. The entire
            # preparation is owned, and this boundary also drains inner cancel.
            return await await_drained(mounts.resume(actor=instance.principal, resources=resources))
        except AttachmentPending as exc:
            if isinstance(exc.__cause__, ResidentShellCapacityUnknown):
                raise ResidentStartFailed(instance.name) from exc
            state = await mounts.unfenced(instance.home_id, actor=instance.principal, resources=resources, host_id=mounts.provider.host_id)
            if state is None:
                return None
            await _claim_existing(execution, residents, mounts, state, require_active=False)
            physical = await mounts.container_state(state.id) if state.container_id is not None else "unknown"
            if physical == "gone" and await mounts.container_state(state.id) == "gone":
                if await mounts.contain_host(state.id, "container-absent"):
                    return None
                raise ResidentStartFailed(instance.name)
            if retry < RESUME_RETRIES:
                await asyncio.sleep(RESUME_RETRY_SECONDS)
                continue
            if state.container_id is None:
                raise ResidentStartingElsewhere(instance.name)
            if state.phase in {"pending", "fence_pending"} or (state.phase == "active" and physical == "running"):
                # A failed resume can require replacement, but another worker
                # may still own this sandbox. Reconciliation retries when idle.
                if residents.entry(instance).users - {run_id} or residents._has_reservation(instance.home_id):
                    raise ResidentStartFailed(instance.name)
                if await mounts.contain_host(state.id, "container-absent"):
                    return None
            raise ResidentStartFailed(instance.name)


async def _recover_claim(execution, environment, residents, mounts, resources, claim, *, returned=None):
    """Only exact correlation authorizes cleanup of an invoked preparation."""
    instance = execution.instance
    try:
        state = await mounts.inspect_preparation(actor=instance.principal, incarnation=claim.incarnation, resources=resources, host_id=claim.host_id)
        if state is None:
            if returned is not None:
                raise AttachmentPending("Returned native attachment cannot be forgotten from a missing metadata read")
            # No SQL intent is insufficient if the qualified host disappeared.
            await await_drained(run_file_io(mounts.provider._same_host))
            residents.preparation_absent(instance.home_id, claim)
            return
        if returned is not None and (state.id != returned.id or (getattr(state, "container_id", None) is not None and state.container_id != returned.container_id)):
            raise AttachmentPending("Preparation recovery changed its returned immutable identity")
        if residents._restoration_started and state.phase == "fenced":
            confirmed = await mounts.confirm_fenced_preparation(
                actor=instance.principal,
                incarnation=claim.incarnation,
                resources=resources,
                host_id=claim.host_id,
                attachment_id=state.id,
                container_id=state.container_id,
            )
            if confirmed:
                try:
                    await mounts.contain_host(state.id, "start-failed")
                finally:
                    residents.preparation_absent(instance.home_id, claim)
            return
        if await _transfer_preparation(execution, residents, mounts, claim, state, attempt_id=getattr(execution.work, "attempt_id", None)):
            environment.attachment_id = state.id
            await mounts.contain_host(state.id, "start-failed")
    except Exception:
        logger.warning("Preparation outcome remains retained for Home %s", instance.home_id, exc_info=True)


async def _refresh_closed(execution, residents, mounts):
    """Observe an external closure without deriving absence from a missing row."""
    entry = residents.entry(execution.instance)
    if not residents._restoration_started or not residents.restoration_complete or residents._closing or entry.reconciling or entry.attachment_id is None or entry.preparation is not None:
        return
    claim = residents.retained.get(entry.attachment_id)
    if (
        claim is None
        or claim.actor != execution.instance.principal
        or claim.host_id != mounts.provider.host_id
        or claim.resources != (ResourceMount(execution.instance.home_id, execution.home_generation, "home", True),)
        or claim.container_id is None
    ):
        raise AttachmentPending("The previous resident lost its exact retained correlation")
    if await mounts.retained_attachment(claim.id) is not None:
        return
    # A standalone operator cannot notify this process. Historical SQL alone
    # cannot release the charge: canonical host containment must finish the
    # retained original graph and notify with its stored closure reason.
    state = await mounts.inspect_preparation(actor=claim.actor, incarnation=claim.incarnation, resources=claim.resources, host_id=claim.host_id)
    if state is None or (state.id, state.phase, state.host_id, state.container_id) != (claim.id, "fenced", claim.host_id, claim.container_id):
        raise AttachmentPending("The previous resident's exact closure is unconfirmed")

    async def observed_fenced(session, identities):
        row = await session.get(SpaceAttachmentRow, claim.id)
        if (
            identities != ((claim.id, claim.container_id),)
            or row is None
            or (row.id, row.incarnation, row.actor_kind, row.actor_id, row.host_id, row.container_id, row.phase) != (claim.id, claim.incarnation, claim.actor.kind, claim.actor.subject_id, claim.host_id, claim.container_id, "fenced")
            or mounts._closure_reason(row, None) is None
        ):
            raise AttachmentPending("The previous resident changed before observing its closure")
        scope = await mounts._mount_scope(session, (claim.id,))
        if scope[claim.id] != {(resource.space_id, resource.generation, resource.alias, resource.writable) for resource in claim.resources}:
            raise AttachmentPending("The previous resident's closed mount scope changed")

    if not await mounts.contain_host(claim.id, "container-absent", admission=observed_fenced) or entry.attachment_id is not None:
        raise AttachmentPending("The previous resident's closure was not observed")


async def _attachment(execution, environment, residents, mounts, run_id, startup=None):
    instance = execution.instance
    entry = residents.entry(instance)
    resources = [ResourceMount(instance.home_id, execution.home_generation, "home", writable=True)]

    async def preflight():
        try:
            await _validate(execution, environment)
        except AttachmentPending:
            # resume inspects that same durable intent and decides its outcome.
            pass
        # A workspace that an older release left open is not used again either.
        await require_moved(execution.authority.instances.files, instance)
        try:
            if environment.network_answer is not None:
                from deerflow.agent_instances.network_answers import require_original

                original = await require_original(execution, environment.network_answer.sandbox_id)
                await require_free_room(execution.authority.instances.files, instance, execution.requester.subject_id)
                await _check_hold(execution)
                if acquisition_stopped():
                    raise asyncio.CancelledError
                residents.claim_use(instance, run_id)
                try:
                    attached = await await_drained(mounts.resume(actor=instance.principal, resources=resources, incarnation=original.incarnation))
                except AttachmentPending:
                    await require_original(execution, original.id)
                    raise
                if attached is None or (attached.id, attached.container_id) != (original.id, original.container_id):
                    await require_original(execution, original.id)
                    raise AttachmentPending("The original relay is unavailable")
                environment.attachment_id = attached.id
                await _claim_existing(execution, residents, mounts, attached)
                return attached
            await _refresh_closed(execution, residents, mounts)
            if entry.preparation is not None:
                raise ResidentStartingElsewhere(instance.name)
        except (AgentDenied, Refusal):
            raise
        except Exception as exc:
            raise ResidentStartFailed(instance.name) from exc

    if environment.network_answer is not None:
        async with entry.lock:
            return await preflight()

    deadline = time.monotonic() + residents.provider.sandbox_capacity_wait_timeout()
    await residents.wait_for_use(instance, run_id, attempt_id=getattr(execution.work, "attempt_id", None), deadline=deadline, validate=preflight)
    try:
        await residents.take_slot(instance, wait=True, deadline=deadline)
    except (AgentDenied, Refusal):
        raise
    except Exception as exc:
        raise ResidentStartFailed(instance.name) from exc
    async with entry.lock:
        try:
            if acquisition_stopped():
                raise asyncio.CancelledError
            residents.require_eligible(instance)
            if entry.preparation is not None:
                raise ResidentStartingElsewhere(instance.name)
            pending = False
            try:
                await _validate(execution, environment)
            except AttachmentPending:
                # Resume resolves an existing intent before any new creation.
                pending = True
            await require_free_room(execution.authority.instances.files, instance, execution.requester.subject_id)
            attached = await _resume(execution, residents, mounts, resources, run_id)
            if attached is None and entry.attachment_id is not None:
                await _refresh_closed(execution, residents, mounts)
                if entry.attachment_id is not None:
                    raise AttachmentPending("The previous resident is not confirmed closed")
            if pending and attached is None:
                await _validate(execution, environment)
        except (AgentDenied, Refusal):
            raise
        except SpaceOperationPending as exc:
            raise ResidentFilesBusy(instance.name, cause=exc.cause) from exc
        except Exception as exc:
            raise ResidentStartFailed(instance.name) from exc
        if attached is not None:
            environment.attachment_id = attached.id
            try:
                await _claim_existing(execution, residents, mounts, attached, attempt_id=getattr(execution.work, "attempt_id", None))
            except BaseException as exc:
                environment.recycle_required = True
                if isinstance(exc, (asyncio.CancelledError, AgentDenied, Refusal)):
                    raise
                raise ResidentStartFailed(instance.name) from exc
            return attached
        await _check_hold(execution)
        if acquisition_stopped():
            raise asyncio.CancelledError
        claim = residents.preparing(instance, incarnation=uuid4().hex, generation=execution.home_generation, host_id=mounts.provider.host_id)
        returned = None

        async def admission(session):
            await _check_order(execution, environment, residents, session)

        try:
            if startup is not None:
                startup.enter_context(entry.announce_start(residents.max_runs_per_synth_sandbox))
            with phase_span(TurnPhase.SANDBOX_CREATE):
                attached = await await_drained(mounts.attach(actor=instance.principal, incarnation=claim.incarnation, resources=resources, admission=admission))
            returned = attached
            environment.attachment_id = attached.id
            if not await _transfer_preparation(execution, residents, mounts, claim, attached, attempt_id=getattr(execution.work, "attempt_id", None), require_active=True):
                raise RuntimeError("The exact preparation claim changed")
            return attached
        except BaseException as exc:
            environment.recycle_required = True
            await await_drained(_recover_claim(execution, environment, residents, mounts, resources, claim, returned=returned))
            if isinstance(exc, (asyncio.CancelledError, AgentDenied, Refusal)):
                raise
            if isinstance(exc, SpaceOperationPending):
                raise ResidentFilesBusy(instance.name, cause=exc.cause) from exc
            raise ResidentStartFailed(instance.name) from exc


async def prepare_resident(execution, environment, residents, *, baseline_provider, app_config, run_id):
    from deerflow.agent_instances.public_skills import capture_public_skills
    from deerflow.config.app_config import get_app_config

    try:
        app_config = app_config or await await_drained(run_file_io(get_app_config))
        capture = await await_drained(run_file_io(capture_public_skills, execution.definition, app_config))
    except (AgentDenied, Refusal):
        raise
    except Exception as exc:
        raise ResidentStartFailed(execution.instance.name) from exc
    return await acquire_resident(execution, environment, residents, baseline_provider=baseline_provider, app_config=app_config, capture=capture, run_id=run_id, eager=True)


async def acquire_resident(execution, environment, residents, *, baseline_provider, app_config, capture, run_id, eager=False):
    """One drained acquisition on the authority loop. Only publish a successful tool attempt."""
    from deerflow.agent_instances import runtime

    attempt = environment if eager else runtime.ExecutionEnvironment(execution, run_record=environment.run_record, synth_start=getattr(environment, "synth_start", None))
    try:
        client = await _acquire(execution, attempt, residents, baseline_provider, app_config, capture, run_id)
    except BaseException:
        try:
            # A failed tool attempt is discarded. Record any remaining cleanup
            # obligation against its exact attachment before allowing a retry.
            if not eager and attempt.recycle_required and attempt.attachment_id is not None and residents.entry(execution.instance).recycle_reason != "start-failed":
                await await_drained(residents.request_recycle(execution.instance.id, execution.instance.home_id, attempt.attachment_id, "start-failed", exclude_run_id=run_id))
        finally:
            residents.release_use(execution.instance.home_id, run_id)
        raise
    environment.attachment_id = attempt.attachment_id
    return client


async def _acquire(execution, environment, residents, baseline_provider, app_config, capture, run_id):
    from deerflow.agent_instances import runtime

    try:
        provider, mounts = await runtime.qualified_attachments(execution.authority.instances.files, baseline_provider=baseline_provider)
    except (AgentDenied, Refusal):
        raise
    except Exception as exc:
        raise ResidentStartFailed(execution.instance.name) from exc
    if residents.provider is not provider or residents.attachments is not mounts:
        raise ResidentStartFailed(execution.instance.name)
    entry = residents.entry(execution.instance)
    with ExitStack() as startup:
        startup.enter_context(entry.watch_start(run_id, getattr(environment, "synth_start", None), residents.max_runs_per_synth_sandbox, reservations=residents.reservations, attempt_id=getattr(execution.work, "attempt_id", None)))
        attached = await _attachment(execution, environment, residents, mounts, run_id, startup)
        return await _open_client(execution, environment, residents, provider, attached, capture, app_config, run_id, startup)


async def _open_client(execution, environment, residents, provider, attached, capture, app_config, run_id, startup):
    from deerflow.agent_instances import runtime

    async def check_order():
        await _check_order(execution, environment, residents)

    try:
        await check_order()
        client = await runtime._prepare_client(execution, provider, attached, capture, app_config, validate=False, on_ready=startup.close, check_order=check_order)
        environment.provider = client
    except runtime.RunSetupFailed as exc:
        raise ResidentStartFailed(execution.instance.name) from exc
    except BaseException as exc:
        startup.close()
        environment.recycle_required = True
        await await_drained(residents.request_recycle(execution.instance.id, execution.instance.home_id, attached.id, "start-failed", exclude_run_id=run_id))
        if isinstance(exc, (asyncio.CancelledError, Refusal)):
            raise
        raise ResidentStartFailed(execution.instance.name) from exc
    try:
        await _validate(execution, environment)
    except BaseException as exc:
        try:
            await await_drained(run_file_io(client.close))
        except (Exception, asyncio.CancelledError):
            environment.recycle_required = True
            logger.warning("Client closure after denied preparation remains uncertain", exc_info=True)
        if isinstance(exc, AttachmentPending):
            raise ResidentStartFailed(execution.instance.name) from exc
        raise
    return client
