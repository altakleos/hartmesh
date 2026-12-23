"""The operator's one switch for the technical screens, from the setting to each person's answer."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from fastapi.testclient import TestClient
from test_features_router import _app_with_config, _features_reader
from test_models_authorization import _make_app_config, _make_models_app

from app.gateway.auth_disabled import AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION
from app.gateway.routers import models as models_router
from deerflow.config.ui_config import StarterConfig, UiConfig

PROFILE = Path(__file__).resolve().parents[2] / "deploy" / "compose"
TEMPLATE = PROFILE / "config.yaml"
KEY = "HARTMESH_TECHNICAL_SCREENS"
BASE = {
    "DATABASE_URL": "postgresql://deerflow:x@postgres:5432/deerflow",
    "DEER_FLOW_STREAM_BRIDGE_REDIS_URL": "redis://:x@redis:6379/0",
    "HARTMESH_LOCAL_PASSWORDS": "allowed",
    "HARTMESH_LOCAL_REGISTRATION": "closed",
}
SWITCH = {"absent": {}, "on": {KEY: "on"}}


@pytest.fixture(scope="module")
def renderer() -> Iterator[ModuleType]:
    name = "hartmesh_render_config_technical_screens_test"
    spec = importlib.util.spec_from_file_location(name, PROFILE / "gateway" / "render_config.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(name, None)


def _ui(renderer: ModuleType, extra: dict[str, str], template: dict | None = None) -> dict:
    text = TEMPLATE.read_text(encoding="utf-8") if template is None else yaml.safe_dump(template)
    rendered, _ = renderer.render_text(text, renderer.load_catalog(PROFILE / "providers"), {**BASE, **extra})
    return yaml.safe_load(rendered)["ui"]


def _template(**ui: object) -> dict:
    document = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    document["ui"] = {**document["ui"], **ui}
    return document


@pytest.mark.parametrize(("switch", "profile"), [("absent", "business"), ("on", "developer")])
def test_the_variable_alone_selects_the_profile(renderer, switch, profile) -> None:
    template = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))["ui"]
    assert "profile" not in template
    # Nothing but the one key there is: a release before this one refuses a key it doesn't know.
    assert _ui(renderer, SWITCH[switch]) == {**template, "profile": profile}


@pytest.mark.parametrize("value", ["off", "", "yes", "ON", " on", "true"])
def test_any_other_value_refuses_the_start_in_one_line_and_keeps_the_config(renderer, monkeypatch, tmp_path, capsys, value) -> None:
    for key, setting in {**BASE, KEY: value}.items():
        monkeypatch.setenv(key, setting)
    output = tmp_path / "config.yaml"
    output.write_text("ui:\n  profile: business\n", encoding="utf-8")

    assert renderer.main(["--template", str(TEMPLATE), "--catalog", str(PROFILE / "providers"), "--output", str(output)]) == 1

    captured = capsys.readouterr()
    assert captured.err == f"render_config: refusing to render: {KEY} must be `on` or absent\n"
    assert captured.out == ""
    assert output.read_text(encoding="utf-8") == "ui:\n  profile: business\n"


@pytest.mark.parametrize("switch", SWITCH)
@pytest.mark.parametrize("before", ["business", "developer"])
def test_a_config_an_earlier_start_rendered_decides_nothing(renderer, monkeypatch, tmp_path, switch, before) -> None:
    for key, setting in {**BASE, **SWITCH[switch]}.items():
        monkeypatch.setenv(key, setting)
    if switch == "absent":
        monkeypatch.delenv(KEY, raising=False)
    output = tmp_path / "config.yaml"
    output.write_text(f"ui:\n  profile: {before}\n", encoding="utf-8")

    assert renderer.main(["--template", str(TEMPLATE), "--catalog", str(PROFILE / "providers"), "--output", str(output)]) == 0

    assert yaml.safe_load(output.read_text(encoding="utf-8"))["ui"]["profile"] == ("developer" if switch == "on" else "business")


@pytest.mark.parametrize("switch", SWITCH)
@pytest.mark.parametrize("profile", ["business", "developer", "anything"])
def test_a_kept_template_that_still_carries_the_key_starts_and_is_told_so(renderer, monkeypatch, tmp_path, capsys, switch, profile) -> None:
    monkeypatch.delenv(KEY, raising=False)
    for key, setting in {**BASE, **SWITCH[switch]}.items():
        monkeypatch.setenv(key, setting)
    template, output = tmp_path / "template.yaml", tmp_path / "config.yaml"
    template.write_text(yaml.safe_dump(_template(profile=profile)), encoding="utf-8")

    assert renderer.main(["--template", str(template), "--catalog", str(PROFILE / "providers"), "--output", str(output)]) == 0

    assert yaml.safe_load(output.read_text(encoding="utf-8"))["ui"]["profile"] == ("developer" if switch == "on" else "business")
    assert [line for line in capsys.readouterr().err.splitlines() if "ui.profile" in line] == [f"ui.profile: ignored template setting; {KEY} selects it"]


def test_the_shipped_template_is_not_told_so(renderer, capsys) -> None:
    _ui(renderer, {})
    assert "ui.profile" not in capsys.readouterr().err


def test_the_switch_leaves_home_s_starters_alone(renderer) -> None:
    template = _template()
    for starters in ("as shipped", "left out", None, []):
        if starters == "left out":
            del template["ui"]["starters"]
        elif starters != "as shipped":
            template["ui"]["starters"] = starters
        off, on = (UiConfig.model_validate(_ui(renderer, SWITCH[switch], template)).starters for switch in ("absent", "on"))
        assert on == off, starters
        assert bool(off) is (starters != [])


def test_the_operator_finds_the_variable_where_the_settings_are_listed() -> None:
    assert f"\n#{KEY}=on\n" in (PROFILE / ".env.example").read_text(encoding="utf-8")
    readme = (PROFILE / "README.md").read_text(encoding="utf-8")
    assert f"| `{KEY}` |" in readme and "### Technical screens" in readme


PEOPLE = {
    "administrator": ("admin", AUTH_SOURCE_SESSION),
    "colleague": ("user", AUTH_SOURCE_SESSION),
    "administrator's token": ("admin", AUTH_SOURCE_PAT),
}


@pytest.mark.parametrize("person", PEOPLE)
@pytest.mark.parametrize("profile", ["business", "developer"])
def test_features_answers_each_person(monkeypatch, profile, person) -> None:
    role, source = PEOPLE[person]
    # The model notices of an administrator's session need a whole configuration.
    monkeypatch.setattr("app.gateway.provider_keys.model_notices.in_memory", lambda config: SimpleNamespace(asks=lambda: None))
    app = _app_with_config(agents_api_enabled=True, ui=UiConfig(profile=profile, starters=[StarterConfig(id="one", title="One", prompt="Do one.")]))
    reader = _features_reader(app)
    reader.system_role = role

    @app.middleware("http")
    async def signed_in(request, call_next):
        request.state.auth_source = source
        return await call_next(request)

    with TestClient(app) as client:
        ui = client.get("/api/features").json()["ui"]

    shown = profile == "developer" and person == "administrator"
    assert ui == {
        "profile": "developer" if shown else "business",
        "technical_screens": shown,
        "starters": [{"id": "one", "title": "One", "prompt": "Do one."}],
    }


@pytest.mark.parametrize("person", [*PEOPLE, "nobody"])
@pytest.mark.parametrize("counting", [True, False])
@pytest.mark.parametrize("profile", ["business", "developer"])
def test_token_counts_are_answered_for_each_person(monkeypatch, profile, counting, person) -> None:
    role, source = PEOPLE.get(person, (None, None))
    user = SimpleNamespace(id="example", system_role=role, oauth_provider=None, oauth_id=None) if role else None
    config = _make_app_config(["example"])
    config.ui = UiConfig(profile=profile)
    config.token_usage.enabled = counting
    monkeypatch.setattr(models_router, "get_optional_user_from_request", AsyncMock(return_value=user))
    monkeypatch.setattr(models_router, "_resolve_bound_owner_for_model_list", AsyncMock(return_value=None))
    app = _make_models_app(config)

    @app.middleware("http")
    async def signed_in(request, call_next):
        request.state.user, request.state.auth_source = user, source
        return await call_next(request)

    with TestClient(app) as client:
        answer = client.get("/api/models").json()

    assert answer["token_usage"] == {"enabled": counting and profile == "developer" and person == "administrator"}
    assert [model["name"] for model in answer["models"]] == ["example"]
    assert config.token_usage.enabled is counting, "hiding a count is no reason to stop counting"


def test_counting_and_limits_are_rendered_alike_with_and_without_the_switch(renderer) -> None:
    catalog = renderer.load_catalog(PROFILE / "providers")
    off, on = (yaml.safe_load(renderer.render_text(TEMPLATE.read_text(encoding="utf-8"), catalog, {**BASE, **SWITCH[switch]})[0]) for switch in ("absent", "on"))
    assert off.pop("ui") != on.pop("ui")
    assert off == on
