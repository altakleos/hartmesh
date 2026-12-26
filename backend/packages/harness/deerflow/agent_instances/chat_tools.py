"""Artifact-only chat offers; clients own presentation and explicit consent."""

import json
import re
from datetime import datetime
from hashlib import sha256
from typing import Annotated, Literal

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import END
from langgraph.types import Command
from pydantic import Field, StringConstraints, field_validator, model_serializer

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution
from deerflow.agent_instances.run_paths import run_paths
from deerflow.agent_instances.work_contract import Statement, StrictModel, WorkSource
from deerflow.utils.messages import is_real_user_message

WebPageKey = Literal["files", "memory", "conversations", "work", "agentSettings", "addSynth", "telegram", "scheduled", "account", "timezone"]


@tool
def show_web_page(page: WebPageKey, runtime: ToolRuntime[dict | None]) -> ToolMessage:
    """Offer the person a link that opens one page of the web app.

    Use it when the person asks for something that is done on a page: the files,
    what is remembered, earlier conversations, assignment history, a synth's
    settings and who it is shared with, creating a synth, Telegram bots,
    scheduled tasks, the account. Answer what you can answer yourself. Name the
    page; never write an address.
    """
    context = runtime.context or {}
    is_instance = isinstance(context.get(AGENT_EXECUTION_CONTEXT_KEY), AgentExecution)
    if not is_instance and (page in {"files", "work", "agentSettings"} or (page == "memory" and context.get("agent_name"))):
        return ToolMessage(name="show_web_page", tool_call_id=runtime.tool_call_id, content="That page does not exist in this chat.")
    return ToolMessage(
        name="show_web_page",
        tool_call_id=runtime.tool_call_id,
        content="A link to this page is shown with your reply where this chat can show one. Say in one sentence what the page is for. Do not write an address.",
        artifact={"web_page": {"version": 1, "kind": "web_page", "key": page}},
    )


def chat_tools(execution: AgentExecution) -> list:
    """Tools for a normal conversation with a synth."""
    if execution.work is not None:
        return [show_web_page, save_to_library]
    return [show_web_page, save_to_library, as_tasks_are_read(propose_assignment, "everyone with access to you can", "whoever can read the assignment can")]


def as_tasks_are_read(tool, before, now):
    """The tool as the model reads it, with what is true once an assignment may be closed to others."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return tool
    # The words may be on two lines.
    return tool.model_copy(update={"description": re.sub(r"\s+".join(before.split()), now, tool.description)})


_HELPER_REFUSAL = "Only the synth itself can save to the library, not a helper."


def _refused(runtime, text):
    return ToolMessage(name="save_to_library", tool_call_id=runtime.tool_call_id, content=f"Error: {text}", status="error")


@tool
async def save_to_library(path: str, runtime: ToolRuntime[dict | None], library_path: str | None = None) -> ToolMessage:
    """Save a copy of one file of your working directory to the library.

    Everyone you are shared with can then open the copy, and it stays when the
    working file or this conversation is deleted. Use it when a person asks to
    keep or share a file, never to put working files there. path: the absolute
    path of one file in your working directory. library_path: where in the
    library, relative to it; leave it empty to keep the file's own name at its
    root. A name already taken gets a number.
    """
    from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
    from deerflow.agent_instances.conversations import HOME_ROOT
    from deerflow.agent_instances.library import LibraryFile
    from deerflow.agent_instances.library_save import save
    from deerflow.agent_instances.run_paths import translate_path
    from deerflow.agent_instances.work_tools import on_owner_loop
    from deerflow.sandbox.lease import sandbox_command_scope
    from deerflow.spaces.contract import SpaceConflict

    context = runtime.context or {}
    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY)
    if not isinstance(execution, AgentExecution):
        return _refused(runtime, "This chat has no library.")
    if sandbox_command_scope(context) is not None or context.get("is_subagent"):
        return _refused(runtime, _HELPER_REFUSAL)
    paths = execution.thread_paths
    folder = paths["workspace_path"]
    real = translate_path(path, paths) if isinstance(path, str) else ""
    relative = real[len(folder) + 1 :] if real.startswith(folder + "/") else ""
    if not relative or "\\" in relative or any(part in {"", ".", ".."} for part in relative.split("/")):
        return _refused(runtime, f"Only files in this conversation's folder or in {execution.instance.name}'s library can be used here. Save a file of {folder}.")
    work_id = getattr(execution.work, "work_id", None)
    requester = execution.requester.subject_id
    record = LibraryFile(requester, "assignment", work_id) if work_id is not None else LibraryFile(requester, "conversation", execution.thread_id)
    scope = json.dumps(["save-to-library-v1", execution.instance.home_id, execution.thread_id, runtime.tool_call_id], separators=(",", ":"))
    operation_id = sha256(scope.encode("utf-8")).hexdigest()[:32]

    async def admission(session, _rows):
        # The run's own rule: its requester still reads this conversation, and the synth is active.
        await execution.authority.context_admission_in_session(session, execution)

    try:
        saved = await on_owner_loop(
            execution,
            save(
                execution.authority.instances,
                instance=execution.instance,
                requester=execution.requester,
                operation_id=operation_id,
                source=real.removeprefix(HOME_ROOT + "/"),
                record=record,
                admission=admission,
                library_path=library_path,
            ),
        )
    except Refusal as refusal:
        return _refused(runtime, refusal.detail)
    except (AgentDenied, AgentConflict):
        return _refused(runtime, "This conversation can no longer save files.")
    except SpaceConflict:
        # The call's identifier is the save's identity: an earlier save of this conversation may have used it for another file.
        return _refused(runtime, "Nothing was saved: a different save already used this call's identifier, or the files changed meanwhile. Call save_to_library again.")
    return ToolMessage(
        name="save_to_library",
        tool_call_id=runtime.tool_call_id,
        content=f"Saved to the library as {HOME_ROOT}/library/{saved.library_path}. Everyone {execution.instance.name} is shared with can now open it.",
        # The conversation reads this value, never the text.
        artifact={"library_path": saved.library_path},
    )


class ProposeAssignment(StrictModel):
    objective: Statement
    success_criteria: Statement
    due_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)] | None = None
    due_at: datetime | None = None
    files: list[Annotated[str, StringConstraints(min_length=2, max_length=1200, pattern=r"^/")]] = Field(default_factory=list, max_length=16)

    @field_validator("files")
    @classmethod
    def canonical_files(cls, value):
        # An unclear path, or one twice, could not be copied once confirmed.
        if len(set(value)) != len(value):
            raise ValueError("Each file is named once")
        for path in value:
            WorkSource.relative_path(path[1:])
        return value

    @model_serializer(mode="wrap")
    def _without_no_files(self, handler):
        # A card that names no file is stored as every card before it was.
        values = handler(self)
        if not values.get("files"):
            values.pop("files", None)
        return values

    @field_validator("due_at")
    @classmethod
    def aware_due_date(cls, value):
        if value is not None and value.utcoffset() is None:
            raise ValueError("An explicit time zone is required")
        return value


@tool
def propose_assignment(proposal: ProposeAssignment, runtime: ToolRuntime[dict | None]) -> Command | ToolMessage:
    """Show the person a card that proposes a tracked assignment.

    Call it when the person hands over a piece of work with a result to review
    or a deadline. Do not call it for a question, a quick look-up, or when the
    person says to do it now in this conversation. The card is only a proposal:
    nothing is saved or started until the person confirms it. After calling it,
    write nothing more. If the person then says to do it here, do it here and
    do not propose again. due_at: only when the person's words give a day. Work
    it out from the person's local date given in this conversation, with that
    zone's offset; a day without a time is 18:00. Otherwise leave it empty and
    put the person's words in due_text. files: the files of this conversation
    the work needs, as absolute paths in your working directory. They are copied
    to the assignment when the person confirms it, and everyone with access to
    you can then open them.
    """
    marks = proposal_marks(runtime.state.get("messages", []))
    response = marks.get("assignment_card_response")
    identity = runtime.tool_call_id
    if isinstance(response, dict) and response.get("choice") == "answer_here":
        return ToolMessage(name="propose_assignment", tool_call_id=identity, content="The person chose to have this done here. Do it now. Do not propose an assignment for it.")
    cards = marks.get("shows_cards")
    if not isinstance(cards, list) or "assignment_card" not in cards:
        return ToolMessage(name="propose_assignment", tool_call_id=identity, content="This conversation cannot show an assignment card. Do the request here.")
    if proposal.files:
        workspace = (run_paths(runtime.context) or {}).get("workspace_path")
        elsewhere = next((path for path in proposal.files if workspace is None or not path.startswith(workspace + "/")), None)
        if elsewhere is not None:
            return ToolMessage(name="propose_assignment", tool_call_id=identity, status="error", content=f"Only files in {workspace or 'a synth conversation'} can be named on the card: {elsewhere}")
    draft = proposal.model_dump(mode="json")
    lines = [proposal.objective, proposal.success_criteria]
    if proposal.due_text or proposal.due_at:
        lines.append(proposal.due_text or proposal.due_at.isoformat())
    lines.extend(proposal.files)
    lines.append("Nothing is saved or started until the person confirms it.")
    return Command(
        update={
            "messages": [
                ToolMessage(
                    id=proposal_message_id(identity, proposal_issuer(runtime.state.get("messages", []), identity)),
                    name="propose_assignment",
                    tool_call_id=identity,
                    content="\n\n".join(lines),
                    artifact={"assignment_card": {"version": 1, "kind": "assignment_card", "tool_call_id": identity, "draft": draft}},
                )
            ]
        },
        goto=END,
    )


def proposal_marks(messages):
    latest = next((message for message in reversed(messages) if is_real_user_message(message)), None)
    return latest.additional_kwargs if latest is not None else {}


def supports_assignment_card(messages):
    marks = proposal_marks(messages)
    response, cards = marks.get("assignment_card_response"), marks.get("shows_cards")
    return isinstance(cards, list) and "assignment_card" in cards and not (isinstance(response, dict) and response.get("choice") == "answer_here")


def proposal_issuer(messages, identity):
    for message in reversed(messages):
        if is_real_user_message(message):
            break
        if isinstance(message, AIMessage) and any(call.get("name") == "propose_assignment" and call.get("id") == identity for call in message.tool_calls):
            return message.id
    return None


def proposal_message_id(identity, issuer):
    scope = ":" + sha256(issuer.encode("utf-8")).hexdigest()[:12] if issuer else ""
    return f"assignment-card:{identity}{scope}"


def successful_assignment_proposal(messages):
    """Recognize only this human turn's exact successful issuing-call result.

    This identifies a conversation stop, not presentation or mutation authority.
    Clients must separately qualify retained run output before adopting a card.
    """
    if not supports_assignment_card(messages):
        return None
    for message in reversed(messages):
        if isinstance(message, AIMessage) or is_real_user_message(message):
            break
        if not isinstance(message, ToolMessage) or message.name != "propose_assignment" or message.status != "success":
            continue
        issuer = proposal_issuer(messages, message.tool_call_id)
        if issuer is None or message.id != proposal_message_id(message.tool_call_id, issuer):
            continue
        issuing = next((item for item in reversed(messages) if isinstance(item, AIMessage) and item.id == issuer), None)
        calls = [item for item in issuing.tool_calls if item.get("id") == message.tool_call_id] if issuing else []
        if len(calls) != 1 or calls[0].get("name") != "propose_assignment":
            continue
        call = calls[0]
        card = message.artifact.get("assignment_card") if type(message.artifact) is dict else None
        if type(card) is not dict or set(card) != {"version", "kind", "tool_call_id", "draft"} or type(card["version"]) is not int or card["version"] != 1 or card["kind"] != "assignment_card" or card["tool_call_id"] != message.tool_call_id:
            continue
        try:
            original = ProposeAssignment.model_validate(call["args"]["proposal"]) if call else None
            parsed = ProposeAssignment.model_validate(card["draft"])
            if original is not None and original == parsed:
                return message
        except (ValueError, TypeError, KeyError):
            continue
    return None
