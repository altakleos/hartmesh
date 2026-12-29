"""Injected SQL/files fixtures; never a production quota or mount adapter."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from deerflow.persistence.base import Base
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.spaces import upgrade_record
from deerflow.spaces.contract import Custody, MutationMode, PrincipalRef, ResolvedPrincipal
from deerflow.spaces.filesystem import ConfinedFilesystem
from deerflow.spaces.principals import HostPrincipalResolver
from deerflow.spaces.registry import SpaceRegistry
from deerflow.spaces.service import SpaceFiles

ALICE = PrincipalRef("human", "alice")
BOB = PrincipalRef("human", "bob")


def assert_host_settlement(result, expected):
    """Host recovery records UTC completion time alongside unchanged outcomes."""
    assert isinstance(result, dict) and isinstance(result.get("host_settled_at"), str)
    moment = datetime.fromisoformat(result["host_settled_at"])
    assert moment.tzinfo is not None and moment.utcoffset() == UTC.utcoffset(moment)
    assert {key: value for key, value in result.items() if key != "host_settled_at"} == expected


class EveryHomeMoved(dict):
    """The moves of a stand-in for the files service: no Home has anything from before the upgrade."""

    def get(self, key, default=None):
        return upgrade_record.complete()


@dataclass
class FixtureVolume:
    spec: object
    data_path: object
    control_path: object
    device: int = field(init=False)
    # Room for a run; a fixture never qualifies a native quota.
    available_bytes: int = 1 << 30
    available_inodes: int = 1 << 16

    def __post_init__(self):
        self.device = self.data_path.stat().st_dev

    @property
    def root_inode(self):
        return self.data_path.stat().st_ino

    @property
    def control_inode(self):
        return self.control_path.stat().st_ino

    def filesystem(self):
        return ConfinedFilesystem(self.data_path, self.control_path)


class FixtureCatalog:
    """An injected host test adapter, never a production quota fallback."""

    def __init__(self, tmp_path):
        from types import SimpleNamespace

        self.volumes = {}
        self.verified = {}
        for i in range(4):
            root = tmp_path / str(i)
            root.mkdir()
            data, control = root / "data", root / "control"
            data.mkdir()
            control.mkdir(mode=0o700)
            spec = SimpleNamespace(slot_id=uuid.uuid4().hex, filesystem_uuid=str(uuid.uuid4()), max_bytes=1 << 20, max_inodes=1024)
            self.volumes[spec.slot_id] = spec
            self.verified[spec.slot_id] = FixtureVolume(spec, data, control)

    def verify(self, slot_id, *, previous=None):
        return self.verified[slot_id]


async def make_storage_fixture(tmp_path, request):
    from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
    from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceBackupRow, SpaceMountRow, StorageHostReplacementRow

    admin = None
    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("TEST_POSTGRES_URI is not configured")
        url = make_url(uri).set(drivername="postgresql+asyncpg")
        ssl = {"ssl": False} if url.query.get("sslmode") == "disable" else {}
        url = url.difference_update_query(["sslmode"])
        admin = create_async_engine(url, connect_args=ssl)
        schema = "storage_files_" + uuid.uuid4().hex
        async with admin.begin() as c:
            await c.execute(CreateSchema(schema))
        engine = create_async_engine(url, connect_args={**ssl, "server_settings": {"search_path": schema}})
    else:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'resources.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def pragmas(connection, _):
        if engine.dialect.name == "sqlite":
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")

    async with engine.begin() as connection:
        await connection.run_sync(
            Base.metadata.create_all, tables=[row.__table__ for row in (SpaceRow, SpaceGrantRow, SpaceEventRow, SpaceBackingRow, SpaceFileOperationRow, SpaceAttachmentRow, SpaceMountRow, SpaceBackupRow, StorageHostReplacementRow)]
        )
    sf = async_sessionmaker(engine, expire_on_commit=False)
    subjects = {ALICE: ResolvedPrincipal(ALICE, True), BOB: ResolvedPrincipal(BOB)}

    async def lookup(ref):
        return subjects.get(ref)

    catalog = FixtureCatalog(tmp_path)
    service = SpaceFiles(SpaceRegistry(sf, HostPrincipalResolver(human=lookup)), catalog)
    try:
        yield service, sf, catalog
    finally:
        await engine.dispose()
        if admin is not None:
            try:
                async with admin.begin() as c:
                    await c.execute(DropSchema(schema, cascade=True))
            finally:
                await admin.dispose()


def task_tables():
    """What is read whenever a synth changes its owner or goes: its tasks, their times and what these started."""
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    return (AgentWorkAttemptRow, ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskActRow)


async def create_synth_tables(connection):
    """Tables the account commands use alongside the synths of a person."""
    from deerflow.persistence.agent_instances import model
    from deerflow.persistence.agent_instances.work import AgentWorkRow
    from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelOAuthStateRow
    from deerflow.persistence.memory_clearings import InstanceMemoryNameLeftRow, MemoryClearingRow
    from deerflow.persistence.memory_items import MemoryItemRow
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRow
    from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
    from deerflow.persistence.service_questions.model import ServiceQuestionRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow
    from deerflow.persistence.user.access import AccountReturnedWorkRow, AccountWorkRow, HeldConnectionGrantRow

    rows = (
        SpaceRow,
        ThreadMetaRow,
        AgentWorkRow,
        ChannelOAuthStateRow,
        model.AgentDefinitionRevisionRow,
        model.AgentInstanceRow,
        model.AgentInstanceGrantRow,
        model.AgentInstanceJobRow,
        model.AgentLifecycleRow,
        model.AgentConversationRow,
        model.AgentConversationParticipantRow,
        model.AgentMemoryRow,
        model.AgentMemoryMarkRow,
        InstanceMemoryNameLeftRow,
        MemoryClearingRow,
        MemoryItemRow,
        model.SynthLibraryEntryRow,
        ServiceConnectionRow,
        SynthConnectionGrantRow,
        HeldConnectionGrantRow,
        ServiceQuestionRow,
        AccountReturnedWorkRow,
        AccountWorkRow,
        *task_tables(),
        ChannelConnectionRow,
        PersonalAccessTokenRow,
    )
    await connection.run_sync(Base.metadata.create_all, tables=[row.__table__ for row in rows])


async def home(service, name="Home", actor=ALICE):
    return await service.create(actor=actor, name=name, custody=Custody.personal(actor), mode=MutationMode.NATIVE)


def operation():
    return uuid.uuid4().hex
