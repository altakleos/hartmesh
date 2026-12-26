"""Source-qualified complete Work request previews, without dispatch or mutation."""

from copy import deepcopy
from dataclasses import dataclass
from html import escape

from sqlalchemy import select

from app.telegram_bots.attention import AttentionReader
from app.telegram_bots.authority import AuthorityUnavailable
from app.telegram_bots.callbacks import canonical_keyboard
from app.telegram_bots.questions import answerable, may_decline
from app.telegram_bots.render import render, render_plain
from app.telegram_bots.split import split_html, visible_text
from app.telegram_bots.task_relations import name_shown
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.human_input import HumanInput
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained


@dataclass(frozen=True)
class WorkRequestRead:
    request: dict
    work: dict
    responses: tuple[dict, ...]
    seen: dict
    people: dict[str, str]
    protected: bool


@dataclass(frozen=True)
class WorkRequestPresentation:
    parts: tuple[dict, ...]
    keyboard: tuple[tuple[dict, ...], ...]


def seen_basis(record, request, responses):
    return dict(
        work_revision=record["revision"],
        assignment_revision=record["assignment_revision"],
        request_id=request["id"],
        revision=request["revision"],
        request_revision=request["request_revision"],
        response_ids=sorted(row["id"] for row in responses),
        outcome_id=record.get("outcome_id"),
        evidence_revision=(record.get("outcome") or {}).get("evidence_revision"),
        blocker_id=(record.get("blocker") or {}).get("id"),
        blocker_revision=(record.get("blocker") or {}).get("revision"),
    )


class WorkRequestReader(AttentionReader):
    composites = False

    async def read_request(self, link, request_id):
        return await await_drained(self._read_request(link, request_id))

    async def _read_request(self, link, request_id):
        from app.gateway.deps import bind_user_repo

        authority = await self._current(link)
        actor = PrincipalRef("human", link.owner_user_id)
        human = HumanInput(self.work)
        writable = "agents:write" in authority[0]
        request = await human.get(actor=actor, request_id=request_id, can_write=writable)
        if request["instance_id"] != link.agent_ref:
            raise AgentDenied("The request does not belong to this bot")
        record = await self.work.get(actor=actor, instance_id=link.agent_ref, work_id=request["work_id"])
        responses, offset = [], 0
        while True:
            page = await human.responses(actor=actor, request_id=request_id, limit=100, offset=offset)
            responses.extend(page["responses"])
            if not page["has_more"]:
                break
            if not page["responses"] or len(responses) >= 200:
                raise AuthorityUnavailable()
            offset += len(page["responses"])
        if len({row["id"] for row in responses}) != len(responses):
            raise AuthorityUnavailable()
        answered = {row["actor_id"] for row in responses if row.get("actor_id")}
        people, works_for = {}, {}
        if timed_tasks.SYNTH_TASKS_READY:
            giver_id = record.get("giver_id") if record.get("giver_id") != link.owner_user_id else None
            async with self.links.session_factory() as session:
                names = dict((await session.execute(select(UserRow.id, UserRow.display_name).where(UserRow.id.in_((answered | {giver_id}) - {None})))).tuples().all())
            people = {identity: shown for identity in answered if (shown := name_shown(names.get(identity)))}
            if giver_id is not None:
                works_for = {"works_for": name_shown(names.get(giver_id))}
        else:
            users = bind_user_repo(self.links.session_factory)
            for identity in answered:
                user = await users.get_user_by_id(identity)
                if user is not None:
                    people[identity] = user.email
        current_request = await human.get(actor=actor, request_id=request_id, can_write=writable)
        current_record = await self.work.get(actor=actor, instance_id=link.agent_ref, work_id=request["work_id"])
        if request != current_request or record != current_record:
            raise AgentConflict("Review the current request and all responses")
        if await self._current(link) != authority:
            raise AuthorityUnavailable()
        request = {**request, **works_for}
        if self.composites:
            from app.telegram_bots.work_view_reads import WorkViewsReader
            from app.telegram_bots.work_views import work_buttons

            detail = await WorkViewsReader(work=self.work, authority=self.authority, links=self.links, clock=self.clock).detail(link, record["id"])
            if detail.record["revision"] != record["revision"]:
                raise AgentConflict("Review the current assignment")
            controls = work_buttons(detail.record, owner_id=link.owner_user_id, permissions=detail.permissions, held=detail.held, request=None, lifecycle_pending=detail.lifecycle_pending)
            request = {**request, "can_resume": request["state"] == "pending" and request["purpose"] in {"decision", "information"} and any(item["kind"] == "work_start" for line in controls for item in line)}
        return WorkRequestRead(request, record, tuple(responses), seen_basis(record, request, responses), people, authority[1][1] == "protected")


def present_request(source, *, locale, concealed=False, outbox_id=None, files_above=(), suggestion_controls=False):
    """Full text precedes action controls; a concealed teaser conveys no basis."""
    request, record = source.request, source.work
    purpose = request["purpose"]
    if purpose not in {"information", "decision", "review"}:
        raise ValueError("unsupported-work-request")
    if concealed:
        if type(outbox_id) is not str or len(outbox_id) != 32 or any(ch not in "0123456789abcdef" for ch in outbox_id):
            raise ValueError("concealed-source-required")
        key = {"information": "concealed.question", "decision": "concealed.decision", "review": "concealed.review"}[purpose]
        html = render(key, locale)
        keyboard = [[{"label": "label.show", "kind": "reveal", "target_kind": "outbox", "target_id": outbox_id, "payload": {"outbox_id": outbox_id}}]]
    else:
        values = dict(objective=record["objective"], name=request["instance_name"], question=request["question"], reason=request["reason"], expected_response=request["expected_response"])
        if purpose == "review":
            html = render("review.ready", locale, **values, statement=(record.get("outcome") or {}).get("statement", ""))
            html += "\n\n" + render("ask.info", locale, **values).partition("\n")[2]
        else:
            html = render("ask.info" if purpose == "information" else "ask.decision", locale, **values)
        if "works_for" in request:
            title, _, rest = html.partition("\n")
            html = "\n".join((title, render("ask.works_for", locale, name=request["instance_name"], person=request["works_for"]), rest))
        choices = request.get("choices") or []
        if choices:
            html += "\n\n" + "\n".join(f"{index}. {escape(choice)}" for index, choice in enumerate(choices, 1))
        for response in source.responses:
            text = response.get("text") or response.get("choice") or ""
            if response.get("text") and response.get("choice") and response["choice"] != response["text"]:
                text = response["choice"] + "\n" + response["text"]
            if response["disposition"] != "supplied":
                # An answer from before the upgrade can also say it was asked of the wrong person.
                label = "label.cannot_provide" if response["disposition"] == "cannot_provide" else "label.cannot_answer"
                text = render_plain(label, locale) + ("\n" + text if text else "")
            html += "\n\n" + render("ask.comment_line", locale, person=source.people.get(response.get("actor_id"), render("label.colleague", locale)), text=text)
            for reference in response.get("sources") or []:
                if reference.get("path"):
                    html += "\n" + escape(reference["path"])
        keyboard = []
        payload = {"request_id": request["id"], "work_id": record["id"], "seen": deepcopy(source.seen)}

        def button(kind, label, **extra):
            return {"label": label, "kind": kind, "target_kind": "request", "target_id": request["id"], "payload": {**payload, **extra}}

        if request["state"] != "closed" and answerable(request):
            if purpose == "information":
                for index, choice in enumerate(choices, 1):
                    keyboard.append([{**button("hi_choice", "label.choice", choice=choice), "label_values": {"label": choice if len(choice) <= 32 else str(index)}}])
                keyboard.append([button("hi_answer", "label.type_answer" if choices else "label.answer"), *([button("hi_cant_open", "label.cannot_answer")] if may_decline(request) else [])])
            elif purpose == "decision":
                for index, choice in enumerate(choices, 1):
                    keyboard.append([{**button("decide_choice", "label.choice", decision=choice), "label_values": {"label": choice if len(choice) <= 32 else str(index)}}])
                keyboard.append([button("decide_own", "label.decide_own")])
            else:
                keyboard = [[button("accept_open", "label.accept")], [button("changes_open", "label.request_changes")]]
        if purpose == "review" and suggestion_controls and record.get("suggestion"):
            suggestion = record["suggestion"]
            html += "\n\n" + render("result.suggestion", locale, name=request["instance_name"], suggestion=suggestion["statement"])
            keyboard.append([{"label": "label.make_assignment", "kind": "assign_from_suggestion", "target_kind": "work", "target_id": record["id"], "payload": {"work_id": record["id"], "event_id": suggestion["id"]}}])
        if files_above:
            if purpose != "review" or any(type(name) is not str or not name for name in files_above):
                raise ValueError("invalid-result-file-names")
            html += "\n\n" + render("result.files_above", locale) + "\n" + "\n".join(escape(name) for name in files_above)
    chunks = split_html(html)
    if not chunks:
        raise ValueError("empty-work-preview")
    return WorkRequestPresentation(
        tuple({"kind": "text", "html": chunk, "visible_text": visible_text(chunk), "protect_content": source.protected} for chunk in chunks),
        tuple(tuple(row) for row in canonical_keyboard(keyboard)),
    )
