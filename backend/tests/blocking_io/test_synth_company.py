"""Account commands and the administrator's routes read and write SQL without blocking Gateway."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import create_synth_tables, operation
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.storage_spaces import human_lookup
from deerflow.agent_instances import company
from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.agent_instances.service import AgentInstances
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import AccountActRow, DisabledIdentityRow, IdentityHoldRow, InstallationFactRow, RoleLimitRow
from deerflow.persistence.user.administrator_source import AdministratorSourceRow
from deerflow.persistence.user.model import UserRow
from deerflow.persistence.user.password_link import PasswordLinkRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.spaces.service import SpaceFiles


@pytest_asyncio.fixture
async def synths(tmp_path, monkeypatch):
    monkeypatch.setattr("app.gateway.auth.mode.sign_on_only", lambda: False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/synths.db")
    async with engine.begin() as connection:
        rows = (UserRow, AdministratorSourceRow, PasswordLinkRow, AccountActRow, InstallationFactRow, DisabledIdentityRow, IdentityHoldRow, RoleLimitRow)
        await connection.run_sync(lambda sync: UserRow.metadata.create_all(sync, tables=[row.__table__ for row in rows]))
        await create_synth_tables(connection)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = SQLiteUserRepository(sf)
    files = SimpleNamespace(home_lookup=None, _operation_id=SpaceFiles._operation_id)
    service = AgentInstances(files, InstanceDirectory(sf, human=human_lookup(repo)))
    try:
        yield service, repo, sf
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_owners_lost_given_and_seen_do_not_block(synths):
    service, repo, sf = synths
    owner, peer, admin = [str((await repo.create_user(User(email=f"{name}@example.com", password_hash="fixture", system_role=role))).id) for name, role in (("owner", "user"), ("peer", "user"), ("admin", "admin"))]
    key, home, now = operation(), operation(), datetime.now(UTC)
    snapshot = DefinitionSnapshot.capture(owner_id=owner, config={"name": "analyst"}, soul="")
    async with sf() as session, session.begin():
        session.add(SpaceRow(id=home, name="Home", custody_kind="company", mode="native", status="active", generation=1, backing_handle=operation()))
        session.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=owner, config=snapshot.config, soul=""))
        await session.flush()
        session.add(
            AgentInstanceRow(
                id=key,
                principal_id="agent:" + key,
                name="Analyst",
                owner_id=owner,
                creator_id=owner,
                definition_revision=snapshot.revision,
                home_id=home,
                status="active",
                generation=1,
                creation_id=operation(),
                creation_request={},
                sharing="shared",
                owner_since=now,
                owner_set_how="created",
                owner_seen_at=now,
            )
        )
    assert (await repo.disable_identity(LOCAL_ACCOUNT_ISSUER, owner, actor=OPERATOR)).ownerless == 1
    actor = PrincipalRef("human", admin)
    answer = await company.company(service, actor, limit=10, offset=0)
    assert [item["id"] for item in answer["ownerless"]] == [key]
    assert (await repo.enable_identity(LOCAL_ACCOUNT_ISSUER, owner, actor=OPERATOR)).owner_again == 1
    assert await company.give_owners(service, actor, instance_ids=[key], owner_id=peer, operation_id=operation()) == [{"instance_id": key, "outcome": "done"}]
    person = PrincipalRef("human", peer)
    assert await company.notices(service, person) == {"new_for_me": 1, "ownerless": None}
    await company.mark_seen(service, person, loaded_at=datetime.now(UTC))
    assert await company.notices(service, person) == {"new_for_me": 0, "ownerless": None}
