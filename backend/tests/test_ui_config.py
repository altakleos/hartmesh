"""The deployment's say over what a workspace shows.

`ui.profile` decides whether administrators are shown the technical screens,
and `ui.starters` is no longer read. The profile is presentation: hiding a screen
is not authorization — the routes behind them are unchanged and `authorization`
has no permission covering them; `system_role` is what limits a person.
"""

import json
from types import SimpleNamespace

import pytest
import yaml
from pydantic import ValidationError

from deerflow.config import ui_config
from deerflow.config.app_config import AppConfig
from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME, MAX_PRODUCT_NAME_CHARS, UiConfig, product_name


def test_a_deployment_that_says_nothing_keeps_every_surface() -> None:
    # A deployment that never heard of the switch keeps its administrators'
    # screens; only a compose installation asks its operator for them.
    assert UiConfig().profile == "developer"


def test_only_the_two_profiles_are_profiles() -> None:
    with pytest.raises(ValidationError):
        UiConfig(profile="kiosk")


def test_an_unknown_key_is_a_mistake_worth_reporting() -> None:
    with pytest.raises(ValidationError):
        UiConfig(icon="📊")


def test_a_ui_block_in_config_yaml_reaches_the_config(tmp_path, monkeypatch) -> None:
    # The seam the endpoint actually reads: YAML on disk, through
    # `AppConfig.from_file`, to the `ui` field. Nothing else covers it.
    extensions_path = tmp_path / "extensions_config.json"
    extensions_path.write_text(json.dumps({"mcpServers": {}, "skills": {}}), encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions_path))

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
                "models": [{"name": "m", "use": "langchain_openai:ChatOpenAI", "model": "gpt-test"}],
                "ui": {
                    "profile": "business",
                    "starters": [{"id": "review", "title": "Monthly review", "prompt": "Build my monthly review."}],
                },
            }
        ),
        encoding="utf-8",
    )

    ui = AppConfig.from_file(str(config_path)).ui

    assert ui.profile == "business"
    assert "starters" not in ui.model_dump()


def test_a_config_without_a_ui_block_still_has_one(tmp_path, monkeypatch) -> None:
    extensions_path = tmp_path / "extensions_config.json"
    extensions_path.write_text(json.dumps({"mcpServers": {}, "skills": {}}), encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions_path))

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
                "models": [{"name": "m", "use": "langchain_openai:ChatOpenAI", "model": "gpt-test"}],
            }
        ),
        encoding="utf-8",
    )

    ui = AppConfig.from_file(str(config_path)).ui

    assert ui.profile == "developer"


def test_the_product_is_hartmesh_until_the_operator_names_it() -> None:
    assert UiConfig().product_name == DEFAULT_PRODUCT_NAME == "HartMesh"


def test_an_operator_can_name_the_product() -> None:
    assert UiConfig(product_name="  Acme Assist ").product_name == "Acme Assist"
    # The spaces around a name are not part of it, so they do not count toward its length.
    padded = f"  {'x' * MAX_PRODUCT_NAME_CHARS}  "
    assert UiConfig(product_name=padded).product_name == "x" * MAX_PRODUCT_NAME_CHARS


def test_a_product_name_is_a_short_line_of_words() -> None:
    # It is the heading on the sign-in page and the browser tab's title: blank
    # would leave both empty, and a newline or a reordering mark makes it read
    # as something other than what was typed.
    for bad in ("", "   ", "Acme\nAssist", "Acme\u202eAssist", "x" * (MAX_PRODUCT_NAME_CHARS + 1)):
        with pytest.raises(ValidationError):
            UiConfig(product_name=bad)


def test_product_name_follows_the_live_config() -> None:
    assert product_name(SimpleNamespace(ui=UiConfig(product_name="Acme Assist"))) == "Acme Assist"
    assert product_name(SimpleNamespace(ui=UiConfig())) == "HartMesh"
    assert product_name(None) == "HartMesh"
    assert product_name(SimpleNamespace(sandbox=None)) == "HartMesh"


def test_about_markdown_defaults_to_builtin_content():
    assert UiConfig().about_markdown is None


@pytest.mark.parametrize("content", ["", "# Example Product\n\n| Component | Version |\n| --- | --- |\n| Engine | 2.0 |"])
def test_about_markdown_preserves_operator_content(content):
    assert UiConfig(about_markdown=content).about_markdown == content


@pytest.mark.parametrize("content", [False, ["version"], "a" * 16_385])
def test_about_markdown_refuses_invalid_config(content):
    with pytest.raises(ValidationError, match="about_markdown"):
        UiConfig(about_markdown=content)


def test_about_markdown_is_literal_while_other_ui_fields_expand(tmp_path, monkeypatch):
    monkeypatch.setenv("ABOUT_LITERAL_TEST", "not the configured content")
    monkeypatch.setenv("ABOUT_PRODUCT_TEST", "Example Product")
    path = tmp_path / "config.yaml"
    path.write_text(
        'sandbox:\n  use: deerflow.sandbox.local:LocalSandboxProvider\nui:\n  product_name: "$ABOUT_PRODUCT_TEST"\n  about_markdown: "$ABOUT_LITERAL_TEST"\n',
        encoding="utf-8",
    )
    ui = AppConfig.from_file(str(path)).ui
    assert ui.about_markdown == "$ABOUT_LITERAL_TEST"
    assert ui.product_name == "Example Product"


def test_a_configuration_with_starters_starts_and_says_once_that_they_are_unread(monkeypatch, caplog) -> None:
    monkeypatch.setattr(ui_config, "_said_starters_unread", False)

    for starters in ([{"id": "review", "title": "A", "prompt": "B"}], "anything at all"):
        UiConfig(starters=starters)

    assert [record.getMessage() for record in caplog.records if "ui.starters" in record.getMessage()] == ["ui.starters is not read any more; the new chat's rows come from starters.json"]
