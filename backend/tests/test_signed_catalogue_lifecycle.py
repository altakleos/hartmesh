"""The signed browser probe can report only tool calls accepted by its isolated services."""

from pathlib import Path

import pytest
import yaml
from test_service_connection_acceptance import ROOT, connect, enable
from test_service_connection_acceptance import gateway as gateway
from test_service_connection_setup import installation as installation


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "tool"), [("sample-mail", "search_messages"), ("sample-pay", "read_record")])
async def test_browser_operation_requires_a_current_credential_and_one_observed_call(gateway, profile, tool):
    from support.service_gateway import attach_browser_probe

    env = gateway(profile)
    attach_browser_probe(env)
    provider = env.providers[profile]
    entry = env.entries[0]
    async with env.client as client:
        await enable(client, entry, provider)
        path = f"/fixture/call/{profile}"
        assert (await client.post(path)).status_code == 409
        await connect(client, entry, provider)
        provider.forbidden_tool = tool
        assert (await client.post(path)).status_code == 409
        provider.forbidden_tool = None
        response = await client.post(path)
        assert response.status_code == 200
        assert response.json() == {"service": profile, "scope": "company", "tool": tool}
        assert (await client.delete(f"{ROOT}/{profile}?scope=company")).status_code == 200
        before = len(provider.requests)
        assert (await client.post(path)).status_code == 409
        assert len(provider.requests) == before


def test_signed_probe_runs_only_on_digest_pinned_bundle_dispatch():
    repo = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((repo / ".github/workflows/compose-instances.yml").read_text())
    steps = workflow["jobs"]["bundle-instances"]["steps"]
    step = next(step for step in steps if "connections/catalogue.sh" in step.get("run", ""))
    assert steps.index(step) > next(i for i, step in enumerate(steps) if step.get("name") == "Verify connection candidate images")
    assert all(condition in step["if"] for condition in ("github.event_name == 'workflow_dispatch'", "inputs.connections == 'bundle-default'", "inputs.backend_image != ''", "inputs.frontend_image != ''"))
    assert step["env"]["BACKEND_IMAGE"] == "${{ inputs.backend_image }}"
    assert step["env"]["FRONTEND_IMAGE"] == "${{ inputs.frontend_image }}"
    script = (repo / "docker/acceptance/connections/catalogue.sh").read_text()
    assert "--network none" in script and "--network container:" in script
    assert "--network host" not in script and "--privileged" not in script
    assert "catalogue-lifecycle.json" in script
    assert "backend/tests/support" in script and "backend/packages/harness" not in script
