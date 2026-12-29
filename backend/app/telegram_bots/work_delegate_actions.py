"""Explicit stored-draft delegation and exact no-due recovery, without launching."""

import hashlib
from datetime import datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import and_, select

from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused, require
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.task_relations import owns_the_synth
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.work import AgentWorkEventRow
from deerflow.persistence.channel_connections.model import ChannelConversationRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramBotLinkRow, TelegramCallbackRow, TelegramOutboxRow
from deerflow.persistence.thread_meta.beginning import OLD, beginning_of
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

# "work-off", "grant-required" and "not-visible" are in what earlier releases saved.
RETRY_REASONS = frozenset({"agent-not-active", "work-off", "lifecycle-pending", "denied", "unavailable", "grant-required", "not-visible", "storage-busy"})
DELEGATION_RECEIPT_FIELDS = ("id", "instance_id", "creator_id", "objective", "success_criteria", "due_at", "revision", "assignment_revision")


def no_due_id(identity):
    return hashlib.sha256((identity + ":no-due").encode()).hexdigest()[:32]


def delegation_children(act):
    """Delegation retries and the separately authorized activation are distinct."""
    from collections.abc import Mapping

    value = act.continuation.get("activation_continuation") if isinstance(act.continuation, Mapping) else None
    children = tuple(act.operation_ids)
    if isinstance(value, Mapping) and value.get("child_id") in children:
        from app.telegram_bots.work_continuation_state import continuation_state

        state = continuation_state(act)
        if state["child_body"] is None or children.count(state["child_id"]) != 1:
            raise ValueError("invalid-delegate-children")
        children = tuple(identity for identity in children if identity != state["child_id"])
    return children


def private_draft(act):
    """Closed private drafts never become executable service operations."""
    from collections.abc import Mapping

    return (
        act.attempts == 0
        and act.first_attempt_at is None
        and isinstance(act.body, Mapping)
        and "operation_id" not in act.body
        and set(act.body) - {"criteria_origin"}
        in (
            {"version", "draft", "original", "source", "due_note", "origin"},
            {"version", "request", "source", "origin"},
        )
    )


def delegate_source(act):
    from app.telegram_bots.work_actions import thaw

    value = thaw(act.continuation)
    if type(value) is not dict or set(value) - {"delegate_origin", "activation_continuation"} != {"version", "delegate_source"} or type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("invalid-delegate-source")
    source = value["delegate_source"]
    if (
        type(source) is not dict
        or set(source) - {"origin_kind"} != {"draft_id", "draft_signature", "authorized_at", "start", "due_text", "parent_id"}
        or source.get("origin_kind", "legacy") not in {"internal", "callback", "legacy"}
        or source.get("origin_kind") == "internal"
        and "delegate_origin" in value
        or type(source["start"]) is not bool
        or type(source["draft_id"]) is not str
        or len(source["draft_id"]) != 32
        or type(source["draft_signature"]) is not str
        or len(source["draft_signature"]) != 64
        or source["due_text"] is not None
        and (type(source["due_text"]) is not str or not 1 <= len(source["due_text"]) <= 120)
        or source["parent_id"] is not None
        and (type(source["parent_id"]) is not str or len(source["parent_id"]) != 32)
        or type(source["authorized_at"]) is not str
        or datetime.fromisoformat(source["authorized_at"]).utcoffset() is None
    ):
        raise ValueError("invalid-delegate-source")
    return {**source, "origin_kind": source.get("origin_kind", "legacy")}


def draft_body_signature(link, row):
    from app.telegram_bots.assignment_drafts import draft_scope
    from app.telegram_bots.work_actions import thaw
    from app.telegram_bots.work_result_identity import digest

    return digest([row.id, draft_scope(link), thaw(row.body)])


def qualify_delegate_receipt(act, event, result):
    """Qualify a canonical created-Work receipt independently of journal phase."""
    from app.telegram_bots.work_actions import same_body, thaw

    receipt = thaw(result)
    try:
        if (
            type(receipt) is not dict
            or event is None
            or (event.instance_id, event.operation_id, event.work_id, event.action, event.actor_kind, event.actor_id) != (act.instance_id, act.id, receipt["id"], "delegate", "human", act.owner_user_id)
            or not same_body(event.request, act.body)
            or type(event.result) is not dict
            or any(not same_body(event.result.get(key), receipt.get(key)) for key in DELEGATION_RECEIPT_FIELDS)
            or (receipt["instance_id"], receipt["creator_id"]) != (act.instance_id, act.owner_user_id)
        ):
            raise ValueError()
    except (KeyError, TypeError, AttributeError):
        raise ValueError("invalid-delegate-receipt") from None
    return receipt


def require_delegate_scope(link, act):
    from app.telegram_bots.assignment_drafts import draft_scope

    if link is None or any(getattr(act, key) != value for key, value in draft_scope(link).items()):
        raise AgentDenied("The saved delegation binding is no longer current", reason="not-visible")


def no_due_body(parent):
    from app.telegram_bots.work_actions import thaw

    source = delegate_source(parent)
    body = thaw(parent.body)
    if source["parent_id"] is not None or "due_at" not in body or body["due_at"] is None or set(body) != {"operation_id", "objective", "success_criteria", "due_at"}:
        raise ValueError("invalid-no-due-parent")
    return DelegateWork(operation_id=no_due_id(parent.id), objective=body["objective"], success_criteria=body["success_criteria"] + ("\n\n" + source["due_text"] if source["due_text"] else ""))


def qualify_no_due(parent, child):
    from app.telegram_bots.work_actions import _ACT_SCOPE, same_body

    expected = no_due_body(parent)
    first, second = delegate_source(parent), delegate_source(child)
    if (
        list(delegation_children(parent)) != [child.id]
        or child.operation_ids
        or any(getattr(parent, key) != getattr(child, key) for key in _ACT_SCOPE)
        or child.id != expected.operation_id
        or not same_body(child.body, expected.model_dump(mode="json", exclude_unset=True))
        or second != {**first, "parent_id": parent.id, "start": False}
    ):
        raise ValueError("invalid-no-due-child")


class DelegateActionMethods:
    async def reconcile_delegation(self, act_id, *, admission):
        """Receipt-only settlement under the caller's exact borrowed-writer custody."""

        async def perform():
            async with self._work_serial(act_id):
                act = await self._work_record(act_id)
                if act.kind != "delegate" or private_draft(act) or delegate_source(act)["parent_id"] is not None:
                    raise ValueError("unsupported-work-act")
                receipt = await self.receipt_for(act)
                if receipt is None or act.state == "done" and not delegation_children(act):
                    return act
                return await self._finish_delegate(act, receipt, admission=admission)

        return await await_drained(perform())

    async def cancel_delegation(self, act_id, *, admission=None):
        """Fence the original save and its child without waiting for provider I/O."""

        async def perform():
            from app.telegram_bots.acts import _snapshot
            from app.telegram_bots.work_actions import _ACT_SCOPE, _SCOPE, same_body

            captured = await self._work_record(act_id)
            if captured.kind != "delegate" or private_draft(captured) or delegate_source(captured)["parent_id"] is not None:
                raise ValueError("unsupported-work-act")
            link = await self.links.get(captured.link_id)
            require_delegate_scope(link, captured)
            await self._work_link(link)
            owner = await self.authority.prepare_live_owner(captured.owner_user_id)
            async with self.outbox._writer(link.id) as (writer, binding):
                if binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE) or binding.state != "connected" or binding.health != "ok":
                    raise AgentDenied("The bot binding changed", reason="not-visible")
                saved = await writer.get(TelegramActRow, captured.id, with_for_update=True, populate_existing=True)
                if saved is None or any(getattr(saved, key) != getattr(captured, key) for key in _ACT_SCOPE) or not same_body(saved.body, captured.body):
                    raise ValueError("act-source-conflict")
                if admission is not None:
                    await admission(writer, None)
                members = [saved]
                if delegation_children(saved):
                    child = await writer.get(TelegramActRow, delegation_children(saved)[0], with_for_update=True, populate_existing=True)
                    if child is None:
                        raise ValueError("missing-delegate-child")
                    qualify_no_due(_snapshot(saved), _snapshot(child))
                    members.append(child)
                for member in members:
                    if member.cancel_requested_at is None:
                        member.cancel_requested_at = member.updated_at = self.outbox.clock()
                        if member.state != "done":
                            member.state, member.reason = ("refused", "cancelled") if member.attempts == 0 else ("uncertain", "cancel-unconfirmed")
                await writer.flush()
                result = _snapshot(saved)
                await owner(result.owner_user_id, writer)
                if admission is not None:
                    await admission(writer, result)
            try:
                receipt = await self.receipt_for(result)
            except Exception:
                return result
            return await self._finish_delegate(result, receipt) if receipt is not None else result

        return await await_drained(perform())

    async def stage_delegate(self, link, draft_act_id, *, operation_id, start=False, admission=None):
        async def perform():
            async with self._work_serial(operation_id):
                return await self._stage_delegate(link, draft_act_id, operation_id=operation_id, start=start, admission=admission)

        return await await_drained(perform())

    async def delegate(self, link, draft_act_id, *, operation_id, start=False):
        async def perform():
            async with self._work_serial(operation_id):
                act = await self._stage_delegate(link, draft_act_id, operation_id=operation_id, start=start)
                return await self._attempt_delegate(act, explicit=True)

        return await await_drained(perform())

    async def _stage_delegate(self, link, draft_act_id, *, operation_id, start, admission=None):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.assignment_drafts import AssignmentDrafts, snapshot_draft
        from app.telegram_bots.work_actions import request_for
        from app.telegram_bots.work_authority import prepare_work_owner

        if type(start) is not bool:
            raise ValueError("invalid-delegate-mode")
        await self._work_link(link, kind="delegate", writable=True)
        async with self.session_factory() as reader:
            saved = await reader.get(TelegramActRow, operation_id)
            if saved is not None:
                act = _snapshot(saved)
                source = delegate_source(act)
                if (source["draft_id"], source["start"], source["parent_id"]) != (draft_act_id, start, None) or act.kind != "delegate" or act.link_id != link.id:
                    raise ValueError("act-source-conflict")
                request_for("delegate", act.body, identity=operation_id)
                from app.telegram_bots.assignment_drafts import draft_scope

                if any(getattr(act, key) != value for key, value in draft_scope(link).items()):
                    raise ValueError("act-source-conflict")
                return act
        drafts = AssignmentDrafts(self)
        shown = await drafts.get(link, draft_act_id)
        values = dict(operation_id=operation_id, objective=shown.draft.objective, success_criteria=shown.draft.success_criteria)
        if shown.draft.due_at is not None:
            values["due_at"] = shown.draft.due_at
        body = DelegateWork(**values)
        owner = await prepare_work_owner(self.authority, link.owner_user_id)
        async with self.outbox._writer(link.id) as (writer, _binding):
            if admission is not None:
                await admission(writer, None)
            root = await writer.get(TelegramActRow, draft_act_id, with_for_update=True, populate_existing=True)
            fresh = snapshot_draft(link, root)
            drafts._age(fresh)
            if fresh.signature != shown.signature:
                raise ValueError("draft-source-conflict")
            if root.operation_ids:
                raise ValueError("draft-already-admitted")
            from app.telegram_bots.assignment_lineage import require_fresh_draft

            await require_fresh_draft(writer, link, draft_act_id, internal=admission is None)
            await self._stage_work_act(link, kind="delegate", request_id=None, work_id=None, request=body, owner=owner, session=writer)
            saved = await writer.get(TelegramActRow, operation_id, populate_existing=True)
            saved.continuation = {
                "version": 1,
                "delegate_source": {
                    "draft_id": root.id,
                    "draft_signature": draft_body_signature(link, root),
                    "authorized_at": self.outbox.clock().isoformat(),
                    "start": start,
                    "due_text": shown.original.due_text,
                    "parent_id": None,
                    "origin_kind": "internal",
                },
            }
            if start:
                saved.continuation = {
                    **saved.continuation,
                    "activation_continuation": {
                        "version": 1,
                        "phase": "awaiting_primary",
                        "authorized_at": saved.continuation["delegate_source"]["authorized_at"],
                        "child_id": hashlib.sha256((saved.id + ":activate").encode()).hexdigest()[:32],
                        "work_id": None,
                        "assignment_revision": None,
                        "child_body": None,
                    },
                }
            root.operation_ids = [saved.id]
            await writer.flush()
            act = _snapshot(saved)
            if admission is not None:
                await admission(writer, act)
            return _snapshot(saved)

    async def _delegate_receipt(self, act):
        from app.telegram_bots.work_actions import request_for

        if private_draft(act):
            return None
        delegate_source(act)
        actor = PrincipalRef("human", act.owner_user_id)
        body = request_for("delegate", act.body, identity=act.id)
        async with self.session_factory() as reader:
            parent, _view = await self.work._parent(reader, actor, act.instance_id)
            receipt = await self.work._receipt(reader, actor, parent, body, None)
        if receipt is not None:
            return receipt
        if delegation_children(act):
            child = await self._work_record(delegation_children(act)[0])
            qualify_no_due(act, child)
            receipt = await self._delegate_receipt(child)
            if receipt is not None:
                return {"delegate_child_id": child.id, "receipt": receipt}
        return None

    async def _finish_delegate(self, act, result, *, admission=None):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.work_actions import _ACT_SCOPE, same_body, thaw

        async with self.outbox._writer(act.link_id) as (writer, _binding):
            saved = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
            if saved is None or any(getattr(saved, key) != getattr(act, key) for key in _ACT_SCOPE) or not same_body(saved.body, act.body):
                raise ValueError("act-source-conflict")
            was_done = saved.state == "done"
            if was_done and not delegation_children(saved) or not was_done and saved.attempts != act.attempts:
                return _snapshot(saved)
            if admission is not None:
                await admission(writer, None)
            source = delegate_source(_snapshot(saved))
            if delegation_children(saved):
                if type(result) is not dict or set(result) != {"delegate_child_id", "receipt"} or list(delegation_children(saved)) != [result["delegate_child_id"]]:
                    raise ValueError("invalid-delegate-child-receipt")
                child = await writer.get(TelegramActRow, result["delegate_child_id"], with_for_update=True, populate_existing=True)
                if child is None:
                    raise ValueError("missing-delegate-child")
                qualify_no_due(_snapshot(saved), _snapshot(child))
                event = await writer.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.instance_id == saved.instance_id, AgentWorkEventRow.operation_id == child.id))
                known = qualify_delegate_receipt(_snapshot(child), event, result["receipt"])
                if child.state != "done" or not same_body(child.result, known):
                    child.state, child.reason, child.result, child.updated_at = "done", None, known, self.outbox.clock()
            saved.state, saved.reason, saved.result, saved.updated_at = "done", None, thaw(result), self.outbox.clock()
            if not was_done and source["start"] and source["parent_id"] is None:
                record = result.get("receipt", result)
                if record.get("instance_id") != act.instance_id or record.get("creator_id") != act.owner_user_id or type(record.get("assignment_revision")) is not int:
                    raise ValueError("invalid-delegate-receipt")
                saved.continuation = {
                    **thaw(saved.continuation),
                    "activation_continuation": {
                        "version": 1,
                        "phase": "cancelled" if saved.cancel_requested_at is not None else "ready",
                        "authorized_at": source["authorized_at"],
                        "child_id": hashlib.sha256((saved.id + ":activate").encode()).hexdigest()[:32],
                        "work_id": record["id"],
                        "assignment_revision": record["assignment_revision"],
                        "child_body": None,
                    },
                }
            await writer.flush()
            completed = _snapshot(saved)
            if admission is not None:
                await admission(writer, completed)
            return completed

    async def _stage_no_due(self, act):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.work_actions import _ACT_SCOPE, same_body

        body = no_due_body(act)
        link = await self.links.get(act.link_id)
        require_delegate_scope(link, act)
        owner = await self.authority.prepare_live_owner(act.owner_user_id)
        async with self.outbox._writer(act.link_id) as (writer, binding):
            from app.telegram_bots.work_actions import _SCOPE

            if binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE):
                raise AgentDenied("The delegation binding changed", reason="not-visible")
            parent = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
            if parent is None or parent.attempts != act.attempts or any(getattr(parent, key) != getattr(act, key) for key in _ACT_SCOPE) or not same_body(parent.body, act.body) or parent.cancel_requested_at is not None:
                return None
            if await writer.scalar(select(AgentWorkEventRow.id).where(AgentWorkEventRow.instance_id == act.instance_id, AgentWorkEventRow.operation_id == act.id)) is not None:
                return None
            if not parent.operation_ids:
                await self._stage_work_act(link, kind="delegate", request_id=None, work_id=None, request=body, owner=owner, session=writer)
                child = await writer.get(TelegramActRow, body.operation_id, populate_existing=True)
                child.continuation = {"version": 1, "delegate_source": {**delegate_source(act), "parent_id": act.id, "start": False}}
                if "delegate_origin" in act.continuation:
                    child.continuation = {**child.continuation, "delegate_origin": dict(act.continuation["delegate_origin"])}
                parent.operation_ids = [child.id]
                await writer.flush()
            child = await writer.get(TelegramActRow, body.operation_id, populate_existing=True)
            qualify_no_due(_snapshot(parent), _snapshot(child))
            return _snapshot(child)

    async def _attempt_delegate(self, act, *, explicit=False, attempt_current=lambda: True):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.work_actions import _ACT_SCOPE, request_for, same_body
        from app.telegram_bots.work_authority import prepare_work_owner

        if private_draft(act):
            return act
        now = self.outbox.clock()
        expired = act.first_attempt_at is not None and now - act.first_attempt_at >= timedelta(hours=1) or act.attempts >= self.outbox.config.acts.max_attempts
        if act.attempts or act.state == "done" or act.first_attempt_at is None:
            try:
                receipt = await self.receipt_for(act)
            except Exception:
                return await self._work_outcome(act, state="uncertain") if expired and not explicit and act.state != "done" else act
            if receipt is not None:
                return await self._finish_delegate(act, receipt)
        retry = explicit and act.state in {"refused", "conflict"} and act.reason in RETRY_REASONS
        if act.state == "done" or act.cancel_requested_at is not None or act.state in {"refused", "conflict"} and not retry:
            return act
        if delegate_source(act)["origin_kind"] == "legacy":
            # Older incomplete metadata may observe a canonical receipt, but
            # cannot supply new effect authority after an upgrade.
            return await self._work_outcome(act, state="uncertain")
        if delegation_children(act):
            try:
                child = await self._work_record(delegation_children(act)[0])
                qualify_no_due(act, child)
            except (ValueError, KeyError, TypeError):
                return await self._work_outcome(act, state="uncertain", reason="invalid")
            if retry:
                async with self.outbox._writer(act.link_id) as (writer, _binding):
                    saved = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
                    if (
                        saved is None
                        or saved.state != act.state
                        or saved.reason != act.reason
                        or saved.attempts != act.attempts
                        or saved.cancel_requested_at is not None
                        or any(getattr(saved, key) != getattr(act, key) for key in _ACT_SCOPE)
                        or not same_body(saved.body, act.body)
                        or not same_body(saved.operation_ids, act.operation_ids)
                    ):
                        return _snapshot(saved) if saved is not None else act
                    saved.state, saved.reason, saved.updated_at = "pending", None, self.outbox.clock()
                    await writer.flush()
                    act = _snapshot(saved)
            async with self._work_serial(child.id):
                result = await self._attempt_delegate(child, explicit=explicit, attempt_current=attempt_current)
            if result.state == "done":
                return await self._finish_delegate(act, {"delegate_child_id": child.id, "receipt": result.result})
            if result.state in {"refused", "conflict", "uncertain"}:
                return await self._work_outcome(act, state=result.state, reason=result.reason, result={"delegate_child_id": child.id, "state": result.state, "reason": result.reason})
            return act
        if act.first_attempt_at is None or not explicit and (expired or act.state == "uncertain"):
            return await self._work_outcome(act, state="uncertain")
        try:
            link = await self.links.get(act.link_id)
            require_delegate_scope(link, act)
            await self._work_link(link, kind="delegate", writable=True)
            await require(act.owner_user_id, "agents:read", "agents:write")
            owner = await prepare_work_owner(self.authority, act.owner_user_id)
            if not attempt_current():
                return act
            async with self.outbox._writer(link.id) as (writer, binding):
                from app.telegram_bots.work_actions import _SCOPE

                if binding is None or any(getattr(binding, key) != getattr(link, key) for key in _SCOPE):
                    raise AgentDenied("The delegation binding changed", reason="not-visible")
                saved = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
                if (
                    saved is None
                    or saved.attempts != act.attempts
                    or saved.state == "done"
                    or saved.cancel_requested_at is not None
                    or saved.operation_ids
                    or any(getattr(saved, key) != getattr(act, key) for key in _ACT_SCOPE)
                    or not same_body(saved.body, act.body)
                ):
                    return _snapshot(saved) if saved else act
                if not attempt_current():
                    return _snapshot(saved)
                saved.state, saved.reason, saved.attempts, saved.updated_at = "pending", None, saved.attempts + 1, self.outbox.clock()
                await writer.flush()
                act = _snapshot(saved)
                await owner(act.owner_user_id, writer)
            admission = await prepare_delegate_admission(self, link, act, attempt_current=attempt_current)
            began = await chat_beginning(self, link, act)
            result = await self.work.delegate(
                actor=PrincipalRef("human", act.owner_user_id),
                instance_id=act.instance_id,
                request=request_for("delegate", act.body, identity=act.id),
                admission=admission,
                **({} if began is None else {"words_began": began}),
            )
        except (AgentDenied, Refusal) as exc:
            if exc.reason in {"not-owner", "ownerless"} and delegate_source(act)["parent_id"] is None and "due_at" in act.body:
                try:
                    receipt = await self.receipt_for(act)
                    if receipt is not None:
                        return await self._finish_delegate(act, receipt)
                    child = await self._stage_no_due(act)
                    if child is not None:
                        parent = await self._work_record(act.id)
                        return await self._attempt_delegate(parent, explicit=explicit, attempt_current=attempt_current)
                except ValidationError:
                    return await self._work_outcome(act, state="refused", reason="draft-too-long")
                except Exception:
                    return act
                return act
            return await self._work_outcome(act, state="refused", reason=exc.reason or "denied")
        except AgentConflict as exc:
            return await self._work_outcome(act, state="conflict", reason=exc.reason or "changed")
        except (AccessOff, CeilingRefused, ValueError):
            return await self._work_outcome(act, state="refused", reason="denied")
        except Exception:
            return await self._work_outcome(act, state="uncertain") if act.attempts >= self.outbox.config.acts.max_attempts else act
        return await self._finish_delegate(act, result)


async def chat_beginning(acts, link, act):
    """From when the words of a proposal count: the conversation of the chat that it was made in.

    None where the chat has none. A conversation made after the proposal is not
    that one, the chat having been started anew since: the words count as old.
    """
    from app.telegram_bots.instance_conversation import _chat

    async with acts.session_factory() as reader:
        root = await reader.get(TelegramActRow, delegate_source(act)["draft_id"])
        thread_id = await reader.scalar(select(ChannelConversationRow.thread_id).where(*_chat(link, root.body["origin"].get("message_thread_id"))))
        if thread_id is None:
            return None
        found = (await reader.execute(select(ThreadMetaRow.began_at, ThreadMetaRow.created_at).where(ThreadMetaRow.thread_id == thread_id))).one_or_none()
    if found is None or beginning_of(None, found.created_at) > beginning_of(None, root.created_at):
        return OLD
    return beginning_of(*found)


async def prepare_delegate_admission(acts, link, act, *, attempt_current):
    from app.telegram_bots.acts import _snapshot
    from app.telegram_bots.assignment_drafts import snapshot_draft
    from app.telegram_bots.attention_authority import prepare_attention

    source = delegate_source(act)
    async with acts.session_factory() as reader:
        root = await reader.get(TelegramActRow, source["draft_id"])
        snapshot_draft(link, root)
        if root.state != "draft" or draft_body_signature(link, root) != source["draft_signature"]:
            raise AuthorityUnavailable()
        original = _snapshot(root)
    prepared = await prepare_attention(acts, link)
    projection = DelegateProjection(link, act, original, attempt_current)

    async def admission(writer):
        acts._writer_required(writer)
        if not attempt_current():
            raise AuthorityUnavailable()
        await writer.scalar(select(TelegramBotLinkRow).where(TelegramBotLinkRow.id == link.id).with_for_update().execution_options(populate_existing=True))
        ids = [source["draft_id"], *([source["parent_id"]] if source["parent_id"] else []), act.id]
        for identity in ids:
            await writer.scalar(select(TelegramActRow).where(TelegramActRow.id == identity).with_for_update().execution_options(populate_existing=True))
        await prepared(session=writer, projection=projection)

    return admission


class DelegateProjection:
    def __init__(self, link, act, root, attempt_current):
        from app.telegram_bots.assignment_drafts import DraftProjection
        from app.telegram_bots.work_actions import same_body

        self.link, self.act, self.root, self.attempt_current = link, act, root, attempt_current
        self.draft = DraftProjection(link, root.body["origin"], saved=root)
        self.source = delegate_source(act)
        from app.telegram_bots.assignment_lineage import DelegateFamily

        self.family = DelegateFamily(root.id, self.source["parent_id"] or act.id)
        if act.stop_dispatch is not None:
            raise AuthorityUnavailable()
        if not same_body(self.source["due_text"], root.body["original"]["due_text"]):
            raise AuthorityUnavailable()
        witness = root.continuation
        if witness is not None:
            if not same_body(witness, {"version": 1, "assignment_admission": act.continuation.get("delegate_origin")}) or self.source["origin_kind"] != "callback":
                raise AuthorityUnavailable()
        elif self.source["origin_kind"] != "internal":
            raise AuthorityUnavailable()
        self.consent = None
        if self.source["origin_kind"] == "callback":
            from app.telegram_bots.assignment_consent import DelegationConsent

            self.consent = DelegationConsent(link, act)
        elif self.source["origin_kind"] != "internal":
            raise AuthorityUnavailable()

    def extend(self, query):
        result = self.draft.extend(query)
        self.column = len(result.column_descriptions)
        action, parent, event, callback, presentation = aliased(TelegramActRow), aliased(TelegramActRow), aliased(AgentWorkEventRow), aliased(TelegramCallbackRow), aliased(TelegramOutboxRow)
        result = (
            result.add_columns(action, parent, event, callback, presentation)
            .join(action, action.id == self.act.id)
            .outerjoin(parent, parent.id == self.source["parent_id"])
            .outerjoin(event, and_(event.instance_id == self.act.instance_id, event.operation_id == self.source["parent_id"]))
            .outerjoin(callback, callback.id == (self.source["parent_id"] or self.act.id))
            .outerjoin(presentation, and_(presentation.link_id == self.link.id, presentation.binding_generation == self.link.binding_generation, presentation.payload["assignment_intent"]["draft_id"].as_string() == self.root.id))
        )
        result = self.family.extend(result)
        return self.consent.extend(result) if self.consent is not None else result

    def check_with_permissions(self, rows, held):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.work_actions import _ACT_SCOPE, same_body

        self.draft.check_with_permissions(rows, held)
        saved, parent, event, callback, presentation = rows[0][self.column : self.column + 5]
        if (callback is not None or presentation is not None) and self.source["origin_kind"] != "callback":
            raise AuthorityUnavailable()
        if not self.attempt_current() or "agents:write" not in held:
            raise CeilingRefused()
        if (
            saved.state != "pending"
            or saved.attempts != self.act.attempts
            or saved.cancel_requested_at is not None
            or saved.operation_ids
            or any(getattr(saved, key) != getattr(self.act, key) for key in _ACT_SCOPE)
            or not same_body(saved.body, self.act.body)
            or not same_body(saved.continuation, self.act.continuation)
            or not same_body(saved.stop_dispatch, self.act.stop_dispatch)
            or list(self.root.operation_ids) != [self.source["parent_id"] or self.act.id]
        ):
            raise AuthorityUnavailable()
        if self.source["parent_id"] is not None:
            if parent is None or parent.state not in {"pending", "uncertain"} or parent.cancel_requested_at is not None or event is not None:
                raise AuthorityUnavailable()
            qualify_no_due(_snapshot(parent), _snapshot(saved))
        self.family.check(rows, parent if parent is not None else saved)
        if self.consent is not None:
            root = rows[0][self.draft.column + 2]
            self.consent.check(rows, root, _snapshot(parent) if parent is not None else _snapshot(saved), _snapshot(saved) if parent is not None else None)
        if "due_at" in saved.body and not owns_the_synth(rows[0][2]):
            raise AgentDenied("Only the owner sets a due date", reason="not-owner")
        if not self.attempt_current():
            raise AuthorityUnavailable()
