"""Only the Gateway may identify a run as a synth's reply."""

import pytest
from test_run_origin import _body, _checkpoint_metadata, _session_request, _start
from test_run_origin import gateway as gateway

from app.gateway import services


@pytest.mark.asyncio
@pytest.mark.parametrize("section", ["metadata", "context", "configurable"])
async def test_caller_cannot_claim_synth_identity(gateway, monkeypatch, section):
    app, _ = gateway
    captured = {}
    run_agent = services.run_agent

    async def capture(*args, **kwargs):
        captured.update(kwargs["config"])
        return await run_agent(*args, **kwargs)

    monkeypatch.setattr(services, "run_agent", capture)
    forged = dict(agent_instance_id="another", agent_principal_id="principal", agent_definition_revision=42, requester_id="user", agent_work_id="work", agent_work_attempt_id="attempt")
    body = _body(metadata={**forged, "kept": 1}, config={**forged, section: {**forged, "custom": "kept"}})
    record = await _start(app, _session_request(app), body, "ordinary")
    stored = await app.state.run_store.get(record.run_id, user_id=None)
    assert stored["metadata"]["kept"] == 1
    saved_config = stored["kwargs"]["config"]
    assert forged.keys().isdisjoint(saved_config)
    assert forged.keys().isdisjoint(saved_config[section])
    assert captured[section]["custom"] == "kept"
    for values in (record.metadata, stored["metadata"], captured, captured[section], captured["metadata"], await _checkpoint_metadata(app, "ordinary")):
        assert forged.keys().isdisjoint(values)
