from unittest.mock import AsyncMock

import pytest
from test_company_keys import PROVIDER_KEY, key, lists  # noqa: F401 - fixture

from app.gateway.provider_keys import company, model_choices
from deerflow.config.app_config import get_app_config
from deerflow.config.model_choices import NO_CHOICES


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["selected-large", "gpt-4.1"])
async def test_replacement_checks_both_names_of_the_only_default_source(lists, monkeypatch, failure):  # noqa: F811
    # The row keeps its original model name when only the credential changes.
    text = lists.path.read_text(encoding="utf-8")
    lists.path.write_text(text.replace(f"api_key: {PROVIDER_KEY}", 'api_key: ""', 1), encoding="utf-8")
    lists.providers["openai"].same_as["selected-large"] = "openai:gpt-4.1"
    current = key("blue", 1, "selected-large", "gpt-4.1-mini")
    lists.hold(current)
    monkeypatch.setattr(model_choices, "_read", AsyncMock(return_value=NO_CHOICES))
    config = get_app_config()
    assert config.default_row() == "large"
    assert config.key_of("large") == current.id
    args = (None, config, [current], lists.providers, current.id)
    await model_choices.check_replacement(*args, {"gpt-4.1-mini"})
    with pytest.raises(company.Conflict, match="default"):
        await model_choices.check_replacement(*args, {failure})
