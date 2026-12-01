"""Generic file grants cannot reach a synth's Home, whose files follow access to it."""

import httpx
import pytest
from _storage_spaces_test_support import ALICE, operation
from sqlalchemy import select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_storage_spaces_routes import request_app

from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceGrantRow


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "deleted"])
async def test_the_owner_grants_nobody_a_right_on_the_home_even_with_generic_spaces_enabled(instances, status):
    agents, files, sf, _catalog = instances
    agent = await create(agents, actor=ALICE)
    space = await files.registry.get(actor=agent.principal, space_id=agent.home_id)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = status
    files.user_spaces = True
    app = request_app(files)
    app.state.agent_instances = agents
    body = {"subject_kind": "human", "subject_id": "bob", "permissions": 1, "generation": space.generation, "acknowledge_existing_data": True}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(f"/api/spaces/{space.id}/grants", json=body)
        unknown = await client.put(f"/api/spaces/{operation()}/grants", json=body)
    assert (response.status_code, response.json()) == (unknown.status_code, unknown.json()) and response.status_code == 404
    async with sf() as session:
        assert [row.subject_id for row in (await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == space.id))).all()] == [agent.principal.subject_id]
