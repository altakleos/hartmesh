import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_agent_instances import instances as instances
from test_storage_spaces_startup import _without_background_passes
from test_storage_spaces_startup import startup as startup

from app.gateway.deps import get_config
from app.gateway.routers import features
from deerflow.config.ui_config import StarterConfig, UiConfig


@pytest.fixture(autouse=True)
def isolated_worker_env(monkeypatch):
    """Keep the feature surface independent of the invoking shell's worker count.

    ``browser_capability()`` consults the Gateway worker count, which uvicorn takes
    from ``WEB_CONCURRENCY`` on the launches that pass no ``--workers``. An exported
    value there would otherwise make the browser-control assertions below report a
    refusal the code under test did not produce.
    """
    monkeypatch.delenv("GATEWAY_WORKERS", raising=False)
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)


def _app_with_config(
    *,
    agents_api_enabled: bool,
    agent_connections_enabled: bool = False,
    browser_enabled: bool = False,
    browser_extra: dict | None = None,
    mcp_tasks_available: bool = False,
    subagent_batches_available: bool = False,
    subagent_batch_repo_available: bool | None = None,
    conversation_references_enabled: bool = False,
    knowledge_base_enabled: bool = False,
    scope_selection_enabled: bool = False,
    knowledge_search_provider: str | None = None,
    ui: UiConfig | None = None,
    tenant_bundle_path: str | None = None,
    scheduled_task_repo_available: bool = False,
    scheduler_running: bool = False,
    scheduler_tool_enabled: bool = False,
    channel_connections_enabled: bool | None = None,
    auth=None,
) -> FastAPI:
    app = FastAPI()
    app.state.scheduled_task_repo = object() if scheduled_task_repo_available else None
    app.state.scheduled_task_service = SimpleNamespace(is_running=scheduler_running) if scheduled_task_repo_available else None
    app.state.mcp_tasks_available = mcp_tasks_available
    app.state.subagent_batches_available = subagent_batches_available
    if subagent_batch_repo_available is None:
        subagent_batch_repo_available = subagent_batches_available
    app.state.subagent_batch_repo = object() if subagent_batch_repo_available else None
    app.include_router(features.router)
    tools = []
    if browser_enabled:
        tools.append(SimpleNamespace(name="browser_navigate", use="deerflow.community.browser:browser_navigate_tool", model_extra=browser_extra or {}))
    if conversation_references_enabled:
        tools.append(SimpleNamespace(name="read_conversation", use="deerflow.tools.conversation:read_conversation", model_extra={}))
    fake_config = SimpleNamespace(
        auth=auth or SimpleNamespace(local=SimpleNamespace(enabled=True), oidc=SimpleNamespace(enabled=False, providers=[])),
        agents_api=SimpleNamespace(enabled=agents_api_enabled, synths=10, synths_per_user=5),
        agent_connections=SimpleNamespace(enabled=agent_connections_enabled),
        tools=tools,
        subagent_runtime=SimpleNamespace(max_running=3),
        knowledge_base=SimpleNamespace(
            enabled=knowledge_base_enabled,
            scope_selection_enabled=scope_selection_enabled,
        ),
        ui=ui if ui is not None else UiConfig(),
        tenant_bundle=SimpleNamespace(path=tenant_bundle_path),
        scheduler=SimpleNamespace(enabled=scheduler_running, tool_enabled=scheduler_tool_enabled, min_once_delay_seconds=60),
    )
    if channel_connections_enabled is not None:
        fake_config.channel_connections = SimpleNamespace(enabled=channel_connections_enabled)
    search_tool = SimpleNamespace(use=knowledge_search_provider) if knowledge_search_provider is not None else None
    fake_config.get_tool_config = lambda name: search_tool if name == "knowledge_search" else None
    app.dependency_overrides[get_config] = lambda: fake_config
    return app


NO_BRANDING = {"company_name": None, "colors": {"primary": None, "secondary": None}, "has_logo": False, "provider": {"display_name": None, "support_url": None}}


def _default_ui_payload() -> dict:
    """What a deployment that configured no presentation reports to somebody who is no administrator."""
    return {
        "profile": "business",
        "technical_screens": False,
        "starters": [{"id": starter.id, "title": starter.title, "prompt": starter.prompt} for starter in UiConfig().starters],
    }


def test_features_reports_agents_api_enabled(monkeypatch) -> None:
    monkeypatch.setattr(features, "local_registration_open", lambda: False)
    with TestClient(_app_with_config(agents_api_enabled=True)) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json() == {
        "shared_conversations": {"version": 1, "operations": ["read", "publish", "continue"]},
        "file_browser": {"versions": [1], "storage_mode": "ordinary", "operations": {"personal": ["select", "folder", "remove"], "shared": ["select", "folder", "remove"], "agent": []}},
        "storage_spaces": {"enabled": False, "backend": None, "native_attachments": False, "editor_concurrency": None, "user_spaces": False, "state": "off", "reason": None, "own": "ready"},
        "channel_pictures": {},
        "accounts": {"seats": {"allowed": 0, "in_use": 0}},
        "agent_instances": {
            "connections": False,
            "enabled": False,
            "administrator": False,
            "execution": "unavailable",
            "reason": None,
            "synths": {"per_user": 0, "allowed": 0, "in_use": 0, "mine": 0},
        },
        "people_search": "prefix",
        "message_search": False,
        "customer_administration": {"plugin_management": False, "local_skill_management": False, "local_mcp_management": False, "provider_operations": False},
        "agents_api": {"enabled": True},
        "synth_tasks": True,
        "run_inputs": False,
        "voice_input": {"enabled": False, "max_audio_bytes": 0, "max_duration_seconds": 0},
        "browser_control": {"enabled": False},
        "mcp_tasks": {"enabled": False},
        "subagent_batches": {
            "enabled": False,
            "repository_available": False,
            "worker_running": False,
            "max_running": 3,
        },
        "conversation_references": {"enabled": False, "max_references": 3},
        "knowledge_base": {
            "scope_selection_enabled": False,
        },
        "ui": _default_ui_payload(),
        "branding": NO_BRANDING,
        "telegram": None,
        "connection_sign_in": {"enabled": False, "reason": "no-database", "attention": 0, "attention_services": [], "verification": False},
        "scheduled_tasks": {"available": False, "running": False, "tool_enabled": False, "min_interval_seconds": 60, "max_active_tasks_per_user": 20, "group_notifications": False},
        "thread_activity": {"available": False},
    }


def test_browser_discovery_withholds_reads_without_descriptor_support(monkeypatch):
    monkeypatch.setattr("deerflow.files.store._DIR_FD", False)
    with TestClient(_app_with_config(agents_api_enabled=True)) as client:
        response = client.get("/api/features")
    assert response.json()["file_browser"] == {"versions": [1], "storage_mode": "ordinary", "operations": {"personal": [], "shared": [], "agent": []}}


async def _managed_features(startup, *, user_id="alice", source="session", attributed_owner=None, **feature_settings):
    import httpx

    from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, INTERNAL_SYSTEM_ROLE

    ss, state_app, config, sf, _, _, _ = startup
    if not hasattr(state_app.state, "agent_execution"):
        await ss.initialize_storage_spaces(state_app, config, session_factory=sf)
    app = _app_with_config(**{"agents_api_enabled": True, **feature_settings})
    app.state = state_app.state

    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user = SimpleNamespace(id=user_id, system_role=INTERNAL_SYSTEM_ROLE if source == "internal" else "user", oauth_provider="sso", oauth_id=user_id) if user_id else None
        request.state.auth_source = source
        return await call_next(request)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/features", headers={INTERNAL_OWNER_USER_ID_HEADER_NAME: attributed_owner} if attributed_owner else {})
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
async def test_features_report_one_synth_count_with_only_the_callers_own_synths_as_mine(startup):
    from _storage_spaces_test_support import ALICE

    agents = startup[-1]
    from test_agent_instances import pending_creation

    await pending_creation(agents, actor=ALICE)
    response = await _managed_features(startup)
    assert response["storage_spaces"] == {"enabled": True, "backend": "fixed-ext4", "native_attachments": False, "editor_concurrency": "shared", "user_spaces": False, "state": "ready", "reason": None, "own": "not-assigned"}
    assert response["file_browser"] == {"versions": [1], "storage_mode": "spaces", "operations": {"personal": ["select", "folder", "remove"], "shared": ["select", "folder", "remove"], "agent": ["select", "folder", "content", "text"]}}
    assert response["shared_conversations"]["operations"] == ["read", "publish", "continue"]
    assert response["accounts"]["seats"] == {"allowed": 1, "in_use": 2}
    assert response["agent_instances"] == {
        "connections": False,
        "enabled": True,
        "administrator": True,
        "execution": "ready",
        "reason": None,
        "synths": {"per_user": 5, "allowed": 2, "in_use": 1, "mine": 1},
    }
    assert "ai_assistants" not in response["agent_instances"] and "ai_employees" not in response["agent_instances"]
    other = await _managed_features(startup, user_id="bob")
    assert other["agent_instances"]["synths"]["mine"] == 0
    assert other["agent_instances"]["synths"]["in_use"] == 1
    assert other["agent_instances"]["administrator"] is False
    assert response["agents_api"] == {"enabled": True}


@pytest.mark.asyncio
async def test_features_report_the_value_of_the_key_as_allowed_and_count_every_synth_not_deleted(startup):
    """With more synths than the key, `allowed` is the key's value while the allowance itself never falls below use."""
    from _storage_spaces_test_support import ALICE, BOB
    from test_agent_instances import create, pending_creation

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    ss, app, config, sf, catalog, _, agents = startup
    for spec in catalog.volumes.values():
        spec.kind = None
    gone = await create(agents)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, gone.id)).status = "deleted"
    # Two are the caller's, one is another person's: it counts for the company and not for the caller.
    for actor, name in ((ALICE, "One"), (ALICE, "Two"), (BOB, "Three")):
        await pending_creation(agents, actor=actor)
    for spec, kind in zip(catalog.volumes.values(), ("company", "user", "synth", "synth"), strict=True):
        spec.kind = kind
    config.plan = config.plan.model_copy(update={"synths": 1})
    await ss.initialize_storage_spaces(app, config, session_factory=sf)
    response = await _managed_features(startup)
    assert response["agent_instances"]["synths"] == {"per_user": 5, "allowed": 1, "in_use": 3, "mine": 2}


@pytest.mark.asyncio
async def test_features_with_synths_turned_off_report_none_allowed_and_say_why(startup, monkeypatch):
    from deerflow.config.agents_api_config import AgentsApiConfig

    ss, app, config, sf, _, _, _ = startup
    config.plan = config.plan.model_copy(update={"synths": 0})
    monkeypatch.setattr(ss, "get_agents_api_config", lambda: AgentsApiConfig(enabled=True, synths=0))
    await ss.initialize_storage_spaces(app, config, session_factory=sf)
    response = await _managed_features(startup)
    assert response["agent_instances"]["synths"]["allowed"] == 0
    assert (response["agent_instances"]["execution"], response["agent_instances"]["reason"]) == ("unavailable", "agents-none")


@pytest.mark.parametrize("source", ["pat", "internal", None])
@pytest.mark.asyncio
async def test_features_do_not_project_a_person_from_unsupported_identity(startup, source):
    response = await _managed_features(startup, user_id="default", source=source)
    assert response["agent_instances"]["synths"]["mine"] == 0
    assert response["storage_spaces"]["own"] == "ready"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "free,failed,bound,own",
    [
        pytest.param(9, "user", False, "fault", id="free-seats-and-a-failed-slot"),
        pytest.param(0, "user", False, "fault", id="this-person-holds-the-last-seat-and-its-slot-failed"),
        pytest.param(0, "user", True, "fault", id="a-failed-slot-still-bound-to-someone"),
        pytest.param(-1, "user", False, "no-seat", id="more-accounts-than-seats-beside-a-failed-slot"),
        pytest.param(-1, None, False, "no-seat", id="more-accounts-than-seats"),
        pytest.param(0, None, False, "not-assigned", id="this-person-holds-the-last-seat-and-a-release-is-pending"),
        pytest.param(9, None, False, "not-assigned", id="free-seats-and-nothing-failed"),
        pytest.param(9, "synth", False, "not-assigned", id="another-kinds-slot-failed"),
    ],
)
async def test_seats_are_blamed_only_when_they_are_taken(startup, monkeypatch, free, failed, bound, own):
    from _storage_spaces_test_support import ALICE

    from deerflow.spaces.contract import Custody, MutationMode

    ss, app, config, sf, catalog, _, _ = startup
    await _without_background_passes(ss, app, config, sf)
    files = app.state.storage_spaces
    slots = {spec.kind: slot for slot, spec in catalog.volumes.items()}
    original = ss.allowance

    async def allowance(state, kind, **kwargs):
        return ss.Allowance(10, 10, 31, 10 - free, free) if kind == "user" else await original(state, kind, **kwargs)

    monkeypatch.setattr(ss, "allowance", allowance)
    if bound:
        await files.assign(kind="user", actor=ALICE, name="User fixture", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    else:
        files.unclaimed_slots["user"].add(slots["user"])
    if failed is not None:
        app.state.agent_execution.unverified[slots[failed]] = "fixture hole"
    response = await _managed_features(startup, user_id="bob")
    assert response["storage_spaces"]["own"] == own


@pytest.mark.asyncio
async def test_features_report_assigned_unverified_and_no_free_slot_without_reallocating(startup, monkeypatch):
    from _storage_spaces_test_support import ALICE

    from deerflow.spaces.backings import BackingUnavailable
    from deerflow.spaces.contract import Custody, MutationMode

    ss, app, config, sf, catalog, _, _ = startup
    await ss.initialize_storage_spaces(app, config, session_factory=sf)
    files = app.state.storage_spaces
    await files.assign(kind="user", actor=ALICE, name="User fixture", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    response = await _managed_features(startup)
    assert response["storage_spaces"]["own"] == "ready"
    response = await _managed_features(startup, user_id="bob")
    assert response["storage_spaces"]["own"] == "no-seat"

    def unavailable(*args, **kwargs):
        raise BackingUnavailable("fixture mount missing")

    monkeypatch.setattr(catalog, "verify", unavailable)
    response = await _managed_features(startup)
    assert response["storage_spaces"]["own"] == "unverified"
    app.state.agent_execution.storage_reason = "admission-failed"
    response = await _managed_features(startup)
    assert response["storage_spaces"]["own"] == "ready"
    assert response["agent_instances"]["reason"] == "storage-unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["execution_state", "allowance"])
async def test_features_fail_closed_when_projection_fails(startup, monkeypatch, failure):
    from unittest.mock import AsyncMock

    ss, app, config, sf, _, _, _ = startup
    await ss.initialize_storage_spaces(app, config, session_factory=sf)
    monkeypatch.setattr(ss, failure, AsyncMock(side_effect=RuntimeError("fixture state unavailable")))
    response = await _managed_features(startup)
    assert response["storage_spaces"]["state"] == "unavailable"
    assert response["agent_instances"]["enabled"] is False
    assert response["agent_instances"]["execution"] == "unavailable"
    assert response["accounts"]["seats"] == {"allowed": 0, "in_use": 0}
    assert response["agents_api"] == {"enabled": True}


@pytest.mark.parametrize("source", ["auth_disabled", "internal"])
@pytest.mark.asyncio
async def test_features_project_explicit_development_and_attributed_internal_owners(startup, source):
    from _storage_spaces_test_support import ALICE
    from test_agent_instances import pending_creation

    await pending_creation(startup[-1], actor=ALICE)
    response = await _managed_features(startup, user_id="alice" if source == "auth_disabled" else "default", source=source, attributed_owner="alice" if source == "internal" else None)
    assert response["agent_instances"]["synths"]["mine"] == 1
    assert response["storage_spaces"]["own"] == "not-assigned"


@pytest.mark.parametrize(
    "local,registration,oidc,expected",
    [(False, False, True, "name_or_address"), (True, False, True, "name_or_address"), (True, False, False, "prefix"), (True, True, True, "exact"), (True, None, False, "exact")],
)
def test_features_people_search_follows_sign_on_and_registration(monkeypatch, local, registration, oidc, expected):
    def registration_open():
        if registration is None:
            raise ValueError("Unreadable authentication configuration")
        return registration

    monkeypatch.setattr(features, "local_registration_open", registration_open)
    auth = SimpleNamespace(local=SimpleNamespace(enabled=local), oidc=SimpleNamespace(enabled=oidc, providers=["test"] if oidc else []))
    with TestClient(_app_with_config(agents_api_enabled=False, auth=auth)) as client:
        response = client.get("/api/features")
    assert response.json()["people_search"] == expected


def test_features_reports_agents_api_disabled(monkeypatch) -> None:
    monkeypatch.setattr(features, "local_registration_open", lambda: False)
    with TestClient(_app_with_config(agents_api_enabled=False)) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json() == {
        "shared_conversations": {"version": 1, "operations": ["read", "publish", "continue"]},
        "file_browser": {"versions": [1], "storage_mode": "ordinary", "operations": {"personal": ["select", "folder", "remove"], "shared": ["select", "folder", "remove"], "agent": []}},
        "storage_spaces": {"enabled": False, "backend": None, "native_attachments": False, "editor_concurrency": None, "user_spaces": False, "state": "off", "reason": None, "own": "ready"},
        "channel_pictures": {},
        "accounts": {"seats": {"allowed": 0, "in_use": 0}},
        "agent_instances": {
            "connections": False,
            "enabled": False,
            "administrator": False,
            "execution": "unavailable",
            "reason": None,
            "synths": {"per_user": 0, "allowed": 0, "in_use": 0, "mine": 0},
        },
        "people_search": "prefix",
        "message_search": False,
        "customer_administration": {"plugin_management": False, "local_skill_management": False, "local_mcp_management": False, "provider_operations": False},
        "agents_api": {"enabled": False},
        "synth_tasks": True,
        "run_inputs": False,
        "voice_input": {"enabled": False, "max_audio_bytes": 0, "max_duration_seconds": 0},
        "browser_control": {"enabled": False},
        "mcp_tasks": {"enabled": False},
        "subagent_batches": {
            "enabled": False,
            "repository_available": False,
            "worker_running": False,
            "max_running": 3,
        },
        "conversation_references": {"enabled": False, "max_references": 3},
        "knowledge_base": {
            "scope_selection_enabled": False,
        },
        "ui": _default_ui_payload(),
        "branding": NO_BRANDING,
        "telegram": None,
        "connection_sign_in": {"enabled": False, "reason": "no-database", "attention": 0, "attention_services": [], "verification": False},
        "scheduled_tasks": {"available": False, "running": False, "tool_enabled": False, "min_interval_seconds": 60, "max_active_tasks_per_user": 20, "group_notifications": False},
        "thread_activity": {"available": False},
    }


def test_features_reports_conversation_references_when_the_tool_is_configured() -> None:
    with TestClient(_app_with_config(agents_api_enabled=True, conversation_references_enabled=True)) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["conversation_references"] == {"enabled": True, "max_references": 3}


def test_features_enables_scope_selection_only_for_exact_ragflow_provider() -> None:
    with TestClient(
        _app_with_config(
            agents_api_enabled=True,
            knowledge_base_enabled=True,
            scope_selection_enabled=True,
            knowledge_search_provider=("deerflow.community.ragflow.tools:knowledge_search_tool"),
        )
    ) as client:
        response = client.get("/api/features")

    assert response.status_code == 200
    assert response.json()["knowledge_base"]["scope_selection_enabled"] is True


@pytest.mark.parametrize(
    ("knowledge_base_enabled", "provider"),
    [
        (False, "deerflow.community.ragflow.tools:knowledge_search_tool"),
        (True, "deerflow.community.lightrag.tools:knowledge_search_tool"),
        (True, "custom.provider:knowledge_search_tool"),
        (True, None),
    ],
)
def test_features_scope_selection_fails_closed(
    knowledge_base_enabled: bool,
    provider: str | None,
) -> None:
    with TestClient(
        _app_with_config(
            agents_api_enabled=True,
            knowledge_base_enabled=knowledge_base_enabled,
            scope_selection_enabled=True,
            knowledge_search_provider=provider,
        )
    ) as client:
        response = client.get("/api/features")

    assert response.status_code == 200
    assert response.json()["knowledge_base"]["scope_selection_enabled"] is False


def test_features_reports_mcp_tasks_startup_capability() -> None:
    with TestClient(_app_with_config(agents_api_enabled=True, mcp_tasks_available=True)) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["mcp_tasks"] == {"enabled": True}


def test_features_reports_subagent_batch_startup_capability() -> None:
    with TestClient(
        _app_with_config(
            agents_api_enabled=True,
            subagent_batches_available=True,
        )
    ) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["subagent_batches"] == {
        "enabled": True,
        "repository_available": True,
        "worker_running": True,
        "max_running": 3,
    }


def test_features_distinguishes_batch_history_from_worker_availability() -> None:
    with TestClient(
        _app_with_config(
            agents_api_enabled=True,
            subagent_batches_available=False,
            subagent_batch_repo_available=True,
        )
    ) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["subagent_batches"] == {
        "enabled": False,
        "repository_available": True,
        "worker_running": False,
        "max_running": 3,
    }


def test_features_reports_browser_control_enabled_when_configured_and_runtime_available() -> None:
    with (
        patch("app.gateway.browser_capability.importlib.util.find_spec", return_value=object()),
        TestClient(_app_with_config(agents_api_enabled=True, browser_enabled=True)) as client,
    ):
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["browser_control"] == {"enabled": True}


def test_features_reports_browser_control_disabled_when_runtime_missing() -> None:
    with (
        patch("app.gateway.browser_capability.importlib.util.find_spec", return_value=None),
        TestClient(_app_with_config(agents_api_enabled=True, browser_enabled=True)) as client,
    ):
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["browser_control"] == {"enabled": False}


def test_features_reports_browser_control_disabled_for_unguarded_cdp() -> None:
    with (
        patch("app.gateway.browser_capability.importlib.util.find_spec", return_value=object()),
        TestClient(
            _app_with_config(
                agents_api_enabled=True,
                browser_enabled=True,
                browser_extra={"cdp_url": "http://127.0.0.1:9222"},
            ),
        ) as client,
    ):
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["browser_control"] == {"enabled": False}


def test_features_reports_the_workspace_profile_and_its_starters() -> None:
    # The frontend cannot decide either of these for itself: the profile is a
    # deployment's choice and the starters are its words.
    ui = UiConfig(
        profile="business",
        starters=[StarterConfig(id="review", title="Monthly review", prompt="Build my monthly review.")],
    )

    with TestClient(_app_with_config(agents_api_enabled=True, ui=ui)) as client:
        payload = client.get("/api/features").json()

    assert payload["ui"]["profile"] == "business"
    assert payload["ui"]["starters"] == [{"id": "review", "title": "Monthly review", "prompt": "Build my monthly review."}]


def test_features_reports_a_developer_deployment_with_an_empty_grid() -> None:
    # What an untouched install serves an administrator: every screen, and the
    # Home it already had. The helper supplies `UiConfig()`, the same value the
    # `AppConfig` default factory builds.
    app = _app_with_config(agents_api_enabled=True)
    _features_reader(app).system_role = "admin"
    with TestClient(app) as client:
        payload = client.get("/api/features").json()

    assert payload["ui"]["profile"] == "developer"
    assert payload["ui"]["starters"] == []


def test_an_operator_can_clear_the_starter_grid() -> None:
    with TestClient(_app_with_config(agents_api_enabled=True, ui=UiConfig(profile="business", starters=[]))) as client:
        payload = client.get("/api/features").json()

    assert payload["ui"]["starters"] == []


def _bundle(tmp_path: Path, brand: dict, *, starters: list | str | None = None, logo: bool = True) -> str:
    root = tmp_path / "tenant"
    root.mkdir()
    if logo:
        (root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 16)
    (root / "brand.json").write_text(json.dumps(brand), encoding="utf-8")
    if starters is not None:
        (root / "starters.json").write_text(starters if isinstance(starters, str) else json.dumps(starters), encoding="utf-8")
    return str(root)


BRAND = {"company_name": "Example Services Co.", "logo": "logo.png", "colors": {"primary": "#0a6b3d", "secondary": "#9ccdb4"}}


def test_features_reports_the_tenant_bundle_s_brand(tmp_path: Path) -> None:
    """The header and the About page take the company from here; the report skill reads the same file."""
    with TestClient(_app_with_config(agents_api_enabled=True, tenant_bundle_path=_bundle(tmp_path, BRAND))) as client:
        payload = client.get("/api/features").json()

    assert payload["branding"] == {"company_name": "Example Services Co.", "colors": {"primary": "#0a6b3d", "secondary": "#9ccdb4"}, "has_logo": True, "provider": {"display_name": None, "support_url": None}}


def test_a_bundle_without_a_picture_still_names_the_company(tmp_path: Path) -> None:
    with TestClient(_app_with_config(agents_api_enabled=True, tenant_bundle_path=_bundle(tmp_path, BRAND, logo=False))) as client:
        payload = client.get("/api/features").json()

    assert payload["branding"]["company_name"] == "Example Services Co."
    assert payload["branding"]["has_logo"] is False


def test_the_bundle_s_starters_replace_the_config_s_when_it_has_a_usable_list(tmp_path: Path) -> None:
    ui = UiConfig(profile="business", starters=[StarterConfig(id="config", title="From config", prompt="Config prompt.")])
    starters = [{"id": "bundle", "title": "From the bundle", "prompt": "Bundle prompt."}]

    with TestClient(_app_with_config(agents_api_enabled=True, ui=ui, tenant_bundle_path=_bundle(tmp_path, BRAND, starters=starters))) as client:
        payload = client.get("/api/features").json()

    assert payload["ui"]["profile"] == "business"
    assert payload["ui"]["starters"] == starters


def test_a_bundle_starter_list_that_breaks_the_rules_leaves_the_config_s_grid(tmp_path: Path) -> None:
    """A typo in the operator's file never empties Home; the problem is journalled and --check names it."""
    ui = UiConfig(profile="business", starters=[StarterConfig(id="config", title="From config", prompt="Config prompt.")])

    with TestClient(_app_with_config(agents_api_enabled=True, ui=ui, tenant_bundle_path=_bundle(tmp_path, BRAND, starters="{not a list"))) as client:
        payload = client.get("/api/features").json()

    assert payload["ui"]["starters"] == [{"id": "config", "title": "From config", "prompt": "Config prompt."}]
    assert payload["branding"]["company_name"] == "Example Services Co.", "one bad file degrades its own field alone"


def test_a_deployment_that_names_no_bundle_reports_no_brand() -> None:
    with TestClient(_app_with_config(agents_api_enabled=True)) as client:
        payload = client.get("/api/features").json()

    assert payload["branding"] == NO_BRANDING


def _features_reader(app):
    reader = SimpleNamespace(id="example", system_role="user", oauth_provider="sso", oauth_id="example")

    @app.middleware("http")
    async def session(request, call_next):
        request.state.user = reader
        return await call_next(request)

    return reader


def test_features_exposes_support_separately_from_customer_identity(tmp_path: Path) -> None:
    (tmp_path / "brand.json").write_text(json.dumps({"company_name": "Customer"}), encoding="utf-8")
    provider = tmp_path / "provider.json"
    provider.write_text(json.dumps({"display_name": "Hosting", "support_url": "https://help.example.test/"}), encoding="utf-8")
    app = _app_with_config(agents_api_enabled=True, tenant_bundle_path=str(tmp_path))
    reader = _features_reader(app)
    with TestClient(app) as client:
        for role in ("user", "admin", "user"):
            reader.system_role = role
            answer = client.get("/api/features")
            assert answer.json()["branding"]["company_name"] == "Customer"
            if role == "user":
                assert answer.json()["branding"]["provider"] == NO_BRANDING["provider"]
                assert "Hosting" not in answer.text
                assert "help.example.test" not in answer.text
        reader.system_role = "admin"
        branding = client.get("/api/features").json()["branding"]
        assert branding["company_name"] == "Customer"
        assert branding["provider"] == {"display_name": "Hosting", "support_url": "https://help.example.test/"}
        provider.write_text(json.dumps({"support_url": "javascript:alert(1)"}), encoding="utf-8")
        assert client.get("/api/features").json()["branding"]["provider"]["support_url"] is None


@pytest.mark.parametrize(
    ("repo", "running", "tool", "expected"),
    [
        (False, False, False, {"available": False, "running": False, "tool_enabled": False}),
        (True, False, True, {"available": True, "running": False, "tool_enabled": False}),
        (True, True, False, {"available": True, "running": True, "tool_enabled": False}),
        (True, True, True, {"available": True, "running": True, "tool_enabled": True}),
    ],
    ids=["no-repo", "repo-service-not-running", "running-tool-off", "running-tool-on"],
)
def test_features_reports_scheduled_tasks_process_state(repo: bool, running: bool, tool: bool, expected: dict) -> None:
    app = _app_with_config(agents_api_enabled=True, scheduled_task_repo_available=repo, scheduler_running=running, scheduler_tool_enabled=tool)
    with TestClient(app) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["scheduled_tasks"] == {**expected, "min_interval_seconds": 60, "max_active_tasks_per_user": 20, "group_notifications": False}


def test_features_reports_the_scheduler_limit_used_by_the_repository() -> None:
    app = _app_with_config(agents_api_enabled=True, scheduled_task_repo_available=True)
    app.state.scheduled_task_repo = SimpleNamespace(max_active_tasks_per_user=3)
    with TestClient(app) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["scheduled_tasks"]["max_active_tasks_per_user"] == 3


@pytest.mark.parametrize("repo", [False, True])
@pytest.mark.parametrize("connections", [None, False, True])
@pytest.mark.parametrize("running", [False, True])
def test_features_group_notifications_require_repository_and_channel_connections(repo, connections, running):
    app = _app_with_config(agents_api_enabled=True, scheduled_task_repo_available=repo, scheduler_running=running, channel_connections_enabled=connections)
    with TestClient(app) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    # Existing tasks remain configurable even while the local poller is stopped.
    assert response.json()["scheduled_tasks"]["group_notifications"] is (repo and connections is True)


class _SqlRunStore:
    async def latest_change(self, *, user_id):
        return None


@pytest.mark.parametrize(
    ("run_store", "read_repo", "available"),
    [
        (None, None, False),
        (SimpleNamespace(), object(), False),  # memory run store: no run-change clock seek
        (_SqlRunStore(), None, False),
        (_SqlRunStore(), object(), True),
    ],
    ids=["memory", "memory-run-store", "no-read-repo", "sql"],
)
def test_features_reports_thread_activity_only_with_sql_persistence(run_store, read_repo, available: bool) -> None:
    """The frontend polls /api/thread-activity only when this says so; a
    missing block on an older backend means unavailable."""
    app = _app_with_config(agents_api_enabled=True)
    app.state.run_store = run_store
    app.state.thread_read_repo = read_repo
    with TestClient(app) as client:
        response = client.get("/api/features")
    assert response.status_code == 200
    assert response.json()["thread_activity"] == {"available": available}


@pytest.mark.parametrize(
    ("provider", "read_runs", "expected"),
    [(None, True, False), (SimpleNamespace(), True, True), (SimpleNamespace(ready=True), True, True), (SimpleNamespace(ready=False), True, False), (SimpleNamespace(ready=1), True, False), (SimpleNamespace(), False, False)],
)
def test_message_search_feature_uses_the_same_caller_and_ready_provider_as_search(provider, read_runs, expected):
    from langgraph.store.memory import InMemoryStore

    from app.gateway.auth.models import User
    from app.gateway.authz import AuthContext
    from app.gateway.routers import search
    from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
    from deerflow.runtime.events.store.memory import MemoryRunEventStore

    user = User(email="reader@example.com")
    app = _app_with_config(agents_api_enabled=True)
    app.include_router(search.router)
    app.state.extensions = SimpleNamespace(workspace_search_providers=(("test", provider),) if provider else ())
    app.state.thread_store = MemoryThreadMetaStore(InMemoryStore())
    app.state.run_event_store = MemoryRunEventStore()
    app.state.run_manager = object()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.auth = AuthContext(user=user, permissions=["threads:read", *(["runs:read"] if read_runs else [])])
        return await call_next(request)

    with TestClient(app) as client:
        assert client.get("/api/features").json()["message_search"] is expected
        query = {"query": "example", "types": ["thread"] if expected else ["thread", "message"]}
        result = client.post("/api/search", json=query)
        assert result.status_code == 200
        assert result.json()["messages_available"] is expected


@pytest.mark.asyncio
async def test_features_expose_operator_agent_connection_switch(startup):
    assert (await _managed_features(startup, agent_connections_enabled=True))["agent_instances"]["connections"] is True
    assert (await _managed_features(startup, agents_api_enabled=False, agent_connections_enabled=True))["agent_instances"]["connections"] is False


@pytest.mark.parametrize("markdown", ["", "# Example Product\n\nVersion 1.4.8"])
def test_features_serves_about_markdown_when_configured(markdown):
    app = _app_with_config(agents_api_enabled=False, ui=UiConfig(about_markdown=markdown))
    reader = _features_reader(app)
    with TestClient(app) as client:
        assert "about_markdown" not in client.get("/api/features").json()["ui"]
        reader.system_role = "admin"
        response = client.get("/api/features")
        reader.system_role = "user"
        assert "about_markdown" not in client.get("/api/features").json()["ui"]

    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["ui"]["about_markdown"] == markdown


def test_managed_file_browser_withholds_personal_remove_without_selection_support(monkeypatch):
    from app.gateway.routers.features import AgentInstancesFeature, FileBrowserFeature, StorageSpacesFeature

    monkeypatch.setattr("app.gateway.routers.features.supports_descriptor_reads", lambda: False)
    feature = FileBrowserFeature.for_storage(StorageSpacesFeature(enabled=True, state="ready"), AgentInstancesFeature(enabled=False))
    assert feature.storage_mode == "spaces"
    assert feature.operations.model_dump() == {
        "personal": ["select", "folder"],
        "shared": ["select", "folder", "remove"],
        "agent": [],
    }
