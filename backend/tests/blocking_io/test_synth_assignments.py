"""Starting an assignment's conversation and copying its files stay off the event loop."""

import pytest
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_assignments import folder as folder
from test_synth_assignments import synth as synth
from test_synth_assignments import test_an_assignment_has_one_conversation_started_by_whoever_first_starts_work_on_it as one_conversation
from test_synth_assignments import test_the_files_named_on_the_card_are_copied_to_the_assignment_once as copied_once

from .test_work_internal_caller import prepared_volume_facts as prepared_volume_facts


@pytest.mark.asyncio
async def test_an_assignments_conversation_is_started_without_blocking(synth):
    await one_conversation(synth)


@pytest.mark.asyncio
async def test_conversation_files_are_copied_without_blocking(folder):
    await copied_once(folder)
