"""No answer about several synths, and no refusal, names a synth its caller may not see.

Alice owns a shared synth, which Bob and Carol use, and a private one. Bob uses
the shared one, Dave uses neither, and the administrator owns nothing and is
shared nothing. Each answer that is not about one synth by its id is asked by
each of them, and none names the private synth or gives its id; an administrator
learns of it only that Alice owns one more. ``synth-private`` reaches Alice alone:
everybody else gets for her private synth what they get for one that does not
exist. The routes are taken from the Gateway and the refusals from the code, so
that a new one fails here until it has its case.
"""

import ast
import json
from pathlib import Path

import pytest
from _conversation_people_test_support import ADMIN, CAROL, DAVE, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from fastapi.routing import APIRoute
from test_agent_instances import create
from test_agent_instances import instances as instances

from deerflow.persistence.agent_instances.model import AgentInstanceRow

BACKEND = Path(__file__).resolve().parents[1]
PREFIX = "/api/agent-instances"
SECRET = "Hidden diary"
UNKNOWN = "f" * 32
# Answers that hold several synths, count them or mark them, and what each is asked with.
COLLECTIONS = {
    ("GET", ""): {},
    ("GET", "/roles"): {},
    ("GET", "/company"): {},
    ("GET", "/notices"): {},
    ("POST", "/notices/seen"): {"json": {"loaded_at": "2999-01-01T00:00:00+00:00"}},
    ("POST", "/sharing"): {"json": {"instance_ids": ["{private}", UNKNOWN], "add": ["carol"]}},
    ("POST", "/company/owner"): {"json": {"operation_id": "{operation}", "instance_ids": ["{private}", UNKNOWN], "owner_id": "carol"}},
}
# Routes of the prefix that name no synth by its id and are tested elsewhere.
ELSEWHERE = {
    # Creation answers with the caller's own new synth, or with a limit (test_synth_creation.py, test_agent_kind_admission.py).
    ("POST", ""),
    # What a conversation's synth is, for a person who reads that conversation (test_conversation_read_rule.py).
    ("GET", "/conversations/{thread_id}/instance"),
    # Instructions written from the words that are sent. It takes no synth's id and reads no synth (test_synth_own_words.py).
    ("POST", "/instructions"),
}
OUTSIDERS = {"shares the other synth": BOB, "no access": DAVE, "administrator": ADMIN}


@pytest.fixture(scope="module")
def gateway():
    from app.gateway.app import create_app

    return create_app()


def test_every_answer_about_several_synths_is_asked_below(gateway):
    found = set()
    for route in gateway.routes:
        if isinstance(route, APIRoute) and route.path.startswith(PREFIX) and "{instance_id}" not in route.path:
            found |= {(method, route.path.removeprefix(PREFIX)) for method in route.methods}
    assert found == set(COLLECTIONS) | ELSEWHERE


async def two_synths(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    private = await create(case.agents, name=SECRET, sharing="private")
    chat = (await case.authority.create(actor=ALICE, instance_id=private.id))["thread_id"]
    return case, private, chat


def filled(options, private):
    return json.loads(json.dumps(options).replace("{private}", private.id).replace("{operation}", operation()))


def without(answer, private, *, sent=False):
    """Assert that an answer says nothing of the private synth, and give it back.

    An answer to a request that named its id may give that id back, and only beside
    what it gives an id nobody holds; the callers check that.
    """
    assert SECRET not in answer.text and (sent or private.id not in answer.text), answer.text
    return answer


@pytest.mark.asyncio
@pytest.mark.parametrize("outsider", OUTSIDERS)
async def test_no_list_count_mark_or_bulk_answer_names_a_synth_its_caller_may_not_see(instances, monkeypatch, outsider):
    case = await people_case(instances, monkeypatch)
    person = OUTSIDERS[outsider]
    async with case.client(person) as client:
        before = {key: (await client.request(key[0], PREFIX + key[1])).json() for key in (("GET", ""), ("GET", "/notices"))}
    private = await create(case.agents, name=SECRET, sharing="private")
    # Not yet seen by its owner, so that a mark by somebody else would show.
    async with case.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, private.id)).owner_seen_at = None
    async with case.client(person) as client:
        client.cookies.set("csrf_token", "token")
        answers = {}
        for (method, path), options in COLLECTIONS.items():
            answer = await client.request(method, PREFIX + path, headers={"X-CSRF-Token": "token"}, **filled(options, private))
            answers[method, path] = without(answer, private, sent="{private}" in json.dumps(options))
    # The list and the count read as if the private synth were not there.
    # Only the company's total, which counts every synth so that a creation can be refused, counts it.
    listed, earlier = answers["GET", ""].json(), before["GET", ""]
    assert (listed["instances"], listed["unfinished"], listed["synths"]["mine"]) == (earlier["instances"], earlier["unfinished"], earlier["synths"]["mine"])
    assert listed["synths"]["in_use"] == earlier["synths"]["in_use"] + 1
    assert answers["GET", "/notices"].json() == before["GET", "/notices"]
    # Somebody else's mark leaves it unseen by its owner.
    async with case.sf() as session:
        assert (await session.get(AgentInstanceRow, private.id)).owner_seen_at is None
    # Each bulk answer gives the private synth what it gives an id nobody holds.
    [mine, unknown] = answers["POST", "/sharing"].json()["results"]
    assert mine == {**unknown, "instance_id": private.id} and unknown == {"instance_id": UNKNOWN, "outcome": "refused", "reason": "unavailable"}
    if person == ADMIN:
        [mine, unknown] = answers["POST", "/company/owner"].json()["results"]
        assert mine == {**unknown, "instance_id": private.id} and unknown["reason"] == "unavailable"
        company = answers["GET", "/company"].json()
        # Of the private synth he learns only that Alice owns one more.
        assert {"user_id": "alice", "owned": 2, "account_off": False} in company["counts"]["people"]
        assert [synth["id"] for synth in company["shared"]] == [case.agent.id] and company["ownerless"] == []
    else:
        assert answers["POST", "/company/owner"].json()["reason"] == answers["GET", "/company"].json()["reason"] == "not-administrator"


def _raises_synth_private(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            called = node.exc.func.id if isinstance(node.exc.func, ast.Name) else node.exc.func.attr if isinstance(node.exc.func, ast.Attribute) else None
            if called == "SynthPrivate" or any(isinstance(argument, ast.Constant) and argument.value == "synth-private" for argument in node.exc.args):
                yield node.lineno


# Each place that refuses with ``synth-private``, and the request that reaches it.
REFUSALS = {
    "packages/harness/deerflow/agent_instances/sharing.py": [("PUT", "/{private}/sharing/bob", {}), ("DELETE", "/{private}/sharing/bob", {}), ("POST", "/sharing", {"json": {"instance_ids": ["{private}"], "add": ["bob"]}})],
    "packages/harness/deerflow/agent_instances/ownership.py": [("POST", "/{private}/owner", {"json": {"operation_id": "{operation}", "owner_id": "bob"}})],
    "packages/harness/deerflow/agent_instances/conversation_people.py": [("POST", "/{private}/conversations/{chat}/participants", {"json": {"user_id": "bob"}})],
}


def test_every_refusal_that_says_a_synth_is_private_is_asked_below():
    found = set()
    for root in (BACKEND / "app", BACKEND / "packages"):
        for path in root.rglob("*.py"):
            if list(_raises_synth_private(ast.parse(path.read_text(encoding="utf-8")))):
                found.add(path.relative_to(BACKEND).as_posix())
    assert found == set(REFUSALS)


@pytest.mark.asyncio
async def test_only_the_owner_of_a_private_synth_is_told_that_it_is_private(instances, monkeypatch):
    case, private, chat = await two_synths(instances, monkeypatch)
    for method, path, options in [request for requests in REFUSALS.values() for request in requests]:
        real = path.replace("{private}", private.id).replace("{chat}", chat)
        nobody = path.replace("{private}", UNKNOWN).replace("{chat}", operation())
        async with case.client(ALICE) as client:
            told = await client.request(method, PREFIX + real, **filled(options, private))
        reason = told.json()["results"][0]["reason"] if path == "/sharing" else told.json()["reason"]
        assert reason == "synth-private", (path, told.text)
        for person in (BOB, CAROL, DAVE, ADMIN):
            sent = filled(options, private)
            async with case.client(person) as client:
                answer = without(await client.request(method, PREFIX + real, **sent), private, sent=path == "/sharing")
                unknown = await client.request(method, PREFIX + nobody, **json.loads(json.dumps(sent).replace(private.id, UNKNOWN)))
            if path == "/sharing":
                assert answer.json()["results"] == [{"instance_id": private.id, "outcome": "refused", "reason": "unavailable"}], (person, answer.text)
                assert unknown.json()["results"] == [{"instance_id": UNKNOWN, "outcome": "refused", "reason": "unavailable"}]
            else:
                assert (answer.status_code, answer.content) == (404, unknown.content), (person, path, answer.text, unknown.text)
    # Nothing was changed by any of it.
    async with case.sf() as session:
        row = await session.get(AgentInstanceRow, private.id)
        assert (row.sharing, row.owner_id, row.generation) == ("private", "alice", private.generation)
