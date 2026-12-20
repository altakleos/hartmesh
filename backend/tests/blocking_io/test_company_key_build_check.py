"""Laying the company's keys over the lists blocks nothing, the check of whether a key can be built included.

``get_app_config()`` calls ``apply_company_keys`` each time, and so do the
embedded client's listings. A key whose entry the model factory would refuse
is found without building its client: nothing is opened, read, looked up or
connected. The client's module is imported at collection, as the Gateway
imports it in a worker thread before the first merge; the configuration and
the catalogue are read in a worker thread too.
"""

from __future__ import annotations

import asyncio

import langchain_anthropic  # noqa: F401 - the client's module, imported at collection
import pytest

import deerflow.models.factory  # noqa: F401 - imported at collection
from deerflow.config import company_keys
from deerflow.config.app_config import AppConfig
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers

pytestmark = pytest.mark.asyncio

_LISTS = {
    "sandbox": {"use": "test"},
    "models": [{"name": "claude", "model_provider": "anthropic", "use": "langchain_anthropic:ChatAnthropic", "model": "claude-test", "api_key": "provider-key-stand-in", "max_retries": 0}],
}


async def test_the_build_check_of_each_key_blocks_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    # Where tenants write the addresses, Anthropic's client cannot be called at a typed-in address.
    monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
    lists, catalogue = await asyncio.to_thread(lambda: (AppConfig.model_validate(_LISTS), load_providers(None)))
    typed = CompanyKey(id="typed", sequence=1, provider="anthropic", address="https://claude.example.test", key="typed-stand-in", models=("claude-test",), first=True, own_address=False)
    own = CompanyKey(id="own", sequence=2, provider="anthropic", address=catalogue.providers["anthropic"].address, key="own-stand-in", models=("claude-test",))
    assert company_keys.hold([typed, own], catalogue.providers, version=1)

    merged = company_keys.apply_company_keys(lists)

    row = merged.get_model_config("claude")
    assert row.model_extra["api_key"] == "provider-key-stand-in"
    assert row.fallbacks == ["claude~own"]
    assert merged.get_model_config("claude~typed") is None
