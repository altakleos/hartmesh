"""The card of a synth's first conversation: what its owner has given, and where it stands."""

from types import SimpleNamespace

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations
from test_agent_instances import instances as instances
from test_agent_instances import share
from test_job_catalog import opened as opened
from test_job_catalog import pack as pack
from test_synth_job_kept import FIRST, FULL, PATH, browser, by_hand, kept, made
from test_synth_job_kept import listed as listed

from deerflow.agent_instances import ownership
from deerflow.config import synth_start

pytestmark = pytest.mark.asyncio

EMPTY = {"conversation": None, "given": {}, "hidden": False}


async def a_synth(instances):
    agents, authority, _threads, sf = await conversations(instances)
    synth = await made(agents)
    return agents, authority, sf, synth


async def talk(authority, synth_id, person=ALICE):
    thread_id = operation()
    await authority.create(actor=person, instance_id=synth_id, thread_id=thread_id, creation_id=operation())
    return thread_id


async def card(client, synth_id):
    return (await client.get(f"{PATH}/{synth_id}")).json()["job"]


async def test_the_first_conversation_is_kept_once(listed, instances):
    agents, authority, _sf, synth = await a_synth(instances)
    first, second = await talk(authority, synth.id), await talk(authority, synth.id)
    async with browser(agents) as client:
        assert await card(client, synth.id) == {"needs": FULL["needs"][:2], "first": FULL["first"], **EMPTY}
        where = f"{PATH}/{synth.id}/job/conversation"
        for thread_id in (first, second):
            answer = await client.put(where, json={"thread_id": thread_id})
            assert (answer.status_code, answer.json()) == (200, {"conversation": first})
        assert (await card(client, synth.id))["conversation"] == first


async def test_only_a_conversation_of_one_s_own_with_this_synth_counts(listed, instances, monkeypatch):
    monkeypatch.setattr(ownership.agents_api_config, "per_person_synth_limit", lambda: 10)
    agents, authority, sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        other = (await client.post(PATH, json=by_hand())).json()["id"]
    await share(agents, SimpleNamespace(id=synth.id, owner_id="alice"), BOB)
    elsewhere, colleagues = await talk(authority, other), await talk(authority, synth.id, BOB)
    async with browser(agents) as client:
        for thread_id in (elsewhere, colleagues, "nobody-has-this"):
            answer = await client.put(f"{PATH}/{synth.id}/job/conversation", json={"thread_id": thread_id})
            assert answer.status_code == 404, (thread_id, answer.text)
    assert (await kept(sf, synth.id)).first_thread_id is None


@pytest.mark.parametrize("thread_id", ["a\x00b", "a\nb"])
async def test_what_is_no_conversation_s_id_is_refused(listed, instances, thread_id):
    agents, _authority, sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        assert (await client.put(f"{PATH}/{synth.id}/job/conversation", json={"thread_id": thread_id})).status_code == 422
    assert (await kept(sf, synth.id)).first_thread_id is None


async def test_after_the_first_conversation_is_deleted_the_next_one_takes_its_place(listed, instances, monkeypatch):
    agents, authority, threads, sf = await conversations(instances)
    needs = [{"file": "A seed list", "for": "message"}, {"file": "A plan", "for": "library"}]
    async with browser(agents) as client:
        synth = SimpleNamespace(id=(await client.post(PATH, json=by_hand(needs=needs))).json()["id"])
    first = await talk(authority, synth.id)
    async with browser(agents) as client:
        where = f"{PATH}/{synth.id}/job/conversation"
        await client.put(where, json={"thread_id": first})
        for number, name in enumerate(["seeds.csv", "plan.pdf"]):
            assert (await client.put(f"{PATH}/{synth.id}/job/files/{number}", json={"name": name})).status_code == 204
        app = app_for(agents, authority, threads, monkeypatch, actor=ALICE)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as deleting:
            assert (await deleting.delete(f"/api/threads/{first}")).status_code == 200
        # Nobody has the message's file while no conversation does.
        shown = await card(client, synth.id)
        assert (shown["conversation"], shown["given"]) == (None, {"1": "plan.pdf"})
        assert (await client.put(where, json={"thread_id": first})).status_code == 404
        second = await talk(authority, synth.id)
        assert (await client.put(where, json={"thread_id": second})).json() == {"conversation": second}
        shown = await card(client, synth.id)
        # The file for the message went with the deleted chat; the library's is still there.
        assert (shown["conversation"], shown["given"]) == (second, {"1": "plan.pdf"})


async def test_the_longest_path_the_library_takes_can_be_noted(listed, instances):
    agents, authority, sf, synth = await a_synth(instances)
    path = "/".join(["x" * 200] * 4 + ["y" * 220])
    assert len(path) == 1024
    async with browser(agents) as client:
        await client.put(f"{PATH}/{synth.id}/job/conversation", json={"thread_id": await talk(authority, synth.id)})
        assert (await client.put(f"{PATH}/{synth.id}/job/files/0", json={"name": path})).status_code == 204
    assert (await kept(sf, synth.id)).given == {"0": path}


async def test_a_file_is_noted_and_taken_back(listed, instances):
    agents, authority, _sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        await client.put(f"{PATH}/{synth.id}/job/conversation", json={"thread_id": await talk(authority, synth.id)})
        where = f"{PATH}/{synth.id}/job/files/0"
        assert (await client.put(where, json={"name": "plan.pdf"})).status_code == 204
        assert (await card(client, synth.id))["given"] == {"0": "plan.pdf"}
        assert (await client.put(where, json={"name": "plans/new plan.pdf"})).status_code == 204
        assert (await card(client, synth.id))["given"] == {"0": "plans/new plan.pdf"}
        assert (await client.delete(where)).status_code == 204
        assert (await card(client, synth.id))["given"] == {}


@pytest.mark.parametrize("name", ["", "x" * 1025, "a\x00b", "a\nb", "gpj.\u202eexe"])
async def test_what_is_no_file_s_name_is_not_noted(listed, instances, name):
    agents, _authority, sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        assert (await client.put(f"{PATH}/{synth.id}/job/files/0", json={"name": name})).status_code == 422
    assert (await kept(sf, synth.id)).given is None


async def test_only_a_file_the_job_asks_for_can_be_given(listed, instances):
    agents, _authority, sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        hand_made = (await client.post(PATH, json=by_hand())).json()["id"]
        # The job asks for one file; its other needs are services.
        for where in (f"{PATH}/{synth.id}/job/files/1", f"{PATH}/{hand_made}/job/files/0"):
            assert (await client.put(where, json={"name": "plan.pdf"})).status_code == 404
        assert (await client.put(f"{PATH}/{hand_made}/job/hidden")).status_code == 404
    assert (await kept(sf, synth.id)).given is None


async def test_it_is_put_away_for_good(listed, instances):
    agents, _authority, sf, synth = await a_synth(instances)
    async with browser(agents) as client:
        assert (await client.put(f"{PATH}/{synth.id}/job/hidden")).status_code == 204
        once = (await kept(sf, synth.id)).hidden_at
        assert (await client.put(f"{PATH}/{synth.id}/job/hidden")).status_code == 204
        assert (await card(client, synth.id))["hidden"] is True
    assert once is not None and (await kept(sf, synth.id)).hidden_at == once


def saves(synth_id, thread_id):
    base = f"{PATH}/{synth_id}/job"
    return (
        ("PUT", f"{base}/conversation", {"json": {"thread_id": thread_id}}),
        ("PUT", f"{base}/files/0", {"json": {"name": "plan.pdf"}}),
        ("DELETE", f"{base}/files/0", {}),
        ("PUT", f"{base}/hidden", {}),
    )


def untouched(row):
    return (row.first, row.first_thread_id, row.given, row.hidden_at) == (FULL["first"], None, None, None)


async def test_nobody_but_the_owner_saves_anything(listed, instances):
    agents, authority, sf, synth = await a_synth(instances)
    thread_id = await talk(authority, synth.id)
    async with browser(agents, BOB) as client:
        for method, where, sent in saves(synth.id, thread_id):
            assert (await client.request(method, where, **sent)).status_code == 404, where
    await share(agents, SimpleNamespace(id=synth.id, owner_id="alice"), BOB)
    async with browser(agents, BOB) as client:
        for method, where, sent in saves(synth.id, await talk(authority, synth.id, BOB)):
            answer = await client.request(method, where, **sent)
            assert answer.status_code in (403, 409) and FIRST not in answer.text, (where, answer.text)
    assert untouched(await kept(sf, synth.id))


async def test_closed_the_addresses_are_unknown(listed, instances, monkeypatch):
    agents, authority, sf, synth = await a_synth(instances)
    thread_id = await talk(authority, synth.id)
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    async with browser(agents) as client:
        for method, where, sent in (*saves(synth.id, thread_id), ("PUT", f"{PATH}/{synth.id}/job/files/0", {"json": {}})):
            answer = await client.request(method, where, **sent)
            assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"}), where
        # Nothing about them shows: not the method they take, nor how they read a body.
        for method, where, _sent in saves(synth.id, thread_id):
            for asked, sent in (("GET", {}), (method, {"content": "{", "headers": {"content-type": "application/json"}})):
                answer = await client.request(asked, where, **sent)
                assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"}), (asked, where)
    assert untouched(await kept(sf, synth.id))
