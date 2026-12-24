"""No function reads what a task holds because somebody may use the synth.

The code is read, and compared with ``support/task_ways.txt``. A function that
is new there makes this red, and so does one that asks only for the synth.
"""

from collections import defaultdict
from pathlib import Path

import pytest
from support.task_readers import asking, functions, read, users, ways

LIST = Path(__file__).parent / "support" / "task_ways.txt"


def _listed():
    groups, group = defaultdict(list), None
    for line in LIST.read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            group = line.strip("[]")
        elif line and not line.startswith("#"):
            module, names = line.split(": ")
            module = module.replace("h/", "packages/harness/deerflow/", 1) if module.startswith("h/") else module
            groups[group] += [f"{module}::{name}" for name in names.split()]
    return groups


GROUPS = _listed()
KNOWN = {where for group in GROUPS.values() for where in group}


def test_every_function_that_reaches_a_task_is_listed_once():
    assert sorted(where for group in GROUPS.values() for where in group) == sorted(KNOWN)
    found = functions()
    assert ways(found) - KNOWN == set(), "ask the task's rule there and list it under [asks]"
    assert KNOWN - set(found) == set(), "gone from the code"


def test_whoever_uses_a_step_is_listed_too():
    found = functions()
    unlisted = {helper: sorted(users(found, helper) - KNOWN) for helper in GROUPS["step"]}
    assert {helper: more for helper, more in unlisted.items() if more} == {}


def test_whoever_calls_what_reads_a_conversation_is_listed_too():
    # A method's name says too little here: many things are called ``get``. A route may call it once it has opened the conversation.
    found = functions()
    helpers = [helper for helper in GROUPS["conversation"] if "." not in helper.rpartition("::")[2]]
    unlisted = {helper: sorted(where for where in users(found, helper) - KNOWN if not found[where].door) for helper in helpers}
    assert {helper: more for helper, more in unlisted.items() if more} == {}


def test_whoever_reads_for_a_person_asks_the_rule():
    listed, due = set(GROUPS["asks"]), set(GROUPS["due"])
    assert listed - asking(functions(), listed) == set()
    assert asking(functions(), due) == set(), "it asks now: list it under [asks]"


NEW = {
    "a table": "async def words(session, work_id):\n    return await session.get(AgentWorkRow, work_id)\n",
    "a table under another name": "from x import AgentWorkEventRow as Note\ndef notes():\n    return select(Note)\n",
    "a table through its module": "def notes():\n    return select(models.AgentWorkEventRow)\n",
    "plain SQL": "def words(session):\n    return session.execute(text('SELECT objective FROM agent_work'))\n",
    "a run's events": "def said(session):\n    return session.scalars(select(RunEventRow))\n",
    "a conversation's title": "def title(session, thread_id):\n    return session.get(ThreadMetaRow, thread_id)\n",
    "a task's folder": "async def files(request, work_id):\n    return await open_area(request, areas.ASSIGNMENT, work_id)\n",
    "the synth's people alone": "async def page(session, synth, person):\n    return await agent_access.access(session, synth, person)\n",
    "a file's own path": "async def file(home, work_id):\n    return await home.read(f'assignments/{work_id}/result.md')\n",
    "a run by its id": "async def said(request, run_id):\n    return await get_run_store(request).get(run_id, user_id=None)\n",
    "a run's events by its id": "async def said(app, thread_id):\n    return await app.state.run_event_store.list_messages(thread_id, user_id=None)\n",
    "a batch by its id": "async def batch(request, batch_id):\n    return await request.app.state.subagent_batch_repo.get(batch_id)\n",
    "a conversation by its id": "async def title(request, thread_id):\n    return (await get_thread_store(request).get(thread_id, user_id=None))['display_name']\n",
    "a set time by its id": "async def title(app, task_id):\n    return (await app.state.scheduled_task_repo.get_internal(task_id))['title']\n",
    "a conversation's state": "async def state(app, thread_id):\n    return await app.state.checkpointer.aget({'configurable': {'thread_id': thread_id}})\n",
    "a store under another name": "async def said(kept, thread_id, run_id):\n    return await kept.list_messages_by_run(thread_id, run_id)\n",
    "a store handed to a class": "class Notice:\n    def __init__(self, app):\n        self.runs = app.state.run_store\n",
    "a route that asks for no conversation": "@require_permission('threads', 'read')\nasync def said(request, run_id):\n    return await get_run_store(request).get(run_id, user_id=None)\n",
    "a task for no reader": "async def words(work, session, synth, work_id):\n    return await work._row(session, synth, work_id, reader=None)\n",
    "a store by its name": "async def said(app, run_id):\n    return await getattr(app.state, 'run_store').get(run_id, user_id=None)\n",
    "a store by its name, if there is one": "async def said(app, run_id):\n    return await getattr(app.state, 'run_store', None).get(run_id, user_id=None)\n",
    "batches from the request": "async def batch(request, batch_id):\n    return await get_subagent_batch_repo(request).get(batch_id)\n",
    "set times from the request": "async def title(request, task_id):\n    return await get_scheduled_task_repo(request).get(task_id)\n",
    "a route that is given a run as well": "@require_permission('threads', 'read', owner_check=True)\nasync def said(request, thread_id, run_id):\n    return await get_run_store(request).get(run_id, user_id=None)\n",
}


@pytest.mark.parametrize("way", NEW)
def test_a_new_function_is_noticed(way):
    found = read(NEW[way], "app/new.py")
    (where,) = ways(found)
    assert where not in KNOWN
    assert asking(found, {where}) == set()


def test_a_route_that_opens_its_conversation_first_may_use_the_stores_but_no_table():
    route = "@require_permission('threads', 'read', owner_check=True)\nasync def said(request, thread_id):\n    return "
    assert ways(read(route + "await get_run_store(request).list_by_thread(thread_id)\n", "app/new.py")) == set()
    assert ways(read(route + "select(AgentWorkRow)\n", "app/new.py")) == {"app/new.py::said"}


def test_a_new_function_that_asks_only_a_helper_of_the_synth_is_no_better():
    source = """class New:
    async def _may(self, person):
        return await agent_access.access(self.session, self.synth, person)

    async def read(self, person):
        await self._may(person)
        return select(AgentWorkRow)
"""
    found = read(source, "app/new.py")
    assert ways(found) == {"app/new.py::New._may", "app/new.py::New.read"}
    assert asking(found, ways(found)) == set()
    found = read(source.replace("agent_access.access(", "task_access.may_read("), "app/new.py")
    assert asking(found, ways(found)) == {"app/new.py::New.read"}


def test_a_new_user_of_a_step_is_noticed():
    helper = "packages/harness/deerflow/agent_instances/conversations.py::AgentConversations.described"
    found = functions() | read("async def whose(authority, thread_id):\n    return (await authority.described(thread_id)).work_id\n", "app/new.py")
    assert users(found, helper) - KNOWN == {"app/new.py::whose"}


def test_a_new_place_that_watches_a_tasks_run_is_noticed():
    helper = "packages/harness/deerflow/agent_instances/work_execution.py::WorkExecution.observe_run"
    assert helper in GROUPS["step"]
    found = functions() | read("async def watch(service, execution, scope, run):\n    await service.observe_run(execution, scope, run)\n", "app/new.py")
    assert users(found, helper) - KNOWN == {"app/new.py::watch"}
