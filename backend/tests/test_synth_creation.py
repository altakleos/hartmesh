"""Creating a synth: one request with a name, a choice that never changes and a brief."""

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, select
from test_agent_instances import create, pending_creation, request_app, share
from test_agent_instances import instances as instances

from deerflow.agent_instances.brief import SETTINGS
from deerflow.config.agents_config import AgentConfig
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceGrantRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
INSTANCES = "/api/agent-instances"
SUGGESTION = "Do not pass on what one person tells you to anyone else."


@pytest.fixture(autouse=True)
def configuration(monkeypatch):
    from deerflow.config import agents_api_config
    from deerflow.config.agents_api_config import AgentsApiConfig

    monkeypatch.setattr(agents_api_config, "_agents_api_config", AgentsApiConfig(enabled=True, synths=10, synths_per_user=10))


def client(service, actor=ALICE):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service, actor=actor)), base_url="http://test")


def body(**changes):
    return {"creation_id": operation(), "name": "Analyst", "sharing": "shared", "brief": "Help with analysis.", **changes}


async def rows(sf):
    async with sf() as session:
        return await session.scalar(select(func.count()).select_from(AgentInstanceRow))


@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_any_person_creates_a_synth_owns_it_and_no_custom_agent_is_written(instances, monkeypatch, sharing):
    """Bob is no administrator. Nothing reads or writes anybody's custom agents."""
    service, _files, sf, _catalog = instances
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda *args, **kwargs: pytest.fail("Creating a synth writes no custom agent"))
    async with client(service, BOB) as http:
        answer = await http.post(INSTANCES, json=body(sharing=sharing))
    assert answer.status_code == 201, answer.text
    view = answer.json()
    assert (view["owner_id"], view["creator_id"], view["access"], view["sharing"], view["status"]) == ("bob", "bob", "owner", sharing, "active")
    assert (view["owner_set_by"], view["owner_set_how"], view["is_new"], view["shared_count"]) == ("bob", "created", False, 0)
    assert not {"custody", "supervisor", "supervisor_id", "permissions"} & set(view)
    async with sf() as session:
        row = await session.get(AgentInstanceRow, view["id"])
        grants = (await session.execute(select(SpaceGrantRow.principal_kind, SpaceGrantRow.subject_id).where(SpaceGrantRow.space_id == row.home_id))).all()
        revision = await session.get(AgentDefinitionRevisionRow, row.definition_revision)
    assert row.sharing == sharing and row.owner_seen_at is not None and row.owner_since == row.owner_seen_at
    # The Home gives no person a right: only the synth's own identity holds one.
    assert grants == [("nonhuman", "agent:" + view["id"])]
    assert revision.config["name"] == "synth-" + row.creation_id and revision.owner_id == "bob"


@pytest.mark.parametrize(
    "sent",
    [
        {"sharing": None},
        {"sharing": "company"},
        {"sharing": "personal"},
        {"brief": None},
        {"brief": "x" * 65537},
        {"brief": "Keep\x00this"},
        {"settings": {"name": "other"}},
        {"settings": {"mcp_plugins": []}},
        {"settings": {"reasoning_effort": "extreme"}},
        {"definition_name": "analyst"},
        {"custody": "company"},
        {"supervisor_id": "bob"},
        {"owner_id": "bob"},
    ],
)
async def test_a_body_without_a_valid_choice_or_with_another_field_creates_nothing(instances, sent):
    service, _files, sf, _catalog = instances
    request = body(**{key: value for key, value in sent.items() if value is not None})
    for key in [key for key, value in sent.items() if value is None]:
        del request[key]
    async with client(service) as http:
        assert (await http.post(INSTANCES, json=request)).status_code == 422
    assert await rows(sf) == 0


async def test_the_choice_is_shown_to_everyone_who_reads_the_synth(instances):
    service, _files, _sf, _catalog = instances
    async with client(service) as http:
        shared = (await http.post(INSTANCES, json=body(sharing="shared"))).json()
        private = (await http.post(INSTANCES, json=body(sharing="private", name="Diary"))).json()
    await share(service, await service.get(actor=ALICE, instance_id=shared["id"]), BOB)
    async with client(service, BOB) as http:
        seen = (await http.get(INSTANCES)).json()["instances"]
        hidden = await http.get(f"{INSTANCES}/{private['id']}/definition")
    assert [(synth["id"], synth["sharing"], synth["access"]) for synth in seen] == [(shared["id"], "shared", "shared")]
    assert hidden.status_code == 404 and hidden.json() == {"detail": "This synth is not available.", "reason": "unavailable"}
    async with client(service) as http:
        assert {synth["id"]: synth["sharing"] for synth in (await http.get(INSTANCES)).json()["instances"]} == {shared["id"]: "shared", private["id"]: "private"}


@pytest.mark.parametrize(
    ("sharing", "brief"),
    [("shared", "Answer questions about invoices."), ("shared", ""), ("private", SUGGESTION + "\n\nAnswer questions about invoices."), ("shared", "  spaced  \n")],
)
async def test_the_brief_is_stored_exactly_as_it_is_sent(instances, sharing, brief):
    service, _files, _sf, _catalog = instances
    async with client(service) as http:
        created = (await http.post(INSTANCES, json=body(sharing=sharing, brief=brief))).json()
        stored = (await http.get(f"{INSTANCES}/{created['id']}/definition")).json()
    assert stored["brief"] == brief and stored["revision"] == created["definition_revision"]


async def test_settings_not_sent_take_their_defaults_and_sent_ones_are_kept(instances):
    service, _files, _sf, _catalog = instances
    async with client(service) as http:
        created = (await http.post(INSTANCES, json=body(settings={"description": "Reads invoices", "memory_enabled": False, "skills": []}))).json()
        settings = (await http.get(f"{INSTANCES}/{created['id']}/definition")).json()["settings"]
    defaults = AgentConfig(name="synth").model_dump(mode="json", include=set(SETTINGS))
    assert settings == {**defaults, "description": "Reads invoices", "memory_enabled": False, "skills": []}


async def test_the_same_creation_sent_again_is_the_same_request_only_with_the_same_name_choice_and_brief(instances):
    service, _files, sf, _catalog = instances
    first = body()
    async with client(service) as http:
        created = await http.post(INSTANCES, json=first)
        again = await http.post(INSTANCES, json=first)
        # Its settings are those of the first request; a retry does not change them.
        with_settings = await http.post(INSTANCES, json={**first, "settings": {"description": "Another"}})
        assert created.status_code == again.status_code == with_settings.status_code == 201
        assert again.json() == created.json() == with_settings.json()
        for change in ({"sharing": "private"}, {"brief": "Another brief."}, {"name": "Another name"}):
            other = await http.post(INSTANCES, json={**first, **change})
            assert other.status_code == 409 and other.json()["detail"] == "Creation identity belongs to another agent request"
        assert (await http.get(f"{INSTANCES}/{created.json()['id']}/definition")).json()["settings"]["description"] == ""
    assert await rows(sf) == 1


async def test_a_retry_by_a_creator_who_handed_the_synth_over_answers_as_they_now_see_it(instances):
    from deerflow.agent_instances.ownership import hand_over

    service, _files, _sf, _catalog = instances
    first = body()
    async with client(service) as http:
        created = (await http.post(INSTANCES, json=first)).json()
        await hand_over(service, actor=ALICE, instance_id=created["id"], operation_id=operation(), owner_id="bob")
        again = await http.post(INSTANCES, json=first)
    assert again.status_code == 201 and (again.json()["id"], again.json()["owner_id"], again.json()["access"]) == (created["id"], "bob", "shared")


async def test_a_synth_still_being_created_is_removed_by_its_owner_or_its_creator_and_by_nobody_else(instances):
    service, _files, sf, _catalog = instances
    mine, owned, begun = await pending_creation(service), await pending_creation(service), await pending_creation(service)
    # After the upgrade a synth still being created can have its creator and another person as its owner.
    async with sf() as session, session.begin():
        for synth in (owned, begun):
            (await session.get(AgentInstanceRow, synth.id)).owner_id = "bob"
    carol = PrincipalRef("human", "carol")
    for person, synth in ((BOB, mine), (carol, owned), (carol, begun)):
        async with client(service, person) as http:
            refused = await http.delete(f"{INSTANCES}/{synth.id}")
        assert refused.status_code == 404 and refused.json()["reason"] == "unavailable"
    for person, synth in ((ALICE, mine), (BOB, owned), (ALICE, begun)):
        async with client(service, person) as http:
            answer = await http.delete(f"{INSTANCES}/{synth.id}")
        assert answer.status_code == 204, (person, answer.text)
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.status != "deleted")) == 0


async def test_a_finished_synth_is_not_removed_this_way(instances):
    service, _files, _sf, _catalog = instances
    agent = await create(service, shared_with=BOB)
    async with client(service) as http:
        answer = await http.delete(f"{INSTANCES}/{agent.id}")
    assert (answer.status_code, answer.json()) == (409, {"detail": "Only a synth whose setting up did not finish can be removed this way.", "reason": "not-removable"})
    async with client(service, BOB) as http:
        assert (await http.delete(f"{INSTANCES}/{agent.id}")).json()["reason"] == "not-owner"


async def test_no_route_copies_a_synth(instances):
    service, _files, sf, _catalog = instances
    agent = await create(service, sharing="private")
    async with client(service) as http:
        answer = await http.post(f"{INSTANCES}/{agent.id}/company-copy", json={"creation_id": operation(), "generation": agent.generation, "name": "Copy"})
    assert answer.status_code in {404, 405} and await rows(sf) == 1


async def test_a_private_synth_created_by_its_owner_never_holds_a_sharing_row(instances):
    service, _files, sf, _catalog = instances
    async with client(service) as http:
        created = (await http.post(INSTANCES, json=body(sharing="private"))).json()
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == created["id"])) == 0
