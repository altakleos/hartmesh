"""A conversation with a synth is not published to the company, by anybody."""

import pytest
from _conversation_people_test_support import CAROL, DAVE, UNAVAILABLE, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import instances as instances

from app.gateway.routers import shared_conversations

API = "/api/shared-conversations"


async def asked(case, person, thread_id):
    async with case.client(person) as client:
        return [await client.get(API + "/draft", params={"thread_id": thread_id}), await client.post(API, json={"thread_id": thread_id, "snapshot": "a" * 64})]


@pytest.mark.asyncio
@pytest.mark.parametrize("sharing", ["shared", "private"])
async def test_nobody_in_it_publishes_it_and_a_person_outside_it_learns_nothing(instances, monkeypatch, sharing):
    """Not who alone wrote in it, and not the owner of a private synth."""
    case = await people_case(instances, monkeypatch, sharing=sharing, shared_with=(BOB, CAROL) if sharing == "shared" else ())
    case.app.include_router(shared_conversations.router)
    chat = await case.conversation(ALICE)
    if sharing == "shared":
        await case.add(ALICE, chat, BOB)
    for person in (ALICE, BOB, CAROL, DAVE):
        inside = person == ALICE or (person == BOB and sharing == "shared")
        for answer in await asked(case, person, chat):
            if inside:
                assert (answer.status_code, answer.json()) == (404, {"detail": {"code": "conversation-unavailable"}})
            else:
                assert (answer.status_code, answer.content) == (404, UNAVAILABLE)


@pytest.mark.asyncio
async def test_a_synths_file_is_not_published_through_the_files_route_either(instances, monkeypatch):
    """The publisher of one file knows only the sources of a person's own files."""
    import inspect

    from app.gateway.routers import shared
    from app.gateway.snapshot_manifest import SnapshotAgent, freeze_manifest

    assert "agent_source" not in inspect.signature(shared.publish_snapshot_file).parameters
    frozen = freeze_manifest("Notes", [{"type": "human", "content": "Hello"}], [])
    assert frozen.manifest.with_agent is None and b'"with"' not in frozen.document
    # What was published before is still read.
    for kind in ("assistant", "employee"):
        assert SnapshotAgent(kind=kind, id=operation(), name="Earlier name").kind == kind
