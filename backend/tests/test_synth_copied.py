"""A shared copy of a private synth: what it takes along, and that nothing says where it came from."""

import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversations import conversations
from test_agent_instances import instances as instances
from test_agent_instances import pending_creation, request_app, share
from test_job_catalog import FILE
from test_job_catalog import opened as opened
from test_job_catalog import pack as pack
from test_synth_account_commands import world as world
from test_synth_company import Browser
from test_synth_company import account_storage as account_storage
from test_synth_company import admin as admin
from test_synth_company import seated_accounts as seated_accounts
from test_synth_job_kept import FIRST, FULL, OWN_NEEDS, PATH, TIME, add_kept, body, browser, by_hand, every_answer, kept, role
from test_synth_job_kept import listed as listed

from deerflow.config import agents_api_config
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow, AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow

pytestmark = pytest.mark.asyncio
ORIGINAL = "Damson ledger"


@pytest.fixture
def room(monkeypatch):
    limits = {"per_user": 10}
    monkeypatch.setattr(agents_api_config, "per_person_synth_limit", lambda: limits["per_user"])
    return limits


async def original(client, **changes):
    """A private synth from a job, with a setting and an instruction of its owner's."""
    sent = {"name": ORIGINAL, "sharing": "private", "brief": "Keep my own secret.", "settings": {"description": "Mine", "model": "own-model"}, **changes}
    answer = await client.post(PATH, json=await body(client, **sent))
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def copied(instance_id, **changes):
    return by_hand(name="Shared helper", brief="Count the trees for everybody.", copy_of=instance_id, **changes)


async def stored(sf, model, key):
    async with sf() as session:
        return await session.get(model, key)


async def everything(sf):
    """Every row of every table, as text."""

    async with sf() as session:
        connection = await session.connection()
        names = await connection.run_sync(lambda sync: sa.inspect(sync).get_table_names())
        return {(name, str(tuple(row))) for name in names for row in await session.execute(sa.text(f'SELECT * FROM "{name}"'))}


def files(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file() and not path.name.startswith(("test.db", "spaces.db")) and path.suffix not in {".db", ".sqlite", ".db-wal", ".db-shm"}}


async def test_it_takes_along_the_brief_that_is_sent_the_needs_and_the_provider_s_settings(listed, instances, room):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client:
        first = await original(client)
        before = (await stored(sf, AgentInstanceRow, first)).updated_at
        answer = await client.post(PATH, json=copied(first))
        assert answer.status_code == 201, answer.text
        copy = answer.json()
        assert (copy["name"], copy["sharing"], copy["status"], copy["owner_id"]) == ("Shared helper", "shared", "active", "alice")
        # What is not offered here stays with the copy, too, and is not shown.
        # A copy takes what the job asks for, and nothing of the other's first conversation.
        assert (await client.get(f"{PATH}/{copy['id']}")).json()["job"] == {"needs": FULL["needs"][:2], "first": None, "conversation": None, "given": {}, "hidden": False}

    taken = await agents.definition(actor=ALICE, instance_id=copy["id"])
    assert taken.soul == "Count the trees for everybody."
    assert (taken.config["skills"], taken.config["description"], taken.config["model"]) == (["data-analysis"], "", None)
    assert taken.config["work_policy"]["responsibilities"][0]["key"] == "ripe"
    old, new = await kept(sf, first), await kept(sf, copy["id"])
    assert (new.needs, new.skills, new.work_policy) == (old.needs, old.skills, old.work_policy) and new.needs == FULL["needs"]
    assert (new.job_id, new.title, new.text, new.first, new.first_thread_id, new.given, new.hidden_at) == (None,) * 7
    assert old.first == FULL["first"] and (await stored(sf, AgentInstanceRow, first)).updated_at == before
    assert (await stored(sf, AgentInstanceRow, first)).sharing == "private"
    assert await role(agents, ALICE, copy["id"]) is None


async def test_skills_the_owner_chose_since_stay_behind(listed, instances, room):
    agents, *_rest = await conversations(instances)
    async with browser(agents) as client:
        first = await original(client, settings={"skills": [], "work_policy": None})
        copy = (await client.post(PATH, json=copied(first))).json()["id"]
    config = (await agents.definition(actor=ALICE, instance_id=copy)).config
    assert config["skills"] == ["data-analysis"] and config["work_policy"] is not None


@pytest.mark.parametrize(("needs", "taken"), [(OWN_NEEDS, [{"file", "for"}, {"service"}]), ([{"time": f"every {TIME}"}], None), (None, None)], ids=["three", "only a time", "none"])
async def test_a_time_stays_behind_and_the_other_needs_of_own_words_go_along(listed, instances, room, needs, taken):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client:
        first = (await client.post(PATH, json=by_hand(sharing="private", needs=needs))).json()["id"]
        copy = (await client.post(PATH, json=copied(first))).json()["id"]
    row = await kept(sf, copy)
    assert (row and [need.keys() for need in row.needs]) == taken
    # As in every creation without a job.
    assert (await agents.definition(actor=ALICE, instance_id=copy)).config["skills"] is None


async def test_no_table_file_log_or_answer_says_where_it_came_from(listed, instances, room, tmp_path, monkeypatch, caplog):
    agents, _authority, _threads, sf = await conversations(instances)
    caplog.set_level(logging.DEBUG)
    async with browser(agents) as client:
        first = await original(client)
        row = await stored(sf, AgentInstanceRow, first)
        traces = [first, ORIGINAL, row.home_id, row.creation_id, row.definition_revision, "Keep my own secret", FIRST]
        rows, written = await everything(sf), files(tmp_path)
        caplog.clear()
        sent = copied(first)
        copy = (await client.post(PATH, json=sent)).json()["id"]
        assert (await client.post(PATH, json=sent)).json()["id"] == copy
        new_rows = await everything(sf) - rows
        new_files = [content for path, content in files(tmp_path).items() if written.get(path) != content]
        logged = [record.getMessage() for record in caplog.records if record.name.startswith(("app", "deerflow"))]
    assert any(name == "agent_instances" and copy in text for name, text in new_rows)
    assert (await stored(sf, AgentInstanceRow, copy)).creation_request == {name: sent[name] for name in ("name", "sharing", "brief")}
    for trace in traces:
        assert not [name for name, text in new_rows if trace in text], trace
        assert not [content for content in new_files if trace.encode() in content], trace
        assert not [line for line in logged if trace in line], trace

    await share(agents, SimpleNamespace(id=copy, owner_id="alice"), BOB)
    async with browser(agents, BOB) as colleague:
        answers = await every_answer(colleague, copy)
        del answers[f"{PATH}/roles"]
        assert copy in answers[PATH]
        assert not [(trace, path) for trace in [*traces, '"job"'] for path, text in answers.items() if trace in text]
        assert (await colleague.get(f"{PATH}/{first}")).status_code == 404


async def test_an_administrator_finds_the_copy_and_nothing_of_the_first_one(listed, world, admin, room, monkeypatch):
    first = await world.synth("private")
    await add_kept(world.sf, first.id)
    made = await Browser(world, monkeypatch, world.owner).call("POST", "", json=copied(first.id))
    assert made.status_code == 201, made.text
    copy = made.json()["id"]
    assert (await kept(world.sf, copy)).needs
    # The person who asks is the one of the browser made last.
    reader = Browser(world, monkeypatch, admin.id)
    answers = [(await reader.call("GET", path)).text for path in ("", f"/{copy}", "/company", f"/company/{copy}", f"/{first.id}", f"/company/{first.id}")]
    assert copy in answers[2]
    assert not [word for word in (first.id, first.name, FIRST, FILE["file"]["en"], '"job"') if any(word in answer for answer in answers)]


async def test_the_same_request_again_is_the_same_copy_whatever_became_of_the_first_synth(listed, instances, room):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client:
        first = await original(client)
        sent = copied(first)
        copy = (await client.post(PATH, json=sent)).json()["id"]
        async with sf() as session, session.begin():
            (await session.get(AgentInstanceRow, first)).status = "deleted"
        again = await client.post(PATH, json=sent)
        assert (again.status_code, again.json()["id"]) == (201, copy)
        assert (await client.post(PATH, json={**sent, "brief": "Something else"})).status_code == 409
        assert (await client.post(PATH, json=copied(first))).status_code == 404


async def test_only_a_private_synth_of_one_s_own_is_copied(listed, instances, room):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client, browser(agents, BOB) as other:
        private = await original(client)
        shared = (await client.post(PATH, json=by_hand())).json()["id"]
        await share(agents, SimpleNamespace(id=shared, owner_id="alice"), BOB)
        unfinished = (await pending_creation(agents, sharing="private")).id
        unknown = await other.post(PATH, json=copied("0" * 32))
        somebody_else_s = await other.post(PATH, json=copied(private))
        assert unknown.status_code == 404 and (somebody_else_s.status_code, somebody_else_s.text) == (404, unknown.text)
        assert (await client.post(PATH, json=copied(unfinished))).status_code == 404
        answers = [await person.post(PATH, json=copied(shared)) for person in (client, other)]
        assert [(answer.status_code, answer.json()["reason"]) for answer in answers] == [(409, "not-private"), (403, "not-owner")]
        assert (await other.get(PATH)).json()["instances"][0]["id"] == shared and len((await other.get(PATH)).json()["instances"]) == 1


async def test_a_synth_that_is_being_deleted_is_not_copied_and_a_paused_one_is(listed, instances, room):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client:
        first = await original(client)
        async with sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, first)
            row.status = "suspended"
            operation_row = AgentLifecycleRow(
                instance_id=first,
                operation_id=operation(),
                actor_id="alice",
                generation=1,
                home_generation=1,
                home_id=row.home_id,
                request={"action": "delete"},
                attachment_ids=[],
                phase="pending",
                prior_status="active",
            )
            session.add(operation_row)
        refused = await client.post(PATH, json=copied(first))
        assert (refused.status_code, refused.json()["reason"]) == (409, "lifecycle-pending")
        async with sf() as session, session.begin():
            (await session.merge(operation_row)).phase = "abandoned"
        assert (await client.post(PATH, json=copied(first))).status_code == 201


async def test_whoever_may_not_create_a_synth_makes_no_copy(listed, instances, room):
    import httpx

    agents, *_rest = await conversations(instances)
    async with browser(agents) as client:
        first = await original(client)
        app = request_app(agents, permissions=("agents:read",))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as reader:
            assert (await reader.post(PATH, json=copied(first))).status_code == 403
        room["per_user"] = 1
        refused = await client.post(PATH, json=copied(first))
        assert (refused.status_code, refused.json()["reason"]) == (409, "synth-limit" if "allowed" in refused.json() else "synth-owner-limit")
        assert len((await client.get(PATH)).json()["instances"]) == 1


@pytest.mark.parametrize(
    "sent",
    [
        {"sharing": "private"},
        {"needs": OWN_NEEDS},
        {"job": {"id": "orchard", "digest": "0" * 64}},
        {"copy_of": "somewhere"},
    ],
)
async def test_what_does_not_go_with_a_copy_is_not_taken(listed, instances, sent):
    async with browser(instances[0]) as client:
        assert (await client.post(PATH, json={**copied("0" * 32), **sent})).status_code == 422


async def test_memory_stays_where_it_is(listed, instances, room):
    agents, _authority, _threads, sf = await conversations(instances)
    async with sf.kw["bind"].begin() as connection:
        for row in (AgentMemoryRow, MemoryItemRow):
            await connection.run_sync(row.__table__.create, checkfirst=True)
    async with browser(agents) as client:
        first = await original(client)
        async with sf() as session, session.begin():
            session.add(AgentMemoryRow(instance_id=first, epoch=1))
            now = datetime.now(UTC)
            session.add(MemoryItemRow(instance_id=first, user_id="", agent_name="", id="mine", text="Mine", same="", category="context", confidence=1, revision=1, made_at=now, used_at=now, data={}))
        copy = (await client.post(PATH, json=copied(first))).json()["id"]
    assert await stored(sf, AgentMemoryRow, copy) is None
    async with sf() as session:
        assert (await session.scalars(sa.select(MemoryItemRow.instance_id))).all() == [first]
    old, new = await stored(sf, AgentInstanceRow, first), await stored(sf, AgentInstanceRow, copy)
    assert old.home_id != new.home_id and json.loads(json.dumps(new.creation_request)).keys() == {"name", "sharing", "brief"}
