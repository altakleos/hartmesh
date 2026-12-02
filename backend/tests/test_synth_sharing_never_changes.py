"""Whether a synth is private or shared is written once, at creation, and nothing changes it.

One private and one shared synth go through every action that applies to them:
rename, pause, resume, adopt, sharing with and removing each person, the bulk
action, hand-over, an administrator's assignment and change of owner, the account
turned off and on, the operator's ``assign-owner`` and clearing the memory. After
each step both still hold what creation wrote, no statement wrote the column, and
no person holds a right on either Home. Every action refused on the private synth
leaves it exactly as it was.
"""

import argparse
import ast
import re
import typing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from _conversation_people_test_support import PERMISSIONS
from _storage_spaces_test_support import operation
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import event, select
from test_agent_conversation_http import app_for
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_storage_spaces_attachments import ContainedProvider
from test_synth_account_commands import world as world
from test_synth_company import admin as admin

from app.gateway.agent_operator_owners import OperatorOwners
from app.gateway.refusals import refusal_handler
from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.spaces.model import SpaceGrantRow
from deerflow.spaces.attachments import SpaceAttachments
from deerflow.spaces.contract import PrincipalRef

PREFIX = "/api/agent-instances"
# A statement that sets the column, by the ORM or by hand, in any dialect's quoting.
WRITES_SHARING = re.compile(r'^\s*UPDATE\s+"?agent_instances"?\s+SET\s+(?:(?!\bWHERE\b).)*\bsharing\b', re.IGNORECASE | re.DOTALL)


async def call(world, monkeypatch, person, method, path, **options):  # noqa: F811 (shared fixture)
    """One request as this person's browser sends it; each app signs in its own person."""
    from app.gateway.routers import synth_files

    app = app_for(world.service, world.authority, None, monkeypatch, actor=PrincipalRef("human", person), permissions=PERMISSIONS)
    app.add_exception_handler(Refusal, refusal_handler)
    app.include_router(synth_files.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture", "csrf_token": "fixture"}) as client:
        return await client.request(method, PREFIX + path, headers={"X-CSRF-Token": "fixture"}, **options)


class Operator(OperatorOwners):
    """The provider's ``ai assign-owner`` on the test's storage, with its host already qualified."""

    def __init__(self, world):  # noqa: F811 (shared fixture)
        self.agents, self.files, self.repository = world.service, world.files, world.repo
        self.adapter = SimpleNamespace(host_id="test-host")
        self.config = SimpleNamespace(agents_api=SimpleNamespace(synths_per_user=5))

    async def _require_daemon(self):
        return None

    @staticmethod
    def _answer(command, note, **fields):
        return {"command": command, "note": note, **fields}


async def snapshot(world, agent):  # noqa: F811 (shared fixture)
    """Everything a refused action could have changed on a synth."""
    async with world.sf() as session:
        row = await session.get(AgentInstanceRow, agent.id)
        people = sorted((grant.user_id, grant.shared_by) for grant in await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == agent.id)))
        return (row.sharing, row.name, row.status, row.generation, row.owner_id, row.previous_owner_id, row.ownerless_reason, row.owner_set_how, row.definition_revision, people)


async def no_person_holds_a_right_on_the_homes(world, *agents):  # noqa: F811 (shared fixture)
    async with world.sf() as session:
        for agent in agents:
            holders = {(grant.principal_kind, grant.subject_id) for grant in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))}
            assert holders == {("nonhuman", agent.principal.subject_id)}, (agent.id, holders)


@pytest.mark.asyncio
async def test_no_action_turns_a_private_synth_shared_or_a_shared_one_private(world, admin, monkeypatch):  # noqa: F811 (shared fixture)
    owner, peer = world.owner, world.peer
    # Pausing stops the synth's workspace through these, as a qualified host does.
    monkeypatch.setattr(world.files, "attachments", SpaceAttachments(world.files, ContainedProvider()), raising=False)
    private, shared = await world.synth("private"), await world.synth("shared")
    created = {private.id: "private", shared.id: "shared"}
    written = []

    def watch(conn, cursor, statement, parameters, context, executemany):
        if WRITES_SHARING.search(statement):
            written.append(statement)

    engine = world.sf.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", watch)

    async def as_created(step):
        async with world.sf() as session:
            for instance_id, sharing in created.items():
                assert (await session.get(AgentInstanceRow, instance_id)).sharing == sharing, step
        assert written == [], (step, written)
        await no_person_holds_a_right_on_the_homes(world, private, shared)

    async def generation(agent):
        return (await world.row(agent)).generation

    async def refused_and_unchanged(step, person, method, path, *, status, reason, **options):
        before = await snapshot(world, private)
        answer = await call(world, monkeypatch, person, method, path, **options)
        assert (answer.status_code, answer.json().get("reason")) == (status, reason), (step, answer.text)
        assert await snapshot(world, private) == before, step

    try:
        await as_created("creation")
        for agent in (private, shared):
            renamed = await call(world, monkeypatch, owner, "PATCH", f"/{agent.id}", json={"generation": await generation(agent), "name": "Renamed"})
            assert renamed.status_code == 200 and renamed.json()["sharing"] == created[agent.id], renamed.text
            for change in ({"action": "suspend"}, {"action": "restore"}, {"action": "adopt", "brief": "Help the team.", "settings": {}}):
                body = {"operation_id": operation(), "generation": await generation(agent), **change}
                changed = await call(world, monkeypatch, owner, "POST", f"/{agent.id}/lifecycle", json=body)
                assert changed.status_code == 200 and changed.json()["instance"]["sharing"] == created[agent.id], (change, changed.text)
            # The body of a rename that also names the other kind is refused whole.
            other = "shared" if created[agent.id] == "private" else "private"
            assert (await call(world, monkeypatch, owner, "PATCH", f"/{agent.id}", json={"generation": await generation(agent), "name": "Other", "sharing": other})).status_code == 422
        await as_created("rename, pause, resume and adopt")

        # Sharing with each person and removing them, one by one and in bulk.
        for person in (peer, admin.id):
            assert (await call(world, monkeypatch, owner, "PUT", f"/{shared.id}/sharing/{person}")).json() == {"outcome": "done"}
            await refused_and_unchanged("share a private synth", owner, "PUT", f"/{private.id}/sharing/{person}", status=409, reason="synth-private")
            await refused_and_unchanged("unshare a private synth", owner, "DELETE", f"/{private.id}/sharing/{person}", status=409, reason="synth-private")
            assert (await call(world, monkeypatch, owner, "DELETE", f"/{shared.id}/sharing/{person}")).json() == {"outcome": "done"}
        await as_created("share and unshare each person")
        for change in ({"add": [peer, admin.id]}, {"remove": [peer, admin.id]}, {"add": [peer]}):
            before = await snapshot(world, private)
            results = (await call(world, monkeypatch, owner, "POST", "/sharing", json={"instance_ids": [private.id, shared.id], **change})).json()["results"]
            assert results[0] == {"instance_id": private.id, "outcome": "refused", "reason": "synth-private"}
            assert results[1]["outcome"] == "done", results
            assert await snapshot(world, private) == before
        await as_created("the bulk action")

        # Hand-over, then an administrator's change of owner back to the creator.
        await refused_and_unchanged("hand over a private synth", owner, "POST", f"/{private.id}/owner", json={"operation_id": operation(), "owner_id": peer}, status=409, reason="synth-private")
        handed = await call(world, monkeypatch, owner, "POST", f"/{shared.id}/owner", json={"operation_id": operation(), "owner_id": peer})
        assert handed.status_code == 200 and handed.json()["sharing"] == "shared", handed.text
        await as_created("hand-over")
        before = await snapshot(world, private)
        given = await call(world, monkeypatch, admin.id, "POST", "/company/owner", json={"operation_id": operation(), "instance_ids": [private.id, shared.id], "owner_id": owner})
        assert given.json()["results"] == [{"instance_id": private.id, "outcome": "refused", "reason": "unavailable"}, {"instance_id": shared.id, "outcome": "done"}], given.text
        assert await snapshot(world, private) == before
        await as_created("change of owner")

        # The owner's account turned off: the shared synth waits for an owner, the private one for its owner.
        assert (await world.disable())["verdict"] == "disabled"
        assert (await world.row(shared)).owner_id is None and (await world.row(private)).owner_id == owner
        await as_created("account turned off")
        before = await snapshot(world, private)
        given = await call(world, monkeypatch, admin.id, "POST", "/company/owner", json={"operation_id": operation(), "instance_ids": [private.id, shared.id], "owner_id": peer})
        assert given.json()["results"] == [{"instance_id": private.id, "outcome": "refused", "reason": "unavailable"}, {"instance_id": shared.id, "outcome": "done"}], given.text
        assert await snapshot(world, private) == before
        await as_created("an administrator's assignment")
        assert (await world.enable())["verdict"] == "enabled"
        await as_created("account turned on")

        # The operator's last resort: the shared synth has no owner again once its new owner is off.
        assert (await world.command.run("disable", account_id=peer))["verdict"] == "disabled"
        assert (await world.row(shared)).owner_id is None
        assigned = await Operator(world)._assign_owner(instance_id=shared.id, email="owner@example.com")
        assert assigned["verdict"] == "assigned"
        before = await snapshot(world, private)
        with pytest.raises(Exception, match="has an owner"):
            await Operator(world)._assign_owner(instance_id=private.id, email="colleague@example.com")
        assert await snapshot(world, private) == before
        assert (await world.command.run("enable", account_id=peer))["verdict"] == "enabled"
        await as_created("ai assign-owner")

        async with world.sf.kw["bind"].begin() as connection:
            await connection.run_sync(lambda sync: AgentMemoryRow.__table__.create(sync, checkfirst=True))
        for agent in (private, shared):
            cleared = await call(world, monkeypatch, owner, "DELETE", f"/{agent.id}/memory")
            assert cleared.status_code == 200, cleared.text
            # The owner's list of interrupted file changes, read with the accounts the product reads.
            listed = await call(world, monkeypatch, owner, "GET", f"/{agent.id}/files/recovery")
            assert (listed.status_code, listed.json()) == (200, {"operations": []}), listed.text
            accepted = await call(world, monkeypatch, owner, "POST", f"/{agent.id}/files/recovery", json={"operation_id": operation(), "generation": 1, "acknowledge_uncertain_outcome": True})
            assert (accepted.status_code, accepted.json()["reason"]) == (404, "not-found"), accepted.text
        await as_created("memory cleared")
    finally:
        event.remove(engine, "before_cursor_execute", watch)


BACKEND = Path(__file__).resolve().parents[1]


def _writes_of_the_column(tree):
    """Each place a module sets ``sharing`` on a row: an assignment, a constructor or ``values()``, or SQL text."""
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
        while targets:
            target = targets.pop()
            if isinstance(target, (ast.Tuple, ast.List)):
                targets.extend(target.elts)
            elif isinstance(target, ast.Attribute) and target.attr == "sharing":
                yield node.lineno
        if isinstance(node, ast.Call) and any(keyword.arg == "sharing" for keyword in node.keywords):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else None
            if called in ("values", "AgentInstanceRow", "update", "insert"):
                yield node.lineno
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and WRITES_SHARING.search(node.value):
            yield node.lineno


def test_only_creation_and_the_upgrade_write_whether_a_synth_is_private_or_shared():
    """A search of every module of the backend but its tests, so that a new writer fails here."""
    found = set()
    for path in BACKEND.rglob("*.py"):
        relative = path.relative_to(BACKEND)
        if relative.parts[0] in ("tests", ".venv") or "node_modules" in relative.parts:
            continue
        for line in _writes_of_the_column(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            found.add((relative.as_posix(), line))
    places = {path for path, _line in found}
    assert places == {"packages/harness/deerflow/agent_instances/service.py", "packages/harness/deerflow/persistence/migrations/versions/0059_synths.py"}, sorted(found)
    # In the service, the one write is the new row of a creation.
    service = BACKEND / "packages/harness/deerflow/agent_instances/service.py"
    lines = service.read_text(encoding="utf-8").splitlines()
    assert [lines[line - 1].strip() for path, line in sorted(found) if path.endswith("service.py")] == ["row = AgentInstanceRow("]


def test_the_scan_finds_each_form_of_a_write():
    for source in ("row.sharing = 'shared'", "row.name, row.sharing = 'x', 'shared'", "AgentInstanceRow(id='x', sharing='shared')", "update(AgentInstanceRow).values(sharing='private')", "text('UPDATE agent_instances SET sharing = :s')"):
        assert list(_writes_of_the_column(ast.parse(source))), source
    for source in ("view = {'sharing': row.sharing}", "service.create(sharing=body.sharing)", "dict(sharing=row.sharing)", "row.sharing == 'shared'", "counts[row.sharing] += 1"):
        assert not list(_writes_of_the_column(ast.parse(source))), source


def _fields(annotation, seen):
    """Every field name of a request body, through lists, unions and nested models."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation in seen:
            return
        seen.add(annotation)
        for name, field in annotation.model_fields.items():
            yield name
            yield from _fields(field.annotation, seen)
    for argument in typing.get_args(annotation):
        yield from _fields(argument, seen)


def test_only_the_create_body_carries_whether_a_synth_is_private_or_shared():
    """Every route of the Gateway, its body and its query, and every option of the operator's commands."""
    from app.gateway.agent_instances import _parser
    from app.gateway.app import create_app

    carriers = set()
    for route in create_app().routes:
        if not isinstance(route, APIRoute):
            continue
        names = {param.name for param in route.dependant.query_params}
        for param in route.dependant.body_params:
            names |= {param.name, *_fields(param.field_info.annotation, set())}
        if "sharing" in names:
            carriers |= {(method, route.path) for method in route.methods}
    assert carriers == {("POST", "/api/agent-instances")}
    [verbs] = [action for action in _parser()._actions if isinstance(action, argparse._SubParsersAction)]
    options = {(command, action.dest) for command, parser in verbs.choices.items() for action in parser._actions}
    assert options and not {pair for pair in options if "sharing" in pair[1] or "private" in pair[1] or "shared" in pair[1]}


def test_the_watch_sees_a_write_of_the_column():
    """So that an empty list of writes above means that nothing wrote it."""
    for statement in ("UPDATE agent_instances SET sharing=? WHERE agent_instances.id = ?", 'UPDATE "agent_instances" SET name=$1, sharing=$2 WHERE "agent_instances".id = $3'):
        assert WRITES_SHARING.search(statement)
    for statement in ("UPDATE agent_instances SET name=? WHERE agent_instances.sharing = ?", "INSERT INTO agent_instances (id, sharing) VALUES (?, ?)"):
        assert not WRITES_SHARING.search(statement)
