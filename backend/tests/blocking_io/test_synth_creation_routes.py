"""Creating a synth, sending it again, listing and removing an unfinished one never block the Gateway's loop."""

import pytest
import test_synth_creation as creation
from _storage_spaces_test_support import FixtureVolume
from test_agent_instances import instances as instances
from test_synth_creation import configuration as configuration

# Imported before the loop runs: importing the routes reads files.
import app.gateway.routers.agent_instances  # noqa: F401, E402

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def volumes_known(instances, monkeypatch):
    """The fixture's volumes read their own inodes on the loop, which no real volume does."""
    inodes = {path: path.stat().st_ino for volume in instances[3].verified.values() for path in (volume.data_path, volume.control_path)}
    monkeypatch.setattr(FixtureVolume, "root_inode", property(lambda volume: inodes[volume.data_path]))
    monkeypatch.setattr(FixtureVolume, "control_inode", property(lambda volume: inodes[volume.control_path]))


async def test_creating_and_sending_a_creation_again(instances):
    await creation.test_the_same_creation_sent_again_is_the_same_request_only_with_the_same_name_choice_and_brief(instances)


async def test_listing_what_each_person_reads(instances):
    await creation.test_the_choice_is_shown_to_everyone_who_reads_the_synth(instances)


async def test_removing_an_unfinished_creation(instances):
    await creation.test_a_synth_still_being_created_is_removed_by_its_owner_or_its_creator_and_by_nobody_else(instances)
