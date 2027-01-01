"""What stands in somebody's task reaches nobody else, by any route of the Gateway.

Every field, note, name and file of a few tasks holds a word that stands nowhere
else. Every route is asked by the people around the synth, and the answers are
searched for the words. A route added later is asked too, or makes this red
until it is sorted here. Whoever may read the task must find the words, so that
no route passes because it was asked wrongly.
"""

import asyncio
import io
import json
import re
import zipfile
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _conversation_people_test_support import ADMIN, CAROL, DAVE, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import Surface
from fastapi.routing import APIRoute
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import update
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_conversation_read_rule import MessageScan
from test_storage_spaces_attachments import ContainedProvider
from test_threads_router import _write_checkpoint

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work import AgentWork
from deerflow.config import paths, where_text_goes
from deerflow.config.account_export_config import AccountExportConfig
from deerflow.config.scheduler_config import SchedulerConfig
from deerflow.extensions import EMPTY_EXTENSIONS
from deerflow.persistence import models as _every_table  # noqa: F401
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_events import ScheduledTaskEventRepository
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_model_choices import ThreadModelChoices
from deerflow.persistence.thread_reads import ThreadReadRepository
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.stream_bridge import MemoryStreamBridge
from deerflow.spaces.attachments import SpaceAttachments

SYNTH = "/api/agent-instances/{instance_id}"
WORK = SYNTH + "/work/{work_id}"
THREAD = "/api/threads/{thread_id}"
RUN = THREAD + "/runs/{run_id}"
TALK = SYNTH + "/conversations/{thread_id}"
BROWSER = "/api/file-browser/v1/agents/{instance_id}"
COPY = SYNTH + "/files/copy-to-my-files"
SPACE = "/api/spaces/{space_id}"
NAMES = {"thread_id", "work_id", "task_id", "request_id", "run_id"}


@dataclass
class Given:
    """One task, and the word that is in everything of it."""

    word: str
    holder: object
    values: dict = field(default_factory=dict)
    # The rows with the switch.
    switch: object = None

    def says(self, what):
        return f"{self.word} {what}"


@pytest.fixture(scope="module")
def gateway():
    from app.gateway.app import create_app

    return create_app()


async def _write(case, given, *, status, by):
    """An assignment with its words, its question, its notes, its conversation, a failed run and a file."""
    say, now = given.says, datetime.now(UTC)
    work_id, basis, question, run_id = operation(), operation(), operation(), operation()
    file, attempt_id = f"assignments/{work_id}/{given.word}-file.txt", operation()
    source = {"kind": "space_file", "space_id": case.agent.home_id, "path": file}
    blocked = status == "blocked"
    async with case.sf() as session, session.begin():
        row = AgentWorkRow(
            id=work_id,
            instance_id=case.agent.id,
            creator_id=by.subject_id,
            open_to_everyone=False,
            objective=say("objective"),
            success_criteria=say("criteria"),
            priority="normal",
            definition_revision=case.agent.definition_revision,
            assignment_revision=1,
            revision=2,
            status=status,
            progress=say("progress"),
            next_action=say("next"),
            sources=[source],
            blocker={"id": basis, "revision": 1, "assignment_revision": 1, "kind": "information", "question": say("question"), "sources": [], "resolution": None} if blocked else None,
            outcome_id=None if blocked else basis,
            outcome_assignment_revision=None if blocked else 1,
            outcome=None if blocked else {"id": basis, "attempt_id": attempt_id, "assignment_revision": 1, "statement": say("outcome"), "sources": [source], "evidence_revision": 1},
            review_required=True,
            review_state="none" if blocked else "pending",
        )
        session.add(row)
        await session.flush()
        for revision, action in ((1, "created"), (2, "blocked" if blocked else "submitted")):
            told = {"action": action, "request": {"note": say(action)}, "result": AgentWork._snapshot(row)}
            session.add(AgentWorkEventRow(id=operation(), instance_id=case.agent.id, work_id=work_id, actor_id=by.subject_id, actor_kind="human", operation_id=operation(), revision=revision, assignment_revision=1, **told))
        asked = {"purpose": "information" if blocked else "review", "question": say("question"), "reason": say("reason"), "expected_response": say("expected")}
        session.add(
            HumanInputRequestRow(
                id=question,
                source_kind="work",
                instance_id=case.agent.id,
                work_id=work_id,
                assignment_revision=1,
                basis_id=basis,
                basis_revision=1,
                creator_id=by.subject_id,
                revision=1,
                request_revision=1,
                choices=[say("choice")],
                sources=[],
                state="pending",
                **asked,
            )
        )
        await session.flush()
        session.add(HumanInputResponseRow(id=operation(), request_id=question, actor_id=by.subject_id, request_revision=1, assignment_revision=1, disposition="cannot_provide", text=say("answer"), sources=[]))
        event = {"action": "created", "request": {"question": say("question")}, "receipt": {}}
        session.add(HumanInputEventRow(id=operation(), instance_id=case.agent.id, request_id=question, actor_id=by.subject_id, operation_id=operation(), revision=1, **event))
    thread_id = (await case.authority.assignment(actor=given.holder, instance_id=case.agent.id, work_id=work_id))["thread_id"]
    metadata = {"agent_instance_id": case.agent.id, "agent_work_id": work_id}
    await case.app.state.run_store.put(run_id, thread_id=thread_id, user_id=given.holder.subject_id, status="error", error=say("error"), metadata=metadata, model_name="m", created_at=now.isoformat())
    for kind, message in (("human", "asked"), ("ai", "said")):
        content = {"type": kind, "id": f"{kind}-{work_id}", "content": say(message)}
        await case.app.state.run_event_store.put(thread_id=thread_id, run_id=run_id, category="message", event_type=f"llm.{kind}.{'input' if kind == 'human' else 'response'}", content=content)
    said = [HumanMessage(content=say("asked"), id=f"human-{work_id}"), AIMessage(content=say("said"), id=f"ai-{work_id}")]
    await _write_checkpoint(case.app.state.checkpointer, thread_id, operation(), said, step=1, metadata={"run_id": run_id})
    limits = {"max_live_items": 1, "max_running_items": 1, "max_attempts": 1, "execution_spec": {}}
    items = [{"key": say("part"), "prompt": say("part")}]
    await case.app.state.subagent_batch_repo.create_batch(
        batch_id=attempt_id, user_id=given.holder.subject_id, thread_id=thread_id, run_id=run_id, tool_call_id=None, submission_key=operation(), title=say("batch"), subagent_type="general-purpose", items=items, **limits
    )
    await case.files.put(file, given.says("inside").encode())
    async with case.sf() as session, session.begin():
        attempt = {"status": "failed" if blocked else "succeeded", "request": {"instruction": say("instruction")}, "settled_at": now, "contained_reason": None}
        session.add(
            AgentWorkAttemptRow(
                id=attempt_id,
                work_id=work_id,
                activation_id=operation(),
                requester_id=given.holder.subject_id,
                assignment_revision=1,
                instance_generation=1,
                definition_revision=case.agent.definition_revision,
                thread_id=thread_id,
                run_id=run_id,
                **attempt,
            )
        )
        (await session.get(ThreadMetaRow, thread_id)).display_name = say("title")
    given.values |= {
        "word": given.word,
        "thread_id": thread_id,
        "work_id": work_id,
        "request_id": question,
        "run_id": run_id,
        "file": f"{given.word}-file.txt",
        "home_file": file,
        "message_id": f"ai-{work_id}",
        "batch_id": attempt_id,
        "position": 0,
    }
    given.switch = (AgentWorkRow, AgentWorkRow.id == work_id)
    return work_id


async def _schedule(case, given):
    """The synth's own task at set times, and what it made the last time."""
    say, now, task_id, time_id = given.says, datetime.now(UTC), "task-" + operation(), operation()
    work_id = await _write(case, given, status="submitted", by=case.agent.principal)
    async with case.sf() as session, session.begin():
        (await session.get(AgentWorkRow, work_id)).open_to_everyone = None
        session.add(
            ScheduledTaskRow(
                id=task_id,
                user_id=given.holder.subject_id,
                context_mode=SYNTH_CONTEXT_MODE,
                title=say("name"),
                prompt=say("prompt"),
                schedule_type="cron",
                schedule_spec={"cron": "0 9 * * 1"},
                timezone="UTC",
                next_run_at=now + timedelta(days=2),
                last_error=say("last error"),
                last_run_at=now,
                last_run_id=given.values["run_id"],
                last_thread_id=given.values["thread_id"],
            )
        )
        await session.flush()
        session.add(
            ScheduledTaskDetailsRow(
                task_id=task_id, instance_id=case.agent.id, done_when=say("done when"), sources=[], own_name=True, open_to_everyone=False, given_by=given.holder.subject_id, given_at=now, results_from=now - timedelta(days=9)
            )
        )
        session.add(ScheduledTaskRunRow(id=time_id, task_id=task_id, occurrence_seq=1, thread_id=given.values["thread_id"], run_id=given.values["run_id"], scheduled_for=now, trigger="scheduled", status="success", finished_at=now))
        await session.flush()
        session.add(ScheduledTaskPieceRow(occurrence_id=time_id, task_id=task_id, work_id=work_id, repeats=True, due_at=now, outcome="result", ended_at=now, detail={"note": say("detail")}))
        # The times after it were skipped, because its result waits.
        skipped_id, missed = operation(), {"skipped": 2, "first_at": now, "last_at": now, "limit_seconds": 60}
        session.add(ScheduledTaskRunRow(id=skipped_id, task_id=task_id, occurrence_seq=2, thread_id=operation(), scheduled_for=now, trigger="scheduled", status="skipped", finished_at=now))
        await session.flush()
        session.add(ScheduledTaskPieceRow(occurrence_id=skipped_id, task_id=task_id, repeats=True, due_at=now, outcome="review", held_by=work_id, held_on=given.values["request_id"], detail={"note": say("skipped")}, **missed))
    given.values["task_id"] = task_id
    given.switch = (ScheduledTaskDetailsRow, ScheduledTaskDetailsRow.task_id == task_id)


class Case:
    def __init__(self, people, files, given):
        self.people, self.sf, self.agent, self.files, self.given = people, people.sf, people.agent, files, given
        self.app, self.authority = people.app, people.authority

    async def turn(self, given, opened):
        table, where = given.switch
        async with self.sf() as session, session.begin():
            await session.execute(update(table).where(where).values(open_to_everyone=opened))

    async def ask(self, person, method, template, given):
        """One route with everything it can be asked for of this task. The answer, and what of the task was in the question."""
        values = {"instance_id": self.agent.id, "space_id": self.agent.home_id, **given.values}
        named = values | {"path": values["home_file"]}
        url = re.sub(r"\{([a-z_]+)(:[a-z]+)?\}", lambda found: str(named.get(found.group(1), "a" * 32)), template)
        options = {"headers": {"X-CSRF-Token": "token"}}
        if params := PARAMS.get(template):
            options["params"] = params(values)
        if (method, template) in TALKS:
            options |= TALKS[method, template]
        elif method != "GET":
            options["json"] = BODIES.get((method, template), lambda _values: {})(values)
        async with self.people.client(person) as client:
            client.cookies.set("csrf_token", "token")
            return await asyncio.wait_for(client.request(method, url, **options), 20)


@pytest_asyncio.fixture
async def case(instances, monkeypatch, gateway, tmp_path):
    from app.gateway.routers import console, scheduled_tasks, synth_tasks

    people = await people_case(instances, monkeypatch)
    sf, state = people.sf, people.app.state
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with sf() as session, session.begin():
        (await session.get(UserRow, "administrator")).system_role = "admin"
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)
    state.thread_model_choices = ThreadModelChoices(sf)
    monkeypatch.setattr(console, "get_session_factory", lambda: sf)
    for module in (synth_tasks, scheduled_tasks):
        monkeypatch.setattr(module, "get_config", lambda: SimpleNamespace(scheduler=SchedulerConfig()), raising=False)
    monkeypatch.setattr(people.agents.files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 1000}))
    SpaceAttachments(people.agents.files, ContainedProvider())
    state.run_store = RunRepository(sf)
    state.run_manager = RunManager(store=state.run_store)
    state.scheduled_task_repo, state.scheduled_task_run_repo, state.scheduled_task_event_repo = ScheduledTaskRepository(sf), ScheduledTaskRunRepository(sf), ScheduledTaskEventRepository(sf)
    state.scheduled_task_service = SimpleNamespace(is_running=True)
    state.checkpointer, state.stream_bridge, state.subagent_batch_repo = InMemorySaver(), MemoryStreamBridge(), SubagentBatchRepository(sf)
    state.thread_read_repo = ThreadReadRepository(sf)
    state.extensions = replace(EMPTY_EXTENSIONS, workspace_search_providers=(("test", MessageScan()),))
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(paths, "_paths", None)
    files = Surface(people.app, people.agents, people.authority, sf, instances[3], people.agent, SimpleNamespace(id=""))
    made = Case(people, files, [Given("quokkablocked", BOB), Given("quokkasubmitted", BOB), Given("quokkaweekly", ALICE)])
    await _write(made, made.given[0], status="blocked", by=BOB)
    await _write(made, made.given[1], status="submitted", by=BOB)
    await _schedule(made, made.given[2])
    for name, value in state._state.items():
        monkeypatch.setattr(gateway.state, name, value, raising=False)
    made.app = people.app = gateway
    return made


# ── What is asked ─────────────────────────────────────────────────────────

PARAMS = {
    WORK + "/files/content": lambda values: {"path": values["file"]},
    THREAD + "/messages/around": lambda values: {"message_id": values["message_id"]},
    THREAD + "/export": lambda values: {"format": "markdown"},
    TALK + "/files/content": lambda values: {"path": "none.txt"},
    TALK + "/files/operations/{operation_id}": lambda values: {"filename": "none.txt"},
    BROWSER + "/content": lambda values: {"path": values["home_file"]},
    BROWSER + "/selection": lambda values: {"path": values["home_file"]},
    BROWSER + "/text": lambda values: {"path": values["home_file"]},
    SYNTH + "/before-upgrade/files/content": lambda values: {"path": values["home_file"]},
    SPACE + "/content": lambda values: {"path": values["home_file"]},
    SPACE + "/text": lambda values: {"path": values["home_file"]},
    SPACE + "/recovery/{operation_id}": lambda values: {"generation": 1},
    "/api/shared-conversations/draft": lambda values: {"thread_id": values["thread_id"]},
}
# Where whoever reads a task finds its words: of any, or only of one at set times.
ANY, TIMED = "any", "at set times"
SAYS = {
    SYNTH + "/work": ANY,
    WORK: ANY,
    WORK + "/history": ANY,
    WORK + "/files": ANY,
    WORK + "/files/content": ANY,
    SYNTH + "/tasks": ANY,
    "/api/attention": ANY,
    "/api/tasks/scheduled": TIMED,
    "/api/synth-tasks/{task_id}": TIMED,
    "/api/synth-tasks/{task_id}/earlier": TIMED,
    "/api/human-input": ANY,
    "/api/human-input/{request_id}": ANY,
    "/api/human-input/{request_id}/history": ANY,
    "/api/human-input/{request_id}/responses": ANY,
    "/api/console/runs": ANY,
    "/api/runs/{run_id}/messages": ANY,
    THREAD: ANY,
    THREAD + "/export": ANY,
    THREAD + "/messages": ANY,
    THREAD + "/messages/around": ANY,
    THREAD + "/messages/page": ANY,
    THREAD + "/state": ANY,
    THREAD + "/subagent-batches": ANY,
    THREAD + "/subagent-batches/{batch_id}": ANY,
    THREAD + "/subagent-batches/{batch_id}/items": ANY,
    THREAD + "/subagent-batches/{batch_id}/results.jsonl": ANY,
    RUN + "/events": ANY,
    RUN + "/messages": ANY,
}
# Of these a person sees only what they started themselves, also where they read the task.
OWN = {"/api/console/runs", *(THREAD + "/subagent-batches" + rest for rest in ("", "/{batch_id}", "/{batch_id}/items", "/{batch_id}/results.jsonl"))}
# Asked too, and without words of a task for anybody. What is under a conversation is closed with it (tested below).
SILENT = {
    THREAD + rest
    for rest in """/artifacts/{path:path} /goal /inputs /mcp-tasks /mcp-tasks/{task_id} /messages/view /model-choice /presented-files /scheduled-task-events /scheduled-tasks
    /service-questions/{request_id} /shared-files /shared-history /subagent-batches/{batch_id}/items/{position} /token-usage /uploads/limits /uploads/list
    /runs /runs/by-idempotency-key /runs/page /runs/{run_id} /runs/{run_id}/artifacts/archive /runs/{run_id}/delivery /runs/{run_id}/feedback
    /runs/{run_id}/feedback/stats /runs/{run_id}/join /runs/{run_id}/output /runs/{run_id}/stream /runs/{run_id}/workspace-changes""".split()
} | {
    # The person's own things, the synth itself, its library and its chats.
    *(SYNTH + rest for rest in ["", *"/connections /conversations /definition /files/recovery /lifecycle /memory /memory/export /memory/items /memory/items/{fact_id} /my-connections /needed-services /others-tasks /sharing".split()]),
    *(SYNTH + rest for rest in "/before-upgrade/files /before-upgrade/files/content /home/operations/{operation_id}".split()),
    *(TALK + rest for rest in "/files /files/content /files/operations/{operation_id} /participants".split()),
    *(BROWSER + rest for rest in "/content /folder /selection /text".split()),
    *("/api/file-browser/v1/" + rest for rest in "personal/folder personal/selection shared/folder shared/selection".split()),
    *("/api/agent-instances" + rest for rest in ["", *"/company /conversations/{thread_id}/instance /notices /roles".split()]),
    *(SPACE + rest for rest in ["", *"/content /files /recovery /recovery/{operation_id} /text".split()]),
    *("/api/scheduled-tasks" + rest for rest in ["", *"/notices /{task_id} /{task_id}/runs".split()]),
    *("/api/shared-conversations" + rest for rest in ["", *"/draft /mine /{publication_id} /{publication_id}/members/{member_id}".split()]),
    *("/api/assistants/{assistant_id}" + rest for rest in ("", "/graph", "/schemas")),
    *"/api/account/export /api/account/export/parts/{number} /api/console/stats /api/console/usage /api/files /api/files/{path:path}".split(),
    *"/api/model-choices/new-chats /api/runs/{run_id}/feedback /api/scheduler /api/spaces /api/suggestions/config /api/thread-activity".split(),
}
# These routers know nothing of a synth's tasks; a route of theirs that names one makes this red.
ELSEWHERE = set(
    """agents ai_models app auth branding capabilities channel_connections channels company_model_keys connections features first_page im_notification_preferences input_polish
    integrations knowledge managed_models mcp memory model_states models password_links people personal_mcp plugins product project_documents project_thread_files projects
    provider_keys router shared sign_in_routes skill_mutations skills slack_app subagents themes trash user_preferences voice_input where_text_goes""".split()
)


def _act(**more):
    return lambda _values: {"operation_id": operation(), **more}


_question = {"expected_request_revision": 1}
# What does something to a task, sent as it should be. Who may not read it is answered as if there were none.
ACTS = {
    ("POST", WORK + "/activate"): _act(expected_revision=2, expected_assignment_revision=1),
    ("POST", WORK + "/commands"): _act(expected_revision=2, expected_assignment_revision=1, action="cancel", note="No"),
    ("POST", WORK + "/files/save-to-library"): lambda values: {"operation_id": operation(), "path": values["file"]},
    ("POST", WORK + "/requests"): _act(expected_work_revision=2, expected_assignment_revision=1, purpose="information", question="Which?", reason="Why", expected_response="One"),
    ("PUT", WORK + "/open-to-everyone"): lambda _values: {"open": True},
    ("POST", WORK + "/opened"): lambda _values: {"key": "k"},
    ("POST", SYNTH + "/others-tasks/{work_id}/stop"): _act(attempt="b" * 32),
    ("POST", "/api/human-input/{request_id}/commands"): _act(expected_revision=1, action="withdraw", note="No", **_question),
    ("POST", "/api/human-input/{request_id}/read"): lambda _values: {"revision": 1},
    ("POST", "/api/human-input/{request_id}/responses"): _act(expected_assignment_revision=1, text="Yes", **_question),
    ("PATCH", "/api/synth-tasks/{task_id}"): _act(revision=1, objective="Other"),
    ("POST", "/api/synth-tasks/{task_id}/opened"): lambda _values: {"key": "k"},
    ("POST", "/api/synth-tasks/{task_id}/pause"): _act(),
    ("POST", "/api/synth-tasks/{task_id}/resume"): _act(),
    ("POST", "/api/synth-tasks/{task_id}/run"): _act(),
    ("POST", "/api/synth-tasks/{task_id}/withdraw"): _act(),
    ("PUT", "/api/synth-tasks/{task_id}/open-to-everyone"): lambda _values: {"open": True},
    ("DELETE", "/api/scheduled-tasks/{task_id}"): lambda _values: {},
    ("PATCH", "/api/scheduled-tasks/{task_id}"): lambda _values: {"title": "Other"},
    ("POST", "/api/scheduled-tasks/{task_id}/notice/read"): lambda _values: {"notice_id": "a" * 32},
    ("POST", "/api/scheduled-tasks/{task_id}/pause"): lambda _values: {},
    ("POST", "/api/scheduled-tasks/{task_id}/resume"): lambda _values: {},
    ("POST", "/api/scheduled-tasks/{task_id}/trigger"): lambda _values: {},
}
# These find something, or fetch what the question names. Who reads the task finds it with each.
FINDS = {
    ("POST", "/api/search/groups"): lambda values: {"group": "tasks", "query": values["word"], "locale": "en-US", "time_zone": "UTC"},
    ("POST", "/api/search"): lambda values: {"query": values["word"], "types": ["thread", "message"]},
    ("POST", "/api/threads/search"): lambda values: {"query": values["word"]},
    ("POST", COPY): lambda values: {"source": {"kind": "synth_assignment", "instance_id": values["instance_id"], "work_id": values["work_id"], "path": values["file"]}},
}
# What changes a conversation or its files, where a body is asked for before the conversation is.
_file = {"files": {"file": ("note.txt", b"note")}, "params": {"operation_id": "b" * 32}}
TALKS = {
    ("POST", THREAD + "/messages/acknowledge"): {"json": {"position": "unknown"}},
    ("PUT", THREAD + "/model-choice"): {"json": {"model_name": None, "mode": None}},
    ("POST", TALK + "/participants"): {"json": {"user_id": "carol"}},
    ("POST", TALK + "/files"): _file,
    ("POST", TALK + "/files/operations"): _file,
    ("POST", TALK + "/files/from-conversation"): {"json": {"source_thread_id": "other", "source_run_id": "run", "path": "/mnt/user-data/outputs/a.txt"}, "params": {"operation_id": "b" * 32}},
    **{("POST", TALK + rest): {"json": {"operation_id": "b" * 32, "path": "uploads/note.txt"}} for rest in ("/files/remove", "/files/from-library", "/files/save-to-library")},
}
BODIES = ACTS | FINDS | {("POST", SYNTH + "/conversations/page"): lambda _values: {}}
# Here the synth's owner learns that there is a task and whose, and nothing else of it.
THERE = {("GET", SYNTH + "/others-tasks"), ("POST", SYNTH + "/others-tasks/{work_id}/stop")}
# These change something that is not a task, or make something new.
CHANGES = {
    f"{method} {path}"
    for method, paths in {
        "DELETE": """/api/account/export /api/files/{path:path} /api/shared-conversations/{publication_id} S S/connections/{connection_id} S/job/files/{number} S/memory S/memory/facts/{fact_id}
        S/my-connections/{service_id} S/sharing/{user_id}""",
        "PATCH": "S S/memory/facts/{fact_id} /api/spaces/{space_id}",
        "PUT": """S/connections/{connection_id} S/connections/{connection_id}/choice S/home/content S/home/operations/content S/job/conversation S/job/files/{number} S/job/hidden S/my-connections/{service_id}
        S/my-connections/{service_id}/choice S/sharing/{user_id} /api/spaces/{space_id}/content
        /api/spaces/{space_id}/grants /api/model-choices/new-chats""",
        "POST": """/api/account/export /api/agent-instances /api/agent-instances/company/owner /api/agent-instances/instructions /api/agent-instances/notices/seen
        /api/agent-instances/sharing /api/assistants/search
        S/before-upgrade/files/remove S/before-upgrade/files/save-to-library S/conversations S/files/recovery S/home/files S/home/operations S/library/remove-mine S/lifecycle
        S/lifecycle/abandon S/memory/facts S/memory/import S/owner S/work S/work/start /api/file-browser/v1/shared/remove /api/runs/stream /api/runs/wait /api/scheduled-tasks
        /api/scheduled-tasks/preview-cron /api/shared-conversations /api/shared-conversations/{publication_id}/continue /api/shared-conversations/{publication_id}/undo /api/spaces
        /api/spaces/{space_id}/attachments/retire /api/spaces/{space_id}/files /api/spaces/{space_id}/import /api/spaces/{space_id}/lifecycle /api/spaces/{space_id}/recovery
        /api/synth-tasks /api/threads /api/model-choices/from-browser""",
    }.items()
    for path in (SYNTH + path[1:] if path.startswith("S") else path for path in paths.split())
}


def _routes(gateway):
    """Every route but those of the routers above: the method and the path."""
    for route in gateway.routes:
        if isinstance(route, APIRoute) and route.endpoint.__module__.rsplit(".", 1)[-1] not in ELSEWHERE:
            for method in sorted(route.methods):
                yield method, route.path


def _names(template):
    return set(re.findall(r"\{([a-z_]+)", template)) & NAMES


def _of_a_conversation(template):
    return template.startswith((THREAD, TALK)) or template in ("/api/runs/{run_id}/messages", "/api/runs/{run_id}/feedback", "/api/agent-instances/conversations/{thread_id}/instance")


def test_every_route_is_sorted_here(gateway):
    routes = list(_routes(gateway))
    reads = {path for method, path in routes if method == "GET"}
    assert reads == set(SAYS) | SILENT and not set(SAYS) & SILENT
    changes = {(method, path) for method, path in routes if method != "GET" and not _of_a_conversation(path)}
    assert {f"{method} {path}" for method, path in changes - set(BODIES)} == CHANGES
    assert set(BODIES) <= changes
    assert {route.path for route in gateway.routes if isinstance(route, APIRoute) and _names(route.path)} - {path for _method, path in routes} == {
        # A project holds no conversation with a synth.
        "/api/projects/{project_id}/documents/{document_id}/attach-to-thread/{thread_id}"
    }


# ── Who finds what ────────────────────────────────────────────────────────


async def _found(case, given, person):
    """The routes at which this person finds words of this task."""
    found = set()
    for template in SAYS:
        if _names(template) <= given.values.keys() and given.word in (await case.ask(person, "GET", template, given)).text:
            found.add(template)
    for method, template in FINDS:
        answer = await case.ask(person, method, template, given)
        # The question holds the word itself. No personal files are set up here, so whoever may copy hears that.
        if (answer.status_code == 503) if template == COPY else (answer.status_code == 200 and given.values["thread_id"] in answer.text):
            found.add(template)
    return found


def _all_of(given):
    timed = "task_id" in given.values
    return {template for template, kind in SAYS.items() if kind == ANY or timed} | {template for _method, template in FINDS}


async def _is_told_nothing(case, given, person):
    """No route says a word or a name of this task to this person, or lets them see that there is one."""
    unknown = Given(given.word, given.holder, given.values | {name: ("task-" if name == "task_id" else "") + operation() for name in NAMES & given.values.keys()})
    names = {given.values[name] for name in NAMES & given.values.keys()}
    for method, template in _routes(case.app):
        if not _names(template) <= given.values.keys() or f"{method} {template}" in CHANGES:
            continue
        answer = await case.ask(person, method, template, given)
        where = (person.subject_id, given.word, method, template, answer.status_code, answer.text[:300])
        if (method, template) not in FINDS:
            assert given.word not in answer.text, where
        if (method, template) in THERE and person == ALICE:
            assert not [name for name in names - {given.values["work_id"]} if name in answer.text], where
        elif _of_a_conversation(template):
            assert answer.status_code == 404, where
        elif _names(template) or template == COPY:
            other = await case.ask(person, method, template, unknown)
            assert answer.status_code != 422, where
            assert (answer.status_code, answer.content) == (other.status_code, other.content), where
        else:
            assert not [name for name in names if name in answer.text], where


@pytest.mark.asyncio
async def test_whoever_has_the_task_finds_the_words_wherever_they_are(case):
    for given in case.given:
        assert await _found(case, given, given.holder) == _all_of(given)


@pytest.mark.asyncio
async def test_whoever_has_a_task_at_set_times_finds_what_its_times_and_its_assignment_say_of_each_other(case):
    given = case.given[2]
    (skipped, *_before) = (await case.ask(ALICE, "GET", "/api/synth-tasks/{task_id}/earlier", given)).json()["times"]
    assert (skipped["skipped"]["work_id"], skipped["limit_seconds"]) == (given.values["work_id"], 60)
    assert skipped["skipped"]["held_at"] is not None
    assert (await case.ask(ALICE, "GET", WORK, given)).json()["task"] == {"id": given.values["task_id"], "time": None}


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [ALICE, BOB, CAROL, ADMIN, DAVE], ids=["owner", "giver", "colleague", "administrator", "stranger"])
async def test_nobody_else_is_told_anything_of_a_closed_one(case, person):
    for given in case.given:
        if person != given.holder:
            await _is_told_nothing(case, given, person)


async def _downloaded(case, person):
    """All data of this person, as they take it out: every file of the archive by its name."""
    async with case.people.client(person) as client:
        client.cookies.set("csrf_token", "token")
        path, headers = "/api/account/export", {"X-CSRF-Token": "token"}
        begun = await client.post(path, headers=headers)
        assert begun.status_code == 202, begun.text
        await asyncio.wait_for(case.app.state.account_export.status(person.subject_id).task, 30)
        prepared = (await client.get(path)).json()
        assert prepared["state"] == "ready", prepared
        files = {}
        for part in prepared["parts"]:
            answer = await client.get(f"{path}/parts/{part['number']}")
            assert answer.status_code == 200, answer.text
            with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
                files |= {name: archive.read(name).decode() for name in archive.namelist()}
        return files


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [ALICE, BOB, CAROL, ADMIN, DAVE], ids=["owner", "giver", "colleague", "administrator", "stranger"])
async def test_a_download_of_all_data_holds_nothing_of_somebody_elses_closed_one(case, monkeypatch, person):
    from app.gateway.account_export import AccountExportService

    if person == ADMIN:
        await set_access(case.sf, case.agent.id, ADMIN, "shared")
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: case.sf)
    exports = AccountExportService(case.app, paths=paths.get_paths(), config=lambda: AccountExportConfig(min_free_bytes=0))
    monkeypatch.setattr(case.app.state, "account_export", exports, raising=False)
    try:
        files = await _downloaded(case, person)
    finally:
        await exports.close()
    for given in case.given:
        names = {given.word, *(given.values[name] for name in NAMES & given.values.keys())}
        if person != given.holder:
            assert [(file, name) for file, text in files.items() for name in names if name in file + text] == []
    if person == ALICE:
        (task,) = json.loads(files["scheduled-tasks.json"])
        assert (task["title"], task["synth"]["name"]) == (case.given[2].says("name"), case.agent.name)


@pytest.mark.asyncio
async def test_open_to_everyone_it_is_read_by_who_can_use_the_synth_until_it_is_closed_again(case):
    given = case.given[0]
    await case.turn(given, True)
    assert await _found(case, given, CAROL) == _all_of(given) - OWN
    await _is_told_nothing(case, given, DAVE)
    await case.turn(given, False)
    await _is_told_nothing(case, given, CAROL)


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [CAROL, BOB], ids=["colleague", "giver"])
@pytest.mark.parametrize("route", ["/stream", "/join"])
async def test_a_stream_that_is_open_when_the_task_closes_ends_with_the_next_sign_of_life(case, monkeypatch, route, person):
    from app.gateway import agent_conversations
    from app.gateway.routers import thread_runs

    given = case.given[0]
    sent = [f"data: {given.says(part)}\n\n" for part in ("before", "after")]
    checked = asyncio.Event()
    check = agent_conversations.require_conversation

    async def checks(*args):
        try:
            return await check(*args)
        finally:
            checked.set()

    async def running(*args, **kwargs):
        checked.clear()
        yield sent[0]
        # The route runs ahead of what is handed on: the first piece goes out before the task closes.
        await checked.wait()
        await case.turn(given, False)
        yield ": heartbeat\n\n"
        yield sent[1]

    monkeypatch.setattr(agent_conversations, "require_conversation", checks)
    monkeypatch.setattr(thread_runs, "sse_consumer", running)
    monkeypatch.setattr(MemoryStreamBridge, "supports_cross_process", True)
    await case.turn(given, True)
    answer = await case.ask(person, "GET", RUN + route, given)
    assert answer.status_code == 200, answer.text
    assert answer.text == sent[0] + (": heartbeat\n\n" + sent[1] if person == given.holder else "")


@pytest.mark.asyncio
async def test_without_access_to_the_synth_the_giver_is_told_nothing_of_it_either(case):
    given = case.given[0]
    await set_access(case.sf, case.agent.id, BOB, None)
    await _is_told_nothing(case, given, BOB)
    # The owner does not take the place of somebody who only lost the access.
    await _is_told_nothing(case, given, ALICE)
