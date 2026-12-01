"""Handing over, sharing and saving a brief never block the Gateway's loop."""

import pytest
import test_synth_ownership as ownership
import test_synth_sharing as sharing
from _storage_spaces_test_support import FixtureVolume
from test_agent_instances import instances as instances
from test_synth_ownership import room as room

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def volumes_known(instances, monkeypatch):
    """The fixture's volumes read their own inodes on the loop, which no real volume does."""
    inodes = {path: path.stat().st_ino for volume in instances[3].verified.values() for path in (volume.data_path, volume.control_path)}
    monkeypatch.setattr(FixtureVolume, "root_inode", property(lambda volume: inodes[volume.data_path]))
    monkeypatch.setattr(FixtureVolume, "control_inode", property(lambda volume: inodes[volume.control_path]))


async def test_a_hand_over_and_its_retry(instances, monkeypatch):
    await ownership.test_a_hand_over_sent_again_by_the_giver_answers_the_synth_as_they_now_see_it(instances, monkeypatch)


async def test_saving_a_brief(instances, monkeypatch):
    await ownership.test_the_next_owner_saves_a_brief_and_the_synth_keeps_its_configuration_name(instances, monkeypatch)


async def test_sharing_one_synth(instances, monkeypatch):
    await sharing.test_the_first_share_and_the_last_unshare_change_nothing_else_about_a_shared_synth(instances, monkeypatch)


async def test_sharing_several_and_stopping_a_removed_persons_reply(instances, monkeypatch):
    await sharing.test_a_removed_persons_reply_stops_and_nobody_elses(instances, monkeypatch)
