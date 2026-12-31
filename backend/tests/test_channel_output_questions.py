from types import SimpleNamespace

import pytest

from deerflow.access import channel_execution, files


@pytest.mark.parametrize("alias,accepted", [(None, True), ("lead_agent", True), (" STAR_map ", True), ("other", False), (1, False)])
def test_admitted_output_requires_its_own_assistant(alias, accepted):
    proof = SimpleNamespace(owner_user_id="reader", thread_id="thread", assistant_id="lead_agent", agent_name="star-map")
    assert channel_execution.lead_receipt(proof, "reader", "thread", alias) is accepted
    assert not channel_execution.lead_receipt(proof, "other", "thread", alias)
    assert not channel_execution.lead_receipt(proof, "reader", "other", alias)
    proof.assistant_id = "other"
    assert not channel_execution.lead_receipt(proof, "reader", "thread", alias)


def test_output_and_input_require_the_same_scope():
    snapshot = SimpleNamespace(owner_user_id="reader", thread_id="thread", run_id="run")
    assert channel_execution.snapshot_for(snapshot, "reader", "thread", "run")
    assert not channel_execution.snapshot_for(snapshot, "reader", "thread", "another")
    assert channel_execution.same_reader("reader", "reader")
    assert not channel_execution.same_reader("reader", "other")
    manifest = {"thread_id": "thread", "user_id": "reader"}
    assert files.staged_for(manifest, "thread", "reader")
    assert not files.staged_for(manifest, "thread", "other")
    assert not files.staged_for(manifest, "other", "reader")
