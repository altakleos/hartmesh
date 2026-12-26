"""A synth keeps the job it was made from: whoever reads it, whatever happens to the list or to its owner."""

import json
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations
from test_agent_instances import create, pending_creation, request_app, share
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_job_catalog import FILE, OFFERED, UNTESTED, job, new, service, words, write_list
from test_job_catalog import opened as opened
from test_job_catalog import pack as pack
from test_synth_account_commands import world as world
from test_synth_company import admin as admin
from test_tenant_bundle import _role

from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import AgentConflict
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.config.app_config import AppConfig
from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.skills.types import SkillCategory

pytestmark = pytest.mark.asyncio
PATH = "/api/agent-instances"
# Each stands in one kind of private field and nowhere else.
FIRST, NEED, TIME = "quince-first", "medlar-need", "damson-time"
POLICY = {"enabled": True, "responsibilities": [{"key": "ripe", "label": "Ripe fruit"}]}
FULL = job(
    needs=[FILE, service(**{"with": words(f"Reads the {NEED}.")}), service(UNTESTED)],
    first=words(f"Here is the plan {FIRST}: "),
    skills=["data-analysis", "no-such-skill"],
    work_policy=POLICY,
)
OWN_NEEDS = [{"file": f"The {NEED} list", "for": "library"}, {"service": OFFERED}, {"time": f"every {TIME}"}]


def _row():
    from deerflow.persistence.agent_instances.model import AgentInstanceJobRow

    return AgentInstanceJobRow


@pytest.fixture
def listed(opened, pack, monkeypatch):
    """The gate is open and the pack has a list; calling it writes another one."""
    from app.gateway.routers import agent_instances as routes
    from deerflow.agent_instances import roles
    from deerflow.agents.lead_agent import prompt

    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(pack)}, "ui": {"roles": [_role(id="analyst", skills=[])]}})
    monkeypatch.setattr(roles, "get_app_config", lambda: config)
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: config)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(service_catalog, "_current", load_service_pack(pack))
    monkeypatch.setattr(prompt, "get_enabled_skills_for_config", lambda config, user_id: [SimpleNamespace(name="data-analysis", category=SkillCategory.PUBLIC)])

    def write(*jobs):
        write_list(pack, new(*jobs))

    write(job("hives", first=words("Another beginning")), FULL)
    return write


def browser(agents, person=ALICE):
    app = request_app(agents, actor=person, permissions=("agents:read", "agents:write", "threads:read"))
    app.state.agent_conversations = AgentConversations(agents)
    app.state.agent_execution = SimpleNamespace(unverified=set())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def every_answer(client, *instance_ids):
    """What each route that reads synths says of these, by its path; the plain ones must answer."""
    from app.gateway.routers.agent_instances import router

    told = {}
    for path in sorted({route.path for route in router.routes if "GET" in route.methods and "{thread_id}" not in route.path}):
        for name in {path.replace("{instance_id}", instance_id) for instance_id in instance_ids}:
            answer = await client.get(name)
            told[name] = answer.text
            assert answer.status_code == 200 or not path.endswith(("agent-instances", "{instance_id}", "/definition", "/sharing", "/conversations")), (name, answer.text)
    return told


async def body(client, identifier="orchard", **changes):
    """What the page sends for this job as it reads it now."""
    found = next(entry for entry in (await client.get(f"{PATH}/roles")).json()["jobs"] if entry["id"] == identifier)
    return {"creation_id": operation(), "name": "Orchard helper", "sharing": "shared", "brief": found["instructions"]["en"], "job": {"id": identifier, "digest": found["digest"]}, **changes}


async def made(agents, **changes):
    async with browser(agents) as client:
        answer = await client.post(PATH, json=await body(client, **changes))
        assert answer.status_code == 201, answer.text
        return SimpleNamespace(id=answer.json()["id"], text=answer.text)


def by_hand(**changes):
    return {"creation_id": operation(), "name": "Orchard helper", "sharing": "shared", "brief": "Count the trees.", **changes}


async def kept(sf, instance_id=None):
    async with sf() as session:
        rows = list(await session.scalars(sa.select(_row())))
    return rows if instance_id is None else next((row for row in rows if row.instance_id == instance_id), None)


async def add_kept(sf, instance_id):
    """A job on a synth another helper made."""
    async with sf() as session, session.begin():
        session.add(
            _row()(
                instance_id=instance_id,
                title=words("Mind the orchard"),
                text=words("Says what is ripe"),
                needs=[FILE, {"time": f"every {TIME}"}],
                first=words(FIRST),
                first_thread_id="thread",
                given={"0": "plan.pdf"},
                hidden_at=sa.func.now(),
            )
        )


def private_part(row):
    return row.needs, row.first, row.first_thread_id, row.given, row.hidden_at


NEW_OWNER_S = ([FILE], None, None, None, None)
UNTOUCHED = {"conversation": None, "given": {}, "hidden": False}
NOTHING_GIVEN = {"first_conversation": None, "files_given": None, "card_hidden_at": None}


# --- creating ---------------------------------------------------------------


async def test_the_job_arrives_whole_and_the_released_answer_says_nothing_of_it(listed, instances):
    agents, _files, sf, _catalog = instances
    async with browser(agents) as client:
        without = (await client.post(PATH, json=by_hand())).json()
    synth = await made(agents, settings={"description": "Says what is ripe"})

    config = (await agents.definition(actor=ALICE, instance_id=synth.id)).config
    assert (config["skills"], config["description"]) == (["data-analysis"], "Says what is ripe")
    assert config["work_policy"]["responsibilities"][0]["key"] == "ripe"
    (row,) = await kept(sf)
    assert (row.instance_id, row.job_id, row.title, row.text) == (synth.id, "orchard", FULL["title"], FULL["text"])
    assert (row.needs, row.first) == (FULL["needs"], FULL["first"])
    assert row.skills == FULL["skills"] and row.work_policy["responsibilities"][0]["label"] == "Ripe fruit"
    assert (row.first_thread_id, row.given, row.hidden_at) == (None, None, None)
    assert json.loads(synth.text).keys() == without.keys()


async def test_what_the_person_chose_counts_before_what_the_job_brings(listed, instances):
    agents = instances[0]
    synth = await made(agents, settings={"skills": []})
    assert (await agents.definition(actor=ALICE, instance_id=synth.id)).config["skills"] == []


async def test_a_name_that_another_synth_has_is_no_obstacle(listed, instances):
    agents, *_rest = instances
    first, second = await made(agents), await made(agents)
    assert first.id != second.id
    assert [json.loads(synth.text)["name"] for synth in (first, second)] == ["Orchard helper"] * 2


@pytest.mark.parametrize("now", [[], [job("orchard", text=words("Says something else"))]], ids=["gone", "changed"])
async def test_the_same_request_again_is_the_same_synth_whatever_the_list_says_now(listed, instances, now):
    agents, _files, sf, _catalog = instances
    async with browser(agents) as client:
        sent = await body(client)
        first = await client.post(PATH, json=sent)
        before = vars((await kept(sf))[0]).copy()
        listed(*now)
        again = await client.post(PATH, json=sent)
        assert (again.status_code, again.json()["id"]) == (201, first.json()["id"])
    after = vars((await kept(sf))[0])
    assert {name: value for name, value in after.items() if name[0] != "_"} == {name: value for name, value in before.items() if name[0] != "_"}


async def test_a_creation_that_was_interrupted_is_finished_with_the_job_it_began_with(listed, instances, monkeypatch):
    agents, _files, sf, _catalog = instances
    async with browser(agents) as client:
        sent = await body(client)
        bind = agents._bind_home

        async def interrupted(actor, instance):
            raise OSError("interrupted")

        monkeypatch.setattr(agents, "_bind_home", interrupted)
        assert (await client.post(PATH, json=sent)).status_code >= 500
        monkeypatch.setattr(agents, "_bind_home", bind)
        listed()
        answer = await client.post(PATH, json=sent)
        assert (answer.status_code, answer.json()["status"]) == (201, "active")
    assert [row.title for row in await kept(sf)] == [FULL["title"]]


@pytest.mark.parametrize("other", ["another job", "no job", "needs instead"])
async def test_one_id_and_two_jobs_are_two_requests(listed, instances, other):
    agents = instances[0]
    async with browser(agents) as client:
        sent = await body(client)
        assert (await client.post(PATH, json=sent)).status_code == 201
        second = await body(client, "hives", creation_id=sent["creation_id"], brief=sent["brief"])
        if other != "another job":
            del second["job"]
        if other == "needs instead":
            second["needs"] = OWN_NEEDS
        assert (await client.post(PATH, json=second)).status_code == 409


async def test_a_creation_from_before_and_one_without_a_job_are_recognised_as_released(listed, instances):
    agents, _files, sf, _catalog = instances
    pending = await pending_creation(agents)
    async with sf() as session:
        from deerflow.persistence.agent_instances.model import AgentInstanceRow

        stored = await session.get(AgentInstanceRow, pending.id)
    sent = {"creation_id": stored.creation_id, **stored.creation_request}
    assert stored.creation_request.keys() == {"name", "sharing", "brief"}
    async with browser(agents) as client:
        answer = await client.post(PATH, json=sent)
        assert (answer.status_code, answer.json()["id"]) == (201, pending.id)
        without = await client.post(PATH, json=by_hand())
    async with sf() as session:
        assert (await session.get(AgentInstanceRow, without.json()["id"])).creation_request.keys() == {"name", "sharing", "brief"}
    assert await kept(sf) == []


CHANGED = {
    "gone": [],
    "its instructions": [{**FULL, "instructions": words("Count something else.")}],
    "its first message": [{**FULL, "first": words("Begin otherwise")}],
    "a service it needs is not offered any more": [FULL],
}


@pytest.mark.parametrize("change", CHANGED)
async def test_a_job_that_is_not_the_one_read_is_refused_and_nothing_is_made(listed, instances, monkeypatch, change):
    agents, _files, sf, _catalog = instances
    async with browser(agents) as client:
        sent = await body(client)
        listed(*CHANGED[change])
        if CHANGED[change] == [FULL]:
            monkeypatch.setattr(service_catalog, "_current", None)
        answer = await client.post(PATH, json=sent)
        assert (answer.status_code, answer.json()["reason"]) == (409, "job-changed")
        assert (await client.get(PATH, params={"include_provisioning": "true"})).json()["instances"] == []
    assert await kept(sf) == []


async def test_what_the_provider_keeps_to_itself_may_change_without_a_question(listed, instances):
    agents, _files, sf, _catalog = instances
    async with browser(agents) as client:
        sent = await body(client)
        listed({**FULL, "skills": []})
        assert (await client.post(PATH, json=sent)).status_code == 201
    assert [row.skills for row in await kept(sf)] == [[]]


# --- own words --------------------------------------------------------------


async def test_the_needs_of_own_words_are_kept_without_a_job(listed, instances):
    agents, _authority, _threads, sf = await conversations(instances)
    async with browser(agents) as client:
        sent = by_hand(needs=[*OWN_NEEDS, {"service": "never-offered"}])
        synth = (await client.post(PATH, json=sent)).json()
        assert (await client.post(PATH, json=sent)).json()["id"] == synth["id"]
        assert (await client.post(PATH, json={**sent, "needs": OWN_NEEDS})).status_code == 409
        shown = (await client.get(f"{PATH}/{synth['id']}")).json()["job"]
        assert (await client.post(PATH, json=by_hand(needs=[]))).status_code == 201
    (row,) = await kept(sf)
    assert (row.job_id, row.title, row.text, row.first, row.skills, row.work_policy) == (None,) * 6
    assert shown == {"needs": [{"file": {"en": f"The {NEED} list", "zh": f"The {NEED} list"}, "for": "library"}, {"service": OFFERED}, {"time": f"every {TIME}"}], "first": None, **UNTOUCHED}


@pytest.mark.parametrize(
    "sent",
    [
        {"job": "orchard"},
        {"job": {"id": "orchard"}},
        {"job": {"id": "orchard", "digest": "0" * 64, "title": words("My own words")}},
        {"job": {"id": "orchard", "digest": "0" * 64}, "needs": OWN_NEEDS},
        {"needs": [{"file": "A list"}]},
        {"needs": [{"file": "A list", "for": "ever"}]},
        {"needs": [{"file": "x" * 61, "for": "message"}]},
        {"needs": [{"file": " ", "for": "message"}]},
        {"needs": [{"file": "a\u202eb", "for": "message"}]},
        {"needs": [{"file": "a\U000e0049b", "for": "message"}]},
        {"needs": [{"time": "daily\u2060"}]},
        {"needs": [{"service": "Not An Id"}]},
        {"needs": [{"service": OFFERED, "with": words("In the provider's place")}]},
        {"needs": [{"time": "x" * 61}]},
        {"needs": [{"wish": "something"}]},
        {"needs": [{"time": "daily"}] * 5},
    ],
)
async def test_what_does_not_fit_is_not_taken(listed, instances, sent):
    async with browser(instances[0]) as client:
        assert (await client.post(PATH, json=by_hand(**sent))).status_code == 422


# --- who reads it -----------------------------------------------------------


async def test_only_the_owner_reads_needs_and_first_message(listed, instances, monkeypatch):
    agents, _authority, _threads, sf = await conversations(instances)
    monkeypatch.setattr(ownership.agents_api_config, "per_person_synth_limit", lambda: 10)
    synth = await made(agents)
    async with browser(agents) as client:
        own = (await client.post(PATH, json=by_hand(needs=OWN_NEEDS))).json()["id"]
        hand_made = (await client.post(PATH, json=by_hand())).json()["id"]
        detail = (await client.get(f"{PATH}/{synth.id}")).json()
        # A service that is not offered here is not shown, and is kept.
        assert detail["job"] == {"needs": FULL["needs"][:2], "first": FULL["first"], **UNTOUCHED}
        assert (await client.get(f"{PATH}/{hand_made}")).json()["job"] is None
    for instance_id in (synth.id, own):
        await share(agents, SimpleNamespace(id=instance_id, owner_id="alice"), BOB)

    async def read(person):
        """Every answer about these synths, by its path."""
        app = app_for(agents, AgentConversations(agents), None, monkeypatch, actor=person)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            told = await every_answer(client, synth.id, own)
            del told[f"{PATH}/roles"]  # The list itself, as everybody reads it who may create a synth.
            return told

    def found(answers, *words):
        return {(path, word) for path, text in answers.items() for word in words if word in text}

    detail, of_own_words = f"{PATH}/{synth.id}", f"{PATH}/{own}"
    assert found(await read(ALICE), FIRST, NEED, TIME) == {(detail, FIRST), (detail, NEED), (of_own_words, NEED), (of_own_words, TIME)}
    colleague = await read(BOB)
    assert found(colleague, FIRST, NEED, TIME, '"job"', "no-such-skill") == set()
    assert "Orchard helper" in colleague[detail]

    for instance_id in (synth.id, own):
        await ownership.hand_over(agents, actor=ALICE, instance_id=instance_id, operation_id=operation(), owner_id="bob")
    assert found(await read(BOB), FIRST, NEED, TIME) == {(detail, NEED), (of_own_words, NEED)}
    assert found(await read(ALICE), FIRST, NEED, TIME) == set()
    async with browser(agents, BOB) as client:
        assert (await client.get(detail)).json()["job"] == {"needs": FULL["needs"][:2], "first": None, **UNTOUCHED}


async def test_a_hand_over_while_the_synth_is_read_ends_what_the_former_owner_reads(listed, instances, monkeypatch):
    agents, _authority, _threads, sf = await conversations(instances)
    synth = await create(agents, custody="company", shared_with=BOB)
    await add_kept(sf, synth.id)
    handed = []

    async def hand_over_first(instance_id):
        if not handed:
            handed.append(instance_id)
            await ownership.hand_over(agents, actor=ALICE, instance_id=instance_id, operation_id=operation(), owner_id="bob")
        return SimpleNamespace(execution="ready", reason=None)

    monkeypatch.setattr(agents, "execution_probe", hand_over_first)
    async with browser(agents) as former, browser(agents, BOB) as owner:
        answer = await former.get(f"{PATH}/{synth.id}")
        assert answer.status_code == 200 and handed == [synth.id]
        assert answer.json()["job"] is None and FILE["file"]["en"] not in answer.text
        assert (await owner.get(f"{PATH}/{synth.id}")).json()["job"]["needs"] == FULL["needs"][:1]


async def test_an_administrator_reads_nothing_of_it(listed, world, admin):
    synth = await world.synth("shared", world.peer)
    await add_kept(world.sf, synth.id)
    answers = [(await admin.call("GET", path)).text for path in ("", f"/{synth.id}", "/company", f"/company/{synth.id}", f"/{synth.id}/people")]
    assert synth.id in answers[2]
    assert not [word for word in (FIRST, TIME, FILE["file"]["en"], '"job"', "Mind the orchard") if any(word in answer for answer in answers)]


# --- Telegram ---------------------------------------------------------------


async def role(agents, person, instance_id):
    from app.telegram_bots.roles import role_of

    return await role_of(SimpleNamespace(state=SimpleNamespace(agent_instances=agents)), person, instance_id)


async def reads_in(sf, person, locale):
    from deerflow.persistence.telegram_bots.model import TelegramPersonSettingsRow

    async with sf() as session, session.begin():
        await (await session.connection()).run_sync(TelegramPersonSettingsRow.__table__.create, checkfirst=True)
        values = {column.name: 0 for column in TelegramPersonSettingsRow.__table__.columns if not column.nullable and column.default is None and column.server_default is None}
        session.add(TelegramPersonSettingsRow(**{**values, "owner_user_id": person.subject_id, "timezone": "UTC", "locale": locale, "notify": "all", "quiet_enabled": False, "summary_enabled": False, "updated_at": sa.func.now()}))


async def test_telegram_shows_title_and_text_in_the_reader_s_language_to_everybody_with_access(listed, instances):
    agents, _files, sf, _catalog = instances
    synth = await made(agents)
    listed()  # What was kept counts, not today's list.
    await reads_in(sf, BOB, "zh-CN")
    assert await role(agents, BOB, synth.id) is None
    await share(agents, SimpleNamespace(id=synth.id, owner_id="alice"), BOB)
    assert await role(agents, ALICE, synth.id) == {"name": FULL["title"]["en"], "description": FULL["text"]["en"]}
    assert await role(agents, BOB, synth.id) == {"name": FULL["title"]["zh"], "description": FULL["text"]["zh"]}


async def test_telegram_shows_nothing_for_a_synth_made_by_hand_and_the_role_of_an_older_definition(listed, instances):
    from test_agent_instances import definition

    agents, _files, _sf, _catalog = instances
    listed(job("analyst"))
    older = await create(agents, snapshot=definition(name="analyst-1234abcd"))
    async with browser(agents) as client:
        hand_made, own = [(await client.post(PATH, json=by_hand(**sent))).json()["id"] for sent in ({}, {"needs": OWN_NEEDS})]
    assert (await role(agents, ALICE, older.id))["name"] == "Mind the orchard"
    assert (await role(agents, ALICE, hand_made), await role(agents, ALICE, own)) == (None, None)


# --- owners, and the end ----------------------------------------------------


async def test_another_owner_starts_without_the_former_one_s_words(listed, world, admin):
    given, assigned = await world.synth(), await world.synth()
    for synth in (given, assigned):
        await add_kept(world.sf, synth.id)
    from deerflow.spaces.contract import PrincipalRef

    await ownership.hand_over(world.service, actor=PrincipalRef("human", world.owner), instance_id=given.id, operation_id=operation(), owner_id=world.peer)
    assert (await admin.give(world.peer, assigned.id))[0]["outcome"] == "done"
    for synth in (given, assigned):
        row = await kept(world.sf, synth.id)
        assert private_part(row) == NEW_OWNER_S and row.title == words("Mind the orchard")


async def test_an_account_that_is_off_for_a_while_finds_everything_again(listed, world, admin):
    returned, taken = await world.synth(), await world.synth()
    for synth in (returned, taken):
        await add_kept(world.sf, synth.id)
    before = private_part(await kept(world.sf, returned.id))
    await world.disable()
    assert private_part(await kept(world.sf, returned.id)) == before
    assert (await admin.give(world.peer, taken.id))[0]["outcome"] == "done"
    await world.enable()
    assert await world.owners(returned) == (world.owner, None, None)
    assert private_part(await kept(world.sf, returned.id)) == before
    assert private_part(await kept(world.sf, taken.id)) == NEW_OWNER_S


@pytest.mark.parametrize("off_first", [True, False])
async def test_a_released_seat_takes_the_person_s_words_along(listed, world, off_first):
    shared, private = await world.synth("shared", world.peer), await world.synth("private")
    for synth in (shared, private):
        await add_kept(world.sf, synth.id)
    if off_first:
        await world.disable()
        await world.release()
    else:
        from datetime import UTC, datetime

        async with world.sf() as session, session.begin():
            await ownership.seat_released(session, await ownership.lock_synths_of(session, world.owner), world.owner, now=datetime.now(UTC))
            await ownership.forget(session, [private.id])
    assert private_part(await kept(world.sf, shared.id)) == NEW_OWNER_S
    assert await kept(world.sf, private.id) is None


async def test_it_goes_with_the_synth(listed, instances):
    agents, _authority, sf, lifecycle, *_rest = await lifecycle_fixture(instances)
    gone, stays = await create(agents), await create(agents)
    unfinished = [await pending_creation(agents), await pending_creation(agents, with_home=True)]
    for synth in (gone, stays, *unfinished):
        await add_kept(sf, synth.id)
    await lifecycle.change(actor=ALICE, instance_id=gone.id, expected_generation=gone.generation, operation_id=operation(), action="delete")
    for synth in unfinished:
        await agents.abandon_creation(synth.id)
    assert [row.instance_id for row in await kept(sf)] == [stays.id]


async def test_the_owner_s_export_holds_it_and_nobody_else_s_does(listed, instances, monkeypatch):
    from app.gateway import account_export

    agents, _files, sf, _catalog = instances
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)
    assert await account_export.synth_jobs_export_document("alice") is None
    synth = await made(agents)
    await share(agents, SimpleNamespace(id=synth.id, owner_id="alice"), BOB)
    assert await account_export.synth_jobs_export_document("alice") == [{"synth_id": synth.id, "synth_name": "Orchard helper", "title": FULL["title"], "text": FULL["text"], "needs": FULL["needs"], "first": FULL["first"], **NOTHING_GIVEN}]
    assert await account_export.synth_jobs_export_document("bob") is None


async def test_the_archive_names_the_file_only_when_there_is_something_in_it(tmp_path, monkeypatch):
    from test_account_export import PERSON_A, _archive, _Deployment

    from app.gateway import account_export

    empty = _archive(await _Deployment(tmp_path / "empty", monkeypatch).export(PERSON_A))
    assert "synth-jobs.json" not in empty and b"synth-jobs.json" not in empty["README.md"]
    rows = [{"synth_id": "s", "synth_name": "Orchard helper", "title": None, "text": None, "needs": [], "first": None}]

    async def jobs(user_id):
        return rows

    async def access(job):
        assert job.telegram_synths == {"s"}

    deployment = _Deployment(tmp_path / "with", monkeypatch)
    monkeypatch.setattr(account_export, "synth_jobs_export_document", jobs)
    monkeypatch.setattr(deployment.service, "_validate_synth_access", access)
    entries = _archive(await deployment.export(PERSON_A))
    assert json.loads(entries["synth-jobs.json"]) == rows and b"`synth-jobs.json`" in entries["README.md"]


# --- closed -----------------------------------------------------------------


async def test_closed_nothing_of_a_kept_job_is_read(listed, instances, monkeypatch):
    from app.gateway import account_export
    from deerflow.config import synth_start

    agents, _authority, _threads, sf = await conversations(instances)
    synth = await made(agents)
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sf)
    async with browser(agents) as client:
        assert "job" not in (await client.get(f"{PATH}/{synth.id}")).json()
        for sent in ({"job": None}, {"needs": None}, {"job": {"id": "orchard", "digest": "0" * 64}}):
            answer = await client.post(PATH, json=by_hand(**sent))
            ((field, value),) = sent.items()
            assert (answer.status_code, answer.json()) == (422, {"detail": [{"type": "extra_forbidden", "loc": ["body", field], "msg": "Extra inputs are not permitted", "input": value}]})
    assert await role(agents, ALICE, synth.id) is None
    assert await account_export.synth_jobs_export_document("alice") is None


async def test_the_service_refuses_what_another_request_began(listed, instances):
    """The same id in two hands at once: the second finds the first one's row and its digest."""
    agents = instances[0]
    async with browser(agents) as client:
        sent = await body(client)
    synth = await agents.create(actor=ALICE, **sent)
    assert (await agents.create(actor=ALICE, **sent)).id == synth.id
    with pytest.raises(AgentConflict):
        await agents.create(actor=ALICE, **{**sent, "job": {"id": "orchard", "digest": "0" * 64}})
