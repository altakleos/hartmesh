"""A synth's memory in a service that takes names never blocks the Gateway's loop."""

import pytest
import test_synth_memory_names as names
from _storage_spaces_test_support import FixtureVolume
from test_agent_instances import instances as instances
from test_synth_memory_names import INVENTED
from test_synth_memory_names import pottery as pottery

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def volumes_known(instances, monkeypatch):
    """The fixture's volumes read their own inodes on the loop, which no real volume does."""
    inodes = {path: path.stat().st_ino for volume in instances[3].verified.values() for path in (volume.data_path, volume.control_path)}
    monkeypatch.setattr(FixtureVolume, "root_inode", property(lambda volume: inodes[volume.data_path]))
    monkeypatch.setattr(FixtureVolume, "control_inode", property(lambda volume: inodes[volume.control_path]))


async def test_two_runs_and_the_page(pottery):
    await names.test_what_two_people_say_is_in_one_memory_with_who_said_it(pottery, INVENTED)


async def test_clearing_and_changing(pottery):
    await names.test_changing_one_fact_and_importing_are_not_supported_and_change_nothing(pottery, INVENTED)
    await pottery.clear()


@pytest.mark.parametrize("by", ["its owner", "the host"])
async def test_deleting(pottery, by, caplog):
    await names.test_deleting_a_synth_removes_every_name_it_had_and_never_fails(pottery, INVENTED, by, True, caplog)


async def test_deleting_under_the_default_backend(pottery, monkeypatch):
    await names.test_deleting_a_synth_under_the_default_backend_builds_none(pottery, monkeypatch)
