"""``move.py``: the ``provider_keys`` rows and the saved-models file, written into ``company_model_keys``.

Each case builds the state the earlier release leaves behind: the compose
profile's own renderer and catalogue, a database, and the runtime home, filled
by that release's own writers (``ProviderKeyService.put`` for a key saved under
"Provider keys", ``ManagedModelStore.save`` for what the ``/api/managed-models``
routes stored). ``Install.today()`` is what that release's start
gives; ``Install.start()`` is this release's start, the path the Gateway runs
(``start_key_stores``, then the configuration read again when it says so).
Requests go to the ``provider`` fixture's HTTP transport, which records each key
and returns 503 for the keys in ``refused``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from test_company_keys import ANSWER, agent, ask

from app.gateway.provider_keys import company
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV
from app.gateway.provider_keys.move import start_key_stores
from app.gateway.provider_keys.profile import PROFILE_DIR_ENV
from app.gateway.provider_keys.service import ProviderKeyService
from deerflow.config import company_keys, managed_models, model_choices
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.managed_models import ManagedModel, ManagedModelStore
from deerflow.models.factory import create_chat_model
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine
from deerflow.persistence.provider_keys import ProviderKeyRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE = REPO_ROOT / "deploy" / "compose"
SECRET = "w" * 44
SEED = "seed-stand-in-key-environment-0001"
SAVED = "saved-stand-in-key-in-the-product-0002"
OTHER = "saved-stand-in-key-in-the-product-0003"
SEARCH = "saved-stand-in-key-for-a-search-0004"
OWN_ADDRESS = "https://llm.example.test/v1"
ADMIN = {"actor_id": "admin-1", "actor_email": "admin@example.com"}


def _catalog_variables() -> list[str]:
    return sorted({yaml.safe_load(path.read_text(encoding="utf-8"))["env"] for path in (PROFILE / "providers").rglob("*.yaml")})


class Install:
    """A deployment as the earlier release left it, and the starts of either release on it."""

    def __init__(self, root: Path, profile: Path, seed: dict[str, str], monkeypatch) -> None:
        self.root = root
        self.profile = profile
        self.seed = seed
        self.monkeypatch = monkeypatch
        self.base = root / "home" / "config.yaml"
        self.service: ProviderKeyService | None = None
        self.reread: bool | None = None

    def stop(self) -> None:
        """The process ends: the next starts with the deployment's environment and the base render."""
        from deerflow.config.extensions_config import reset_extensions_config

        for name in _catalog_variables():
            if name in self.seed:
                os.environ[name] = self.seed[name]
            else:
                os.environ.pop(name, None)
        os.environ["DEER_FLOW_CONFIG_PATH"] = str(self.base)
        self.base.with_name("config.effective.yaml").unlink(missing_ok=True)
        renderer = ProviderKeyService.from_environ(None)._renderer
        self.base.write_text(renderer.render(os.environ), encoding="utf-8")
        reset_app_config()
        reset_extensions_config()
        company_keys.forget()
        model_choices.forget_choices()
        self.monkeypatch.setattr(managed_models, "_cache", None)

    def earlier(self) -> ProviderKeyService:
        service = ProviderKeyService.from_environ(ProviderKeyRepository(get_session_factory()))
        assert service is not None
        return service

    def save_key(self, provider: str, key: str) -> None:
        """What an administrator's "Provider keys" PUT stored in the earlier release."""
        self.stop()
        asyncio.run(self.earlier().put(provider, key, **ADMIN))
        self.stop()

    def save_model(self, **fields) -> ManagedModel:
        """What an administrator's ``PUT /api/managed-models`` stored in the earlier release."""
        return ManagedModelStore().save(ManagedModel(**fields), expected_revision=None)

    def today(self):
        """What the earlier release's start gives: its stored keys applied, its saved models merged."""
        self.stop()
        asyncio.run(self.earlier().start())
        return get_app_config()

    def start(self):
        """This release's start as ``deps.langgraph_runtime`` runs it: the configuration is read again only when the key stores say so."""
        self.stop()
        config = get_app_config()
        self.service, self.reread = asyncio.run(start_key_stores(get_session_factory(), config))
        return get_app_config() if self.reread else config

    def company(self):
        return asyncio.run(company.keys(get_session_factory()))

    def earlier_rows(self) -> set[str]:
        return set(asyncio.run(ProviderKeyRepository(get_session_factory()).stored()))

    def catalog(self) -> Path:
        return ManagedModelStore().path


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    profile = tmp_path / "profile"
    for directory in ("gateway", "providers"):
        shutil.copytree(PROFILE / directory, profile / directory)
    template = yaml.safe_load((PROFILE / "config.yaml").read_text(encoding="utf-8"))
    # One attempt per key: the chain of keys, not a retry, decides what answers.
    template["llm_call"] = {"retry_max_attempts": 1, "retry_base_delay_ms": 0, "retry_cap_delay_ms": 0, "burst_retry_base_delay_ms": 0}
    (profile / "config.yaml").write_text(yaml.safe_dump(template, sort_keys=False), encoding="utf-8")
    for name in (*_catalog_variables(), "HARTMESH_MODELS_FILE", PREVIOUS_WRAPPING_KEY_ENV, "DEER_FLOW_TENANT_WRITTEN_ENDPOINTS"):
        monkeypatch.delenv(name, raising=False)
    extensions = tmp_path / "extensions_config.json"
    extensions.write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    values = {
        "DATABASE_URL": "postgresql://deerflow:x@postgres:5432/deerflow",
        "DEER_FLOW_STREAM_BRIDGE_REDIS_URL": "redis://:x@redis:6379/0",
        "HARTMESH_LOCAL_PASSWORDS": "allowed",
        "HARTMESH_LOCAL_REGISTRATION": "closed",
        "HARTMESH_MODEL_VERIFY": "on",
        PROFILE_DIR_ENV: str(profile),
        WRAPPING_KEY_ENV: SECRET,
        "DEER_FLOW_CONFIG_PATH": str(tmp_path / "home" / "config.yaml"),
        "DEER_FLOW_EXTENSIONS_CONFIG_PATH": str(extensions),
        "DEER_FLOW_HOME": str(tmp_path / "home"),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "home").mkdir()
    asyncio.run(init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/gateway.db", sqlite_dir=str(tmp_path)))
    made = Install(tmp_path, profile, {}, monkeypatch)
    try:
        yield made
    finally:
        asyncio.run(close_engine())
        reset_app_config()
        company_keys.forget()


def seeded(install: Install, **values: str) -> Install:
    """The deployment's ``.env`` carries these keys."""
    install.seed.update(values)
    for name, value in values.items():
        install.monkeypatch.setenv(name, value)
    return install


@pytest.fixture
def provider(monkeypatch):
    """A model provider that answers every key it is not told to refuse, and records each request."""
    stand_in = SimpleNamespace(seen=[], refused=set())

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        key = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ")
        headers = {name: value for name, value in request.headers.items() if name not in ("authorization", "x-api-key", "content-length")}
        stand_in.seen.append(SimpleNamespace(key=key, host=request.url.host, path=request.url.path, body=body, headers=headers))
        if key in stand_in.refused:
            return httpx.Response(503, json={"error": {"message": "unavailable"}}, headers={"x-should-retry": "false"}, request=request)
        message = {"role": "assistant", "content": ANSWER}
        reply = {"id": "chatcmpl-1", "object": "chat.completion", "created": 1800000000, "model": body.get("model"), "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}
        return httpx.Response(200, json={**reply, "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}, request=request)

    def handle(self, request):
        request.read()
        return answer(request)

    async def handle_async(self, request):
        await request.aread()
        return answer(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    return stand_in


def names(config) -> list[str]:
    return [model.name for model in config.rows()]


def keys_asked(provider) -> list[str]:
    return [request.key for request in provider.seen]


# ── what each kind of saved key becomes ───────────────────────────────────────


def test_empty_stores_leave_the_rendered_config_unchanged(install):
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    before = install.today()
    after = install.start()

    assert names(after) == names(before) == ["deepseek-v4", "kimi-k3.1-pro"]
    assert after.models[0].name == before.models[0].name
    assert [model.model_dump() for model in after.models] == [model.model_dump() for model in before.models]
    assert install.company() == []
    assert install.reread is False


def test_start_key_stores_asks_for_a_reread_when_only_saved_models_moved(install, provider):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    config = install.start()

    # No provider_keys row was applied, but the holder now has a key the configuration read before lacks.
    assert install.earlier_rows() == set() and not install.catalog().exists()
    assert install.reread is True
    assert names(config) == ["alpha"]
    assert ask(agent("alpha", config)) == ANSWER
    assert keys_asked(provider) == [SAVED]


def test_saved_key_is_tried_before_env_key(install, provider):
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    config = install.start()

    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED]
    provider.seen.clear()
    provider.refused = {SAVED}
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, SEED]
    (key,) = install.company()
    assert (key.provider, key.first, key.setting) == ("deepseek", True, "DEEPSEEK_API_KEY")
    assert install.earlier_rows() == set()


def test_two_provider_setting_moves_to_a_row_at_each_provider(install, provider):
    install.save_key("volcengine", SAVED)
    before = install.today()
    config = install.start()

    assert names(config) == names(before) == ["doubao-seed-2.0-lite", "glm-5.3-cp", "deepseek-v4-pro-cp"]
    by_provider = {key.provider: key for key in install.company()}
    assert set(by_provider) == {"doubao", "doubao-coding"}
    assert [model["name"] for model in by_provider["doubao"].models] == ["doubao-seed-2.0-lite"]
    assert [model["name"] for model in by_provider["doubao-coding"].models] == ["glm-5.3-cp", "deepseek-v4-pro-cp"]
    for name in names(config):
        assert ask(agent(name, config)) == ANSWER
    assert [(request.key, request.path) for request in provider.seen] == [
        (SAVED, "/api/v3/chat/completions"),
        (SAVED, "/api/coding/v3/chat/completions"),
        (SAVED, "/api/coding/v3/chat/completions"),
    ]


def test_moved_key_without_env_key_sends_the_same_request_from_the_first_row(install, provider):
    # DeepSeek's file comes before Moonshot's: the saved key's rows were first, and the default.
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    before = install.today()
    assert ask(agent("deepseek-v4", before)) == ANSWER
    sent_before = provider.seen.pop()

    after = install.start()
    assert names(after) == names(before) == ["deepseek-v4", "kimi-k3.1-pro"]
    assert after.models[0].name == "deepseek-v4"
    assert ask(agent("deepseek-v4", after)) == ANSWER
    (sent,) = provider.seen
    assert (sent.key, sent.host, sent.path, sent.body, sent.headers) == (SAVED, sent_before.host, sent_before.path, sent_before.body, sent_before.headers)
    (key,) = install.company()
    assert (key.provider, key.first) == ("deepseek", False)


def _earlier_form_models_file(install: Install) -> None:
    """The deployer's ``HARTMESH_MODELS_FILE`` in the earlier form: a plain list of models."""
    house = install.root / "operator" / "models.yaml"
    house.parent.mkdir()
    house.write_text(
        yaml.safe_dump({"models": [{"name": "house", "display_name": "House", "use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek", "model": "deepseek-v4-pro", "api_key": "$DEEPSEEK_API_KEY"}]}),
        encoding="utf-8",
    )
    install.monkeypatch.setenv("HARTMESH_MODELS_FILE", str(house))


def test_earlier_form_models_file_moves_the_key_with_no_models(install, provider):
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("openai", SAVED)
    _earlier_form_models_file(install)
    config = install.start()

    (key,) = install.company()
    assert (key.provider, key.models, key.setting) == ("openai", [], "OPENAI_API_KEY")
    assert company.read_key(key, company.cipher()).key == SAVED
    assert names(config) == ["house"]
    assert ask(agent("house", config)) == ANSWER
    assert keys_asked(provider) == [SEED]
    assert install.earlier_rows() == set()


def test_earlier_form_models_file_refuses_add_and_replace(install):
    from app.gateway.provider_keys.service import ProviderKeysRefused

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("openai", SAVED)
    _earlier_form_models_file(install)
    install.start()
    moved = _holders(install)

    # Replacing the moved key, and adding one for a provider with none.
    for provider_id, key in (("openai", REPLACED), ("moonshot", OTHER)):
        with pytest.raises(ProviderKeysRefused) as refused:
            asyncio.run(install.service.put(provider_id, key, **ADMIN))
        assert (refused.value.code, refused.value.status) == ("operator_model_file", 409)
    assert _holders(install) == moved == [("OPENAI_API_KEY", False, [], SAVED)]


def test_unopenable_key_moves_sealed_and_marked_unreadable(install):
    install.save_key("openai", SAVED)
    # A secret that does not open what the previous release saved.
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()

    (key,) = install.company()
    assert (key.provider, key.unreadable, key.setting, key.last_four) == ("openai", True, "OPENAI_API_KEY", None)
    assert company.describe(key, company.cipher(), {})["readable"] is False
    assert install.earlier_rows() == set()
    (held,) = company_keys.held().keys
    assert held.key is None


@pytest.mark.parametrize("second", ["the-right-secret", "both-secrets"])
def test_reopen_moved_keys_reseals_under_the_current_secret(install, provider, second):
    install.save_key("deepseek", SAVED)
    # The upgrade starts with a new secret and without the one the key was saved under.
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    (key,) = install.company()
    assert key.unreadable

    if second == "the-right-secret":
        install.monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    else:
        install.monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
    config = install.start()
    (key,) = install.company()
    assert not key.unreadable and company.read_key(key, company.cipher()).key == SAVED
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED]


def test_reopen_moved_keys_joins_an_equal_row(install):
    install.save_key("deepseek", SAVED)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    # Meanwhile an administrator adds the same value as a company key at DeepSeek.
    actor = company.Actor("admin-1", "admin")
    asyncio.run(company.change(get_session_factory(), company.new_key("deepseek", "https://api.deepseek.com", actor, False), actor, "added", key=SAVED, models=[{"id": "deepseek-v4-pro"}]))
    assert len(install.company()) == 2

    install.monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
    install.start()
    assert _holders(install) == [("DEEPSEEK_API_KEY", False, ["deepseek-v4-pro", "deepseek-v4"], SAVED)]


def test_reopen_moved_keys_without_a_secret_returns_zero(install):
    from app.gateway.provider_keys.move import reopen_moved_keys

    install.save_key("deepseek", SAVED)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()

    assert asyncio.run(reopen_moved_keys(get_session_factory(), environ={})) == 0
    (key,) = install.company()
    assert key.unreadable


def test_unopened_provider_key_keeps_the_saved_models_in_their_file(install, provider):
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    # The second start finds the Provider key already moved, sealed and marked.
    for _ in range(2):
        config = install.start()
        assert install.catalog().exists()
        assert [(key.setting, key.unreadable) for key in install.company()] == [("DEEPSEEK_API_KEY", True)]
        assert "alpha" in names(config)

    install.monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    config = install.start()
    assert not install.catalog().exists()
    assert _holders(install) == sorted([("DEEPSEEK_API_KEY", False, ["deepseek-v4"], SAVED), (None, False, ["alpha"], OTHER)], key=repr)
    assert ask(agent("alpha", config)) == ANSWER
    assert keys_asked(provider) == [OTHER]


COMPANY_KEY = "company-stand-in-key-added-under-the-secret-0007"


def _company_key_and_a_saved_model(install: Install) -> None:
    """A company key added under the secret, with no setting, beside a model an earlier release saved."""
    install.stop()
    actor = company.Actor("admin-1", "admin")
    added = company.new_key("deepseek", "https://api.deepseek.com", actor, False)
    asyncio.run(company.change(get_session_factory(), added, actor, "added", key=COMPANY_KEY, models=[{"id": "deepseek-v4-pro"}]))
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)


def test_company_key_no_secret_opens_keeps_the_saved_models_in_their_file(install, provider, caplog):
    _company_key_and_a_saved_model(install)
    catalog = install.catalog()

    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    with caplog.at_level("WARNING", logger="app.gateway.provider_keys.move"):
        install.start()
    assert catalog.exists() and catalog.with_name("key").exists()
    assert [[model.get("name", model["id"]) for model in key.models] for key in install.company()] == [["deepseek-v4-pro"]]
    warning = next(record.getMessage() for record in caplog.records if "saved models stay in their file" in record.getMessage())
    assert "the company key for deepseek" in warning and PREVIOUS_WRAPPING_KEY_ENV in warning
    assert "under Provider keys" not in warning and "/api/company-model-keys" in warning

    install.monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    config = install.start()
    assert not catalog.exists()
    assert ask(agent("alpha", config)) == ANSWER and keys_asked(provider) == [OTHER]


def test_replaced_unreadable_key_is_used_and_the_saved_models_move(install, provider):
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    (row,) = install.company()
    assert row.unreadable and install.catalog().exists()
    # The administrator replaces the key no secret opens, under the secret the Gateway now has.
    asyncio.run(company.change(get_session_factory(), row, company.Actor("admin-1", "admin"), "replaced", key=REPLACED))

    config = install.start()
    assert not install.catalog().exists()
    assert ask(agent("alpha", config)) == ANSWER and keys_asked(provider) == [OTHER]
    provider.seen.clear()
    assert ask(agent("deepseek-v4", config)) == ANSWER and keys_asked(provider) == [REPLACED]


def _two_settings_at_deepseek(monkeypatch) -> None:
    """MOONSHOT_API_KEY's rows name DeepSeek too, as in a pack where DeepSeek takes either setting."""
    from app.gateway.provider_keys import move
    from app.gateway.provider_keys import service as service_module

    real = service_module.setting_rows

    def rows(renderer, environ, variables, applying=True):
        found = real(renderer, environ, [variable for variable in variables if variable != "MOONSHOT_API_KEY"], applying=applying)
        if "MOONSHOT_API_KEY" in variables:
            found["MOONSHOT_API_KEY"] = {"deepseek": [{"id": "deepseek-v4-pro", "name": "moonshot-row", "entry": {"model": "deepseek-v4-pro"}}]}
        return found

    monkeypatch.setattr(move, "setting_rows", rows)
    monkeypatch.setattr(service_module, "setting_rows", rows)


def _status(install: Install, variable: str) -> tuple[str, str]:
    entry = next(entry for entry in asyncio.run(install.service.status())["providers"] if entry["variable"] == variable)
    return entry["product_key"], entry["source"]


def test_value_another_setting_holds_leaves_the_setting_in_provider_keys(install):
    from app.gateway.provider_keys.model_choices import choose_default
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.save_key("deepseek", SAVED)
    install.save_key("moonshot", SAVED)
    _two_settings_at_deepseek(install.monkeypatch)
    install.start()

    assert [key.setting for key in install.company()] == ["DEEPSEEK_API_KEY"]
    assert install.earlier_rows() == {"MOONSHOT_API_KEY"}
    assert _status(install, "MOONSHOT_API_KEY") == ("set", "product")
    # A new value for it is refused, saying where to read why.
    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(install.service.put("moonshot", OTHER, **ADMIN))
    assert (refused.value.code, refused.value.status) == ("unknown_provider", 409)
    assert "`cn models` gives the reason" in refused.value.message and "has not completed" not in refused.value.message
    # Removing the first setting's key leaves the second's where it is; the default it alone
    # serves is another model first.
    config = get_app_config()
    other = next(row.name for row in config.rows() if row.name != config.default_row())
    asyncio.run(choose_default(get_session_factory(), other, company.Actor("admin-1", "admin")))
    asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert install.company() == [] and install.earlier_rows() == {"MOONSHOT_API_KEY"}
    assert _status(install, "MOONSHOT_API_KEY") == ("set", "product")


def test_reopened_value_another_setting_holds_goes_back_to_provider_keys(install):
    install.save_key("deepseek", SAVED)
    install.save_key("moonshot", SAVED)
    _two_settings_at_deepseek(install.monkeypatch)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    assert sorted((key.setting, key.unreadable) for key in install.company()) == [("DEEPSEEK_API_KEY", True), ("MOONSHOT_API_KEY", True)]

    install.monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
    install.start()
    assert [(key.setting, key.unreadable) for key in install.company()] == [("DEEPSEEK_API_KEY", False)]
    assert install.earlier_rows() == {"MOONSHOT_API_KEY"}
    assert _status(install, "MOONSHOT_API_KEY") == ("set", "product")


def test_company_key_request_matches_the_env_key_request(install, provider):
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    today = create_chat_model("deepseek-v4", app_config=install.today(), attach_tracing=False)
    config = install.start()

    provider.refused = {SAVED}
    assert ask(agent("deepseek-v4", config)) == ANSWER
    company_request, own_request = provider.seen
    assert (company_request.key, own_request.key) == (SAVED, SEED)
    assert (company_request.path, company_request.body, company_request.headers) == (own_request.path, own_request.body, own_request.headers)
    # Its limits and timeouts are the row's, as today's client for the row has them.
    for name in ("deepseek-v4", "deepseek-v4~provider"):
        client = create_chat_model(name, app_config=config, attach_tracing=False, stand_in_for="deepseek-v4")
        assert (client.request_timeout, client.max_retries, client.max_tokens, client.api_base) == (today.request_timeout, today.max_retries, today.max_tokens, today.api_base)


def test_move_merges_saved_model_keys_by_decrypted_value_at_an_address(install, provider):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="beta", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="gamma", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    config = install.start()

    keys = install.company()
    assert [(key.provider, key.address, [model["name"] for model in key.models]) for key in keys] == [(None, OWN_ADDRESS, ["alpha", "beta"]), (None, OWN_ADDRESS, ["gamma"])]
    assert names(config) == ["alpha", "beta", "gamma"]
    for name in ("alpha", "beta", "gamma"):
        assert ask(agent(name, config)) == ANSWER
    assert keys_asked(provider) == [SAVED, SAVED, OTHER]


def test_disabled_saved_model_moves_switched_off(install):
    install.save_model(name="kept", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="switched-off", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED, enabled=False)
    config = install.start()

    assert names(config) == ["kept"]
    assert config.get_model_config("switched-off") is None
    # The same start turns the move's mark into a row switched off (``test_model_choice_store``).
    (key,) = install.company()
    assert [model["name"] for model in key.models] == ["kept", "switched-off"]
    assert [(info.name, info.off is not None) for info in config.row_infos()] == [("kept", False), ("switched-off", True)]


def test_moved_key_names_the_administrator_who_saved_it_and_a_saved_model_names_nobody(install):
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.start()

    wrapper = company.cipher()
    shown = {key.setting or key.address: company.describe(key, wrapper, {}) for key in install.company()}
    assert (shown["DEEPSEEK_API_KEY"]["added_by_id"], shown["DEEPSEEK_API_KEY"]["added_by"]) == ("admin-1", "admin@example.com")
    assert (shown[OWN_ADDRESS]["added_by_id"], shown[OWN_ADDRESS]["added_by"]) == ("", "")
    assert _status_entry(install, "DEEPSEEK_API_KEY")["changed_by"] == "admin@example.com"
    # The move itself is named only in the keys' history.
    assert {(event["actor_id"], event["actor"]) for event in asyncio.run(company.events(get_session_factory()))} == {("gateway-move", "Moved from an earlier release")}


def test_value_saved_again_after_the_move_names_who_saved_it(install):
    install.save_key("deepseek", SAVED)
    install.start()
    # A Gateway still on the earlier release, where another administrator saves a new value.
    install.stop()
    asyncio.run(install.earlier().put("deepseek", REPLACED, actor_id="admin-2", actor_email="second@example.com"))
    install.start()

    (key,) = install.company()
    assert company.read_key(key, company.cipher()).key == REPLACED
    assert (key.added_by_id, key.added_by) == ("admin-2", "second@example.com")


def test_setting_joining_a_saved_models_moved_key_keeps_nobody_as_its_adder(install):
    install.save_model(name="alpha", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    install.start()
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))

    (key,) = install.company()
    assert (key.setting, key.added_by_id, key.added_by) == ("DEEPSEEK_API_KEY", "", "")
    # So the Provider keys page gives the day alone.
    assert _status_entry(install, "DEEPSEEK_API_KEY")["changed_by"] == ""


def _status_entry(install: Install, variable: str) -> dict:
    return next(entry for entry in asyncio.run(install.service.status())["providers"] if entry["variable"] == variable)


def test_keyless_saved_model_shows_no_characters(install, command):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS)
    install.start()

    wrapper = company.cipher()
    (key,) = install.company()
    assert company.read_key(key, wrapper).key == "not-required"
    # Not on the company keys route, nor on the Provider keys page, nor in `cn models`, which says there is none.
    assert key.last_four is None and company.describe(key, wrapper, {})["last_four"] is None
    assert "ired" not in json.dumps(asyncio.run(install.service.status()))
    report = command().splitlines()
    assert f"{OWN_ADDRESS}: no key" in report
    assert not any("ired" in line for line in report)


def test_runtime_config_error_keeps_the_model_in_the_file(install, monkeypatch):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED, enabled=False)
    build = ManagedModel.runtime_config

    def broken(model):
        if model.name == "beta":
            raise ValueError("an override this release refuses")
        return build(model)

    monkeypatch.setattr(ManagedModel, "runtime_config", broken)
    install.start()

    # Only a disabled model with no key is dropped; this one keeps its key in the file.
    assert [model.name for model in ManagedModelStore().list()] == ["beta"]
    (key,) = install.company()
    assert [model["name"] for model in key.models] == ["alpha"]


def test_search_setting_row_stays_in_the_provider_keys_table(install):
    install.save_key("tavily", SEARCH)
    before = install.today().get_tool_config("web_search").model_dump()
    after = install.start().get_tool_config("web_search").model_dump()

    assert after == before and after["api_key"] == SEARCH
    assert os.environ["TAVILY_API_KEY"] == SEARCH
    assert install.earlier_rows() == {"TAVILY_API_KEY"}
    assert install.company() == []


# ── reruns and interruptions ──────────────────────────────────────────────────


def _earlier_installation(install: Install) -> None:
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    install.save_key("tavily", SEARCH)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)


def _store(install: Install) -> list[tuple]:
    return [(key.provider, key.address, key.first, key.setting, key.models) for key in install.company()]


def test_second_start_writes_nothing(install):
    _earlier_installation(install)
    first = install.start()
    moved = _store(install)
    second = install.start()

    assert _store(install) == moved
    assert names(second) == names(first) == ["deepseek-v4", "alpha", "beta"]
    # The equal key of the saved model and of "Provider keys" at DeepSeek is one key.
    assert [(provider, setting, [model["name"] for model in models]) for provider, _, _, setting, models in moved] == [
        ("deepseek", "DEEPSEEK_API_KEY", ["deepseek-v4", "beta"]),
        (None, None, ["alpha"]),
    ]


def test_interrupted_file_removal_is_retried_next_start(install):
    from app.gateway.provider_keys import move

    _earlier_installation(install)
    catalog = install.catalog()
    key_file = catalog.with_name("key")

    def stopped(path):
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as stop, pytest.raises(KeyboardInterrupt):
        stop.setattr(move, "_remove", stopped)
        install.start()
    # Written and committed; catalog.enc and the key beside it are still on disk.
    moved = _store(install)
    assert len(moved) == 2 and catalog.exists() and key_file.exists()

    config = install.start()
    assert _store(install) == moved
    assert not catalog.exists() and not key_file.exists()
    assert names(config) == ["deepseek-v4", "alpha", "beta"]


def test_failed_read_back_keeps_old_rows_and_file(install, monkeypatch):
    from app.gateway.provider_keys import move

    _earlier_installation(install)
    catalog = install.catalog()
    monkeypatch.setattr(move, "read_key", lambda row, wrapper: None)
    config = install.start()

    assert install.company() == []
    assert install.earlier_rows() == {"DEEPSEEK_API_KEY", "TAVILY_API_KEY"}
    assert catalog.exists() and catalog.with_name("key").exists()
    # The old row and file still serve the models.
    assert names(config) == ["deepseek-v4", "alpha", "beta"]
    assert config.get_model_config("deepseek-v4").model_extra["api_key"] == SAVED


def test_read_back_comes_from_the_database_not_the_session(install):
    from sqlalchemy import event, update
    from sqlalchemy.orm import Session

    from deerflow.persistence.company_models import CompanyModelKey

    _earlier_installation(install)
    catalog = install.catalog()

    def overwrite(session, context):
        # The rows the session flushed are not what the database now holds.
        if any(isinstance(item, CompanyModelKey) for item in session.new):
            session.connection().execute(update(CompanyModelKey).values(ciphertext="v1:not-what-was-written"))

    event.listen(Session, "after_flush", overwrite)
    try:
        install.start()
    finally:
        event.remove(Session, "after_flush", overwrite)
    assert install.company() == []
    assert install.earlier_rows() == {"DEEPSEEK_API_KEY", "TAVILY_API_KEY"}
    assert catalog.exists() and catalog.with_name("key").exists()


@pytest.mark.parametrize("change", ["replaced", "removed"])
def test_provider_key_row_changed_during_the_write_rolls_the_move_back(install, change):
    from app.gateway.provider_keys import move
    from app.gateway.provider_keys.cipher import ProviderKeyCipher

    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    write = move._write

    async def meanwhile(sessions, *args):
        # A Gateway still on the earlier release stores another value for the setting, or removes it.
        repository = ProviderKeyRepository(sessions)
        if change == "replaced":
            await repository.put("DEEPSEEK_API_KEY", ProviderKeyCipher.from_environ(os.environ).wrap("DEEPSEEK_API_KEY", REPLACED), **ADMIN)
        else:
            await repository.remove("DEEPSEEK_API_KEY", **ADMIN)
        return await write(sessions, *args)

    with pytest.MonkeyPatch.context() as race:
        race.setattr(move, "_write", meanwhile)
        install.start()
    # The guarded delete found no row to delete: the transaction is rolled back whole.
    assert install.company() == []
    assert install.earlier_rows() == ({"DEEPSEEK_API_KEY"} if change == "replaced" else set())
    assert install.catalog().exists()

    # The next start moves what is stored then.
    install.start()
    assert install.earlier_rows() == set() and not install.catalog().exists()
    kept = [("DEEPSEEK_API_KEY", False, ["deepseek-v4"], REPLACED)] if change == "replaced" else []
    assert _holders(install) == sorted([*kept, (None, False, ["alpha"], OTHER)], key=repr)


def test_saved_model_changed_during_the_write_waits_in_the_file(install):
    from app.gateway.provider_keys import move

    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    beta = install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    catalog = install.catalog()
    write = move._write

    async def meanwhile(*args):
        written = await write(*args)
        # A Gateway still on the earlier release adds one model and edits a moved one.
        install.save_model(name="gamma", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=OTHER)
        ManagedModelStore().save(ManagedModel(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED, max_tokens=4096), expected_revision=beta.revision)
        return written

    with pytest.MonkeyPatch.context() as race:
        race.setattr(move, "_write", meanwhile)
        install.start()
    assert [model.name for model in ManagedModelStore().list()] == ["beta", "gamma"]
    assert catalog.with_name("key").exists()

    # The next start moves both, the edit included, and then the file goes.
    config = install.start()
    assert not catalog.exists() and not catalog.with_name("key").exists()
    assert {"alpha", "beta", "gamma"} <= set(names(config))
    moved = {model["name"]: model for key in install.company() for model in key.models}
    assert moved["beta"]["entry"]["max_tokens"] == 4096
    assert sum(1 for key in install.company() for model in key.models if model["name"] == "beta") == 1


def test_move_takes_the_setting_off_its_row_when_the_new_value_joins_another(install):
    install.save_key("deepseek", SAVED)
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER)
    install.start()
    assert _holders(install) == sorted([("DEEPSEEK_API_KEY", False, ["deepseek-v4"], SAVED), (None, False, ["beta"], OTHER)], key=repr)

    # A Gateway still on the earlier release saves beta's value for the setting.
    install.save_key("deepseek", OTHER)
    install.start()
    assert _holders(install) == [("DEEPSEEK_API_KEY", False, ["beta", "deepseek-v4"], OTHER)]
    assert install.earlier_rows() == set()


def test_move_deletes_a_row_it_leaves_with_no_models(install):
    from app.gateway.provider_keys import move

    beta = install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    write = move._write

    async def meanwhile(*args):
        written = await write(*args)
        # A Gateway still on the earlier release gives the moved model another key.
        ManagedModelStore().save(ManagedModel(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER), expected_revision=beta.revision)
        return written

    with pytest.MonkeyPatch.context() as race:
        race.setattr(move, "_write", meanwhile)
        install.start()
    assert _holders(install) == [(None, False, ["beta"], SAVED)]

    install.start()
    assert _holders(install) == [(None, False, ["beta"], OTHER)]


@pytest.mark.parametrize("unmoved", [False, True], ids=["nothing-unmoved", "a-provider-key-row-unmoved"])
def test_orphaned_key_file_is_removed_next_start(install, unmoved):
    from app.gateway.provider_keys import move

    if unmoved:
        install.save_key("moonshot", STAYED)
        _without(install, "moonshot-cn")
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    catalog = install.catalog()
    key_file = catalog.with_name("key")
    remove = move._remove

    def stopped_before_the_key_file(path):
        if path == key_file:
            raise KeyboardInterrupt
        remove(path)

    with pytest.MonkeyPatch.context() as stop, pytest.raises(KeyboardInterrupt):
        stop.setattr(move, "_remove", stopped_before_the_key_file)
        install.start()
    assert not catalog.exists() and key_file.exists()

    install.start()
    assert not key_file.exists()
    assert install.earlier_rows() == ({"MOONSHOT_API_KEY"} if unmoved else set())


def _start_keeping_the_file(install: Install):
    """A start whose move commits while ``catalog.enc`` can be neither rewritten nor unlinked; the configuration it gives."""
    catalog = install.catalog()
    unlink = Path.unlink

    def refused(path, missing_ok=False):
        if path == catalog:
            raise PermissionError("read-only")
        return unlink(path, missing_ok=missing_ok)

    def not_rewritten(path, content):
        raise PermissionError("read-only")

    with pytest.MonkeyPatch.context() as disk:
        disk.setattr(Path, "unlink", refused)
        disk.setattr(ManagedModelStore, "_write", staticmethod(not_rewritten))
        config = install.start()
    assert catalog.exists()
    return config


def test_unlink_error_is_logged_and_retried_next_start(install):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    catalog = install.catalog()
    _start_keeping_the_file(install)
    assert [model["name"] for key in install.company() for model in key.models] == ["alpha"]

    install.start()
    assert not catalog.exists() and not catalog.with_name("key").exists()


def _change_the_moved_key(install: Install, change: str) -> None:
    """An administrator rotates the moved key, removes it, or takes the saved model off it for another model."""
    from app.gateway.provider_keys.model_choices import choose_default

    actor, sessions = company.Actor("admin-1", "admin"), get_session_factory()
    (row,) = install.company()
    if change == "selection":
        # The saved model is the default: the other model is added and chosen before it goes.
        asyncio.run(company.change(sessions, row, actor, "selection", models=[*row.models, {"id": "deepseek-v4-pro"}]))
        asyncio.run(choose_default(sessions, "deepseek:deepseek-v4-pro", actor, company_pays=True))
        (row,) = install.company()
    arguments = {"replaced": {"key": REPLACED}, "removed": {"last_model": True}, "selection": {"models": [{"id": "deepseek-v4-pro"}]}}[change]
    asyncio.run(company.change(sessions, row, actor, change, **arguments))


@pytest.mark.parametrize("change", ["replaced", "removed", "selection"])
def test_recorded_saved_model_is_only_taken_out_of_the_file(install, change):
    install.save_model(name="alpha", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER)
    _start_keeping_the_file(install)
    _change_the_moved_key(install, change)
    changed = _holders(install)

    # Two starts while catalog.enc still cannot be unlinked, then one where it can.
    for _ in range(2):
        _start_keeping_the_file(install)
        assert _holders(install) == changed
    install.start()
    assert not install.catalog().exists()
    assert _holders(install) == changed


@pytest.mark.parametrize("change", ["replaced", "removed", "selection"])
def test_file_that_stays_serves_no_moved_model(install, provider, change):
    install.save_model(name="alpha", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER)
    config = _start_keeping_the_file(install)
    assert ask(agent("alpha", config)) == ANSWER and keys_asked(provider) == [OTHER]
    _change_the_moved_key(install, change)

    def served_from_the_company_store(config) -> None:
        provider.seen.clear()
        if change == "replaced":
            assert names(config).count("alpha") == 1
            assert ask(agent("alpha", config)) == ANSWER and keys_asked(provider) == [REPLACED]
        else:
            assert "alpha" not in names(config)

    # In this process, then at starts that still cannot take the file away.
    served_from_the_company_store(get_app_config())
    for _ in range(2):
        served_from_the_company_store(_start_keeping_the_file(install))


def test_file_that_stays_serves_no_moved_model_without_the_secret(install):
    install.save_model(name="alpha", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER)
    _start_keeping_the_file(install)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)

    config = install.start()
    assert install.catalog().exists() and "alpha" not in names(config)


def test_file_goes_once_every_model_but_the_dropped_ones_moved(install):
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    # Disabled, a preset and saved with no key: dropped, not moved.
    install.save_model(name="gamma", provider="deepseek", model="deepseek-v4-pro", enabled=False)
    install.start()

    catalog = install.catalog()
    assert not catalog.exists() and not catalog.with_name("key").exists()
    assert [model["name"] for key in install.company() for model in key.models if "name" in model] == ["alpha"]


def test_user_model_preferences_resolve_to_moved_rows(install):
    import uuid

    from deerflow.persistence.user.model import UserRow
    from deerflow.persistence.user.preferences import UserPreferencesRepository

    # One person chose a model that only the saved key brought in, another a saved model.
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    people = {str(uuid.uuid4()): "deepseek-v4", str(uuid.uuid4()): "alpha"}
    preferences = UserPreferencesRepository(get_session_factory())

    async def choose() -> None:
        async with get_session_factory()() as session, session.begin():
            session.add_all(UserRow(id=person, email=f"{person}@example.com") for person in people)
        for person, choice in people.items():
            await preferences.patch(person, {"model_name": choice})

    asyncio.run(choose())
    assert set(names(install.today())) >= set(people.values())
    config = install.start()

    for person, choice in people.items():
        assert asyncio.run(preferences.get(person))["model_name"] == choice
        assert config.get_model_config(choice) is not None and config.row_of(choice) == choice


# ── what stays behind ─────────────────────────────────────────────────────────

REPLACED = "saved-stand-in-key-in-the-product-0005"
STAYED = "saved-stand-in-key-in-the-product-0006"


def _without(install: Install, provider_id: str) -> None:
    """This installation's catalogue no longer describes *provider_id*: for the Gateway and for ``cn models``."""
    catalog = company.pack_providers
    install.monkeypatch.setattr(company, "pack_providers", lambda path: {name: value for name, value in catalog(path).items() if name != provider_id})


def test_unmoved_provider_key_row_accepts_delete_and_refuses_put(install):
    from app.gateway.provider_keys.service import ProviderKeysRefused

    seeded(install, MOONSHOT_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    install.save_key("moonshot", OTHER)
    _without(install, "moonshot-cn")
    install.start()
    service = install.service
    assert install.earlier_rows() == {"MOONSHOT_API_KEY"}

    status = {entry["provider"]: entry for entry in asyncio.run(service.status())["providers"]}
    assert (status["deepseek"]["source"], status["deepseek"]["product_key"]) == ("product", "set")
    assert (status["moonshot"]["source"], status["moonshot"]["product_key"]) == ("product", "set")
    # A change to the moved key is the company's.
    assert asyncio.run(service.put("deepseek", REPLACED, **ADMIN))["action"] == "replaced"
    (key,) = install.company()
    assert company.read_key(key, company.cipher()).key == REPLACED
    # The key that stayed is not written to again: it can only be removed.
    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(service.put("moonshot", STAYED, **ADMIN))
    assert (refused.value.code, refused.value.status) == ("unknown_provider", 409)
    assert "`cn models` gives the reason" in refused.value.message
    assert install.earlier_rows() == {"MOONSHOT_API_KEY"} and len(install.company()) == 1
    assert os.environ["MOONSHOT_API_KEY"] == OTHER
    assert asyncio.run(service.remove("moonshot", **ADMIN))["action"] == "removed"
    assert install.earlier_rows() == set() and len(install.company()) == 1


def test_unknown_provider_saved_model_stays_alone_in_the_file(install, provider):
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    install.save_model(name="gamma", provider="openai", model="gpt-4o", api_key=OTHER)
    _without(install, "openai")
    config = install.start()

    assert [model.name for model in ManagedModelStore().list()] == ["gamma"]
    (key,) = install.company()
    assert [model["name"] for model in key.models] == ["beta"]
    assert {"beta", "gamma"} <= set(names(config))
    assert ask(agent("beta", config)) == ANSWER
    assert keys_asked(provider) == [SAVED]
    # Removing the company's key takes the moved model away; the one that stayed still answers.
    # The default the key alone serves is the one that stayed first.
    from app.gateway.provider_keys.model_choices import choose_default

    assert config.default_row() == "beta"
    asyncio.run(choose_default(get_session_factory(), "gamma", company.Actor("admin-1", "admin")))
    asyncio.run(company.change(get_session_factory(), key, company.Actor("admin-1", "admin"), "removed"))
    config = get_app_config()
    assert config.get_model_config("beta") is None and config.get_model_config("gamma") is not None


# ── Provider keys after the move ──────────────────────────────────────────────


def test_put_for_a_two_provider_setting_writes_a_row_at_each(install, provider):
    install.start()
    assert asyncio.run(install.service.put("volcengine", SAVED, **ADMIN))["action"] == "added"

    by_provider = {key.provider: key for key in install.company()}
    assert set(by_provider) == {"doubao", "doubao-coding"}
    assert all(key.setting == "VOLCENGINE_API_KEY" and key.first for key in by_provider.values())
    # No key in the environment: the rows come with the company's key, under their names.
    config = get_app_config()
    for name in ("doubao-seed-2.0-lite", "glm-5.3-cp", "deepseek-v4-pro-cp"):
        assert ask(agent(name, config)) == ANSWER
    assert {(request.key, request.path) for request in provider.seen} == {(SAVED, "/api/v3/chat/completions"), (SAVED, "/api/coding/v3/chat/completions")}
    assert install.earlier_rows() == set()


def test_put_with_no_target_provider_is_refused(install, monkeypatch):
    from app.gateway.provider_keys import service as service_module
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.start()
    monkeypatch.setattr(service_module, "setting_rows", lambda renderer, environ, variables, applying=True: {variable: {} for variable in variables})
    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    assert refused.value.code == "unknown_provider"
    assert install.company() == [] and install.earlier_rows() == set()


def test_unreadable_moved_key_status_and_its_put_and_delete(install):
    seeded(install, OPENAI_API_KEY=SEED)
    install.save_key("openai", SAVED)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    service = install.service

    def openai() -> tuple[str, str]:
        entry = next(entry for entry in asyncio.run(service.status())["providers"] if entry["provider"] == "openai")
        return entry["product_key"], entry["source"]

    assert openai() == ("unreadable", "environment")
    assert asyncio.run(service.put("openai", REPLACED, **ADMIN))["action"] == "replaced"
    (key,) = install.company()
    assert company.read_key(key, company.cipher()).key == REPLACED and not key.unreadable
    assert openai() == ("set", "product")
    assert asyncio.run(service.remove("openai", **ADMIN))["action"] == "removed"
    assert openai() == ("absent", "environment")
    assert install.company() == []


def test_put_replaces_the_held_keys_without_forgetting_them(install):
    install.save_key("deepseek", SAVED)
    install.start()
    before = company_keys.held()
    assert [key.key for key in before.keys] == [SAVED]

    with pytest.MonkeyPatch.context() as change:
        change.setattr(company_keys, "forget", lambda: pytest.fail("the keys runs are built from were emptied"))
        asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))
    after = company_keys.held()
    assert [key.key for key in after.keys] == [REPLACED]
    assert after.version > before.version


def _shared(install: Install) -> None:
    """A Provider-keys key and a saved model with the same value, merged into one company key by the move."""
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    install.start()
    assert _holders(install) == [("DEEPSEEK_API_KEY", True, ["deepseek-v4", "beta"], SAVED)]


def _holders(install: Install) -> list[tuple]:
    wrapper = company.cipher()
    found = [(key.setting, key.first, [model.get("name", model["id"]) for model in key.models], company.read_key(key, wrapper).key) for key in install.company()]
    return sorted(found, key=repr)


def test_delete_keeps_saved_models_on_the_old_value(install, provider):
    _shared(install)
    assert asyncio.run(install.service.remove("deepseek", **ADMIN))["action"] == "removed"

    # The setting and its row go; the saved model keeps its key.
    assert _holders(install) == [(None, False, ["beta"], SAVED)]
    config = get_app_config()
    assert ask(agent("beta", config)) == ANSWER
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, SEED]
    status = next(entry for entry in asyncio.run(install.service.status())["providers"] if entry["provider"] == "deepseek")
    assert (status["product_key"], status["source"]) == ("absent", "environment")


def test_put_of_a_new_value_detaches_saved_models_and_their_value_joins_them_again(install, provider):
    _shared(install)
    # The same value again changes nothing.
    assert asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))["action"] == "replaced"
    assert _holders(install) == [("DEEPSEEK_API_KEY", True, ["deepseek-v4", "beta"], SAVED)]

    assert asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))["action"] == "replaced"
    assert _holders(install) == sorted([("DEEPSEEK_API_KEY", True, ["deepseek-v4"], REPLACED), (None, False, ["beta"], SAVED)], key=repr)
    config = get_app_config()
    assert ask(agent("beta", config)) == ANSWER
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, REPLACED]
    # Setting the saved model's value again puts the setting on that key: one key for both.
    assert asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))["action"] == "replaced"
    assert _holders(install) == [("DEEPSEEK_API_KEY", True, ["beta", "deepseek-v4"], SAVED)]
    config = get_app_config()
    assert ask(agent("beta", config)) == ANSWER
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, REPLACED, SAVED, SAVED]


def test_put_after_delete_joins_the_row_with_that_value(install, provider):
    _shared(install)
    asyncio.run(install.service.remove("deepseek", **ADMIN))

    assert asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))["action"] == "added"
    assert _holders(install) == [("DEEPSEEK_API_KEY", True, ["beta", "deepseek-v4"], SAVED)]
    assert asyncio.run(install.service.events())[0]["action"] == "added"
    config = get_app_config()
    assert ask(agent("beta", config)) == ANSWER
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, SAVED]
    status = next(entry for entry in asyncio.run(install.service.status())["providers"] if entry["provider"] == "deepseek")
    assert (status["product_key"], status["source"]) == ("set", "product")


def test_put_joining_another_row_leaves_the_old_rows_other_models_on_the_old_value(install, provider):
    _shared(install)
    actor = company.Actor("admin-1", "admin")
    (shared,) = install.company()
    asyncio.run(company.change(get_session_factory(), shared, actor, "selection", models=[*shared.models, {"id": "deepseek-v4-pro"}]))
    added = company.new_key("deepseek", "https://api.deepseek.com", actor, False)
    asyncio.run(company.change(get_session_factory(), added, actor, "added", key=OTHER, models=[]))

    assert asyncio.run(install.service.put("deepseek", OTHER, **ADMIN))["action"] == "replaced"
    # Only the setting's row goes to the row holding OTHER; the model added by id stays with beta.
    assert _holders(install) == sorted([("DEEPSEEK_API_KEY", True, ["deepseek-v4"], OTHER), (None, False, ["beta", "deepseek-v4-pro"], SAVED)], key=repr)
    assert [key.id for key in install.company() if key.setting] == [added.id]
    config = get_app_config()
    assert ask(agent("beta", config)) == ANSWER
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [SAVED, OTHER]


def test_put_of_a_value_on_another_settings_row_is_refused(install, monkeypatch):
    from app.gateway.provider_keys import service as service_module
    from app.gateway.provider_keys.service import ProviderKeysRefused

    _shared(install)
    # A second setting whose rows name the same model provider.
    monkeypatch.setattr(service_module, "setting_rows", lambda renderer, environ, variables, applying=True: {variable: {"deepseek": []} for variable in variables})
    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(install.service.put("moonshot", SAVED, **ADMIN))
    assert refused.value.code == "duplicate"
    assert _holders(install) == [("DEEPSEEK_API_KEY", True, ["deepseek-v4", "beta"], SAVED)]


def _latest_events() -> dict[str, str]:
    """The last action ``company_model_events`` records for each key id."""
    return {event["id"]: event["action"] for event in reversed(asyncio.run(company.events(get_session_factory())))}


def test_split_and_join_record_an_event_for_the_row_they_leave(install):
    _shared(install)
    asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))
    (kept,) = [key for key in install.company() if key.setting is None]
    (detached,) = [key for key in install.company() if key.setting is not None]
    # The row beta stays on lost the setting's model.
    assert _latest_events()[kept.id] == "selection"

    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    # The row with REPLACED went when the setting left it for beta's row.
    assert _latest_events()[detached.id] == "removed"
    assert [event["action"] for event in asyncio.run(install.service.events())] == ["replaced", "replaced", "added"]


# ── a setting on a row an administrator added ─────────────────────────────────


def _admin_key(models=("deepseek-v4-pro",), first=False) -> str:
    """An administrator's company key at DeepSeek with SAVED, added by model id, as the company keys route adds it."""
    actor = company.Actor("admin-1", "admin")
    added = company.new_key("deepseek", "https://api.deepseek.com", actor, first)
    asyncio.run(company.change(get_session_factory(), added, actor, "added", key=SAVED, models=[{"id": model} for model in models]))
    return added.id


def _joined(install: Install, path: str, first: bool = False) -> str:
    """DEEPSEEK_API_KEY with SAVED put on the administrator's row: by a PUT, by the move, or by reopening an unreadable moved key."""
    if path == "put":
        install.start()
        added = _admin_key(first=first)
        asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    elif path == "move":
        install.save_key("deepseek", SAVED)
        added = _admin_key(first=first)
        install.start()
    else:
        install.save_key("deepseek", SAVED)
        install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
        install.start()
        added = _admin_key(first=first)
        install.monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
        install.start()
    ((setting, _, models, value),) = _holders(install)
    assert (setting, models, value) == ("DEEPSEEK_API_KEY", ["deepseek-v4-pro", "deepseek-v4"], SAVED)
    assert [key.id for key in install.company()] == [added]
    return added


def _served_by_id(config) -> str:
    """The row that the administrator's model id serves."""
    return next(row.name for row in config.rows() if row.model == "deepseek-v4-pro")


@pytest.mark.parametrize("path", ["put", "move", "reopen"])
def test_delete_leaves_models_the_setting_did_not_bring_on_their_row(install, provider, path):
    added = _joined(install, path)
    assert asyncio.run(install.service.remove("deepseek", **ADMIN))["action"] == "removed"

    assert _holders(install) == [(None, False, ["deepseek-v4-pro"], SAVED)]
    assert [key.id for key in install.company()] == [added]
    config = get_app_config()
    assert ask(agent(_served_by_id(config), config)) == ANSWER
    assert keys_asked(provider) == [SAVED]


@pytest.mark.parametrize("path", ["put", "move", "reopen"])
def test_put_of_a_new_value_leaves_models_the_setting_did_not_bring_on_the_old_value(install, provider, path):
    added = _joined(install, path)
    assert asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))["action"] == "replaced"

    assert _holders(install) == sorted([("DEEPSEEK_API_KEY", True, ["deepseek-v4"], REPLACED), (None, False, ["deepseek-v4-pro"], SAVED)], key=repr)
    assert [key.id for key in install.company() if key.setting is None] == [added]
    provider.refused = {REPLACED}
    config = get_app_config()
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert keys_asked(provider) == [REPLACED, SAVED]


def test_put_join_keeps_the_rows_added_by(install):
    install.start()
    added = _admin_key()
    (before,) = install.company()
    # The join, then the same value again.
    for _ in range(2):
        asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
        (key,) = install.company()
        assert (key.id, key.setting, key.first, key.added_at, key.added_by_id, key.added_by) == (added, "DEEPSEEK_API_KEY", True, before.added_at, "admin-1", "admin")


@pytest.mark.parametrize("path", ["put", "move", "reopen"])
@pytest.mark.parametrize("change", ["remove", "replace"])
def test_release_puts_back_the_rows_own_first(install, path, change):
    added = _joined(install, path, first=True)
    if change == "remove":
        asyncio.run(install.service.remove("deepseek", **ADMIN))
    else:
        asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))

    (own,) = [key for key in install.company() if key.id == added]
    assert (own.setting, own.first, [model["id"] for model in own.models]) == (None, True, ["deepseek-v4-pro"])


def test_first_changed_on_a_joined_row_is_what_release_puts_back(install):
    added = _joined(install, "put", first=False)
    (row,) = install.company()
    # The administrator marks the joined key used first on the company keys screen.
    asyncio.run(company.change(get_session_factory(), row, company.Actor("admin-1", "admin"), "first", first=True))
    asyncio.run(install.service.remove("deepseek", **ADMIN))

    (own,) = install.company()
    assert (own.id, own.setting, own.first) == (added, None, True)


def test_delete_after_an_older_gateway_write_clears_both_stores(install):
    install.save_key("deepseek", SAVED)
    install.start()
    # A Gateway still on the earlier release saves another value after this one started.
    asyncio.run(install.earlier().put("deepseek", REPLACED, **ADMIN))
    assert install.earlier_rows() == {"DEEPSEEK_API_KEY"} and len(install.company()) == 1

    assert asyncio.run(install.service.remove("deepseek", **ADMIN))["action"] == "removed"
    assert install.earlier_rows() == set() and install.company() == []
    assert _status(install, "DEEPSEEK_API_KEY") == ("absent", "none")
    # One removal, one history line, though each store records its own.
    events = [(event["variable"], event["action"]) for event in asyncio.run(install.service.events())]
    assert events[:2] == [("DEEPSEEK_API_KEY", "removed"), ("DEEPSEEK_API_KEY", "added")]


def test_history_shows_one_line_per_change_of_a_two_provider_setting(install):
    # Another model stays on, and is the default, so Provider keys may remove this one.
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    asyncio.run(install.service.put("volcengine", SAVED, **ADMIN))
    asyncio.run(install.service.put("volcengine", REPLACED, **ADMIN))
    asyncio.run(install.service.remove("volcengine", **ADMIN))

    events = asyncio.run(install.service.events())
    assert [(event["variable"], event["action"]) for event in events] == [("VOLCENGINE_API_KEY", "removed"), ("VOLCENGINE_API_KEY", "replaced"), ("VOLCENGINE_API_KEY", "added")]


# ── without HARTMESH_PROVIDER_KEYS_SECRET ─────────────────────────────────────


def test_no_secret_keeps_saved_models_file(install, provider):
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    config = install.start()

    assert install.company() == []
    assert install.catalog().exists()
    assert names(config) == ["alpha"]
    assert ask(agent("alpha", config)) == ANSWER
    assert keys_asked(provider) == [SAVED]
    # Adding is refused: under "Provider keys" as on the company's own routes.
    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(install.service.put("deepseek", OTHER, **ADMIN))
    assert refused.value.code == "no_wrapping_key"
    with pytest.raises(company.Conflict, match="secret"):
        asyncio.run(company.change(get_session_factory(), company.new_key("deepseek", "https://api.deepseek.com", company.Actor("admin-1", "admin"), False), company.Actor("admin-1", "admin"), "added", key=OTHER, models=[]))
    assert install.company() == []


# ── what `cn models` says ─────────────────────────────────────────────────────


@pytest.fixture
def command(install, monkeypatch, capsys):
    """``cn models`` as the deployer runs it beside the Gateway, on the same database; its report."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.connections import cli
    from app.connections.store import ConnectionStore

    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    monkeypatch.setattr(cli, "_load_service", lambda: SimpleNamespace(store=ConnectionStore(sessionmaker(engine), None, None), close=lambda: None))

    def report(*, code: int = 0) -> str:
        """The ``company_keys`` lines; *code* is the exit status the case expects, 1 only where no model can answer."""
        status = cli.main(["models"])
        document = json.loads(capsys.readouterr().out)
        assert "error" not in document
        assert (status, document["failing"]) == ((0, []) if code == 0 else (1, ["no model can answer"]))
        return "\n".join(document["company_keys"])

    yield report
    engine.dispose()


def test_cn_models_without_secret_reports_the_unmoved_stores(install, command):
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()

    report = command()
    lines = report.splitlines()
    assert f"Not moved: the key saved under Provider keys for DEEPSEEK_API_KEY: {WRAPPING_KEY_ENV} is not set, and the Gateway start after it is set moves it." in lines
    assert f"Not moved: saved model alpha: {WRAPPING_KEY_ENV} is not set, and the Gateway start after it is set moves it." in lines
    assert "Until then the saved-models file still serves its models." in lines
    assert SAVED not in report and OTHER not in report
    # Saving a new value for the key that stayed says the secret is missing.
    from app.gateway.provider_keys.service import ProviderKeysRefused

    with pytest.raises(ProviderKeysRefused) as refused:
        asyncio.run(install.service.put("deepseek", REPLACED, **ADMIN))
    assert refused.value.code == "no_wrapping_key"


def test_cn_models_reports_pre_move_backups(install, command):
    install.save_key("deepseek", SAVED)
    # Before this release's first start the key is in neither store the render reads: no model can answer.
    assert "the copy taken before the upgrade" not in command(code=1)
    install.start()

    report = command()
    assert "This installation no longer keeps what the move took" in report and "the copy taken before the upgrade does" in report
    assert SAVED not in report


def test_cn_models_reports_an_unopenable_moved_key(install, command):
    install.save_key("openai", SAVED)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()

    # The only key cannot be opened: no model can answer.
    assert "openai (OPENAI_API_KEY): the current secret does not open it" in command(code=1)


def test_cn_models_reports_a_row_the_current_secret_does_not_open(install, command):
    # A saved model moved under one secret; the Gateway now starts with another and no previous one.
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    install.start()

    # The saved model's key cannot be opened and nothing else answers.
    line = next(line for line in command(code=1).splitlines() if line.startswith(OWN_ADDRESS))
    assert line.startswith(f"{OWN_ADDRESS}: the current secret does not open it") and PREVIOUS_WRAPPING_KEY_ENV in line


def test_cn_models_says_why_the_saved_models_stay_in_their_file(install, command):
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()

    lines = command().splitlines()
    line = next(line for line in lines if "saved models stay in their file" in line)
    assert "DEEPSEEK_API_KEY" in line and PREVIOUS_WRAPPING_KEY_ENV in line
    assert SAVED not in line and OTHER not in line
    # The key moved, sealed as it was; the saved model waits for it.
    assert "Not moved: saved model alpha: a key neither secret opens holds the saved models in their file." in lines
    assert not any(line.startswith("Not moved: the key saved under Provider keys") for line in lines)


def test_cn_models_says_a_company_key_no_secret_opens_holds_the_saved_models(install, command):
    _company_key_and_a_saved_model(install)
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()

    lines = command().splitlines()
    line = next(line for line in lines if "saved models stay in their file" in line)
    assert "the company key for deepseek" in line and PREVIOUS_WRAPPING_KEY_ENV in line
    assert "under Provider keys" not in line and "/api/company-model-keys" in line
    assert COMPANY_KEY not in line and OTHER not in line
    assert "Not moved: saved model alpha: a key neither secret opens holds the saved models in their file." in lines


def test_cn_models_counts_only_the_saved_models_not_moved(install, command):
    install.save_model(name="alpha", provider="deepseek", model="deepseek-v4-flash", api_key=OTHER)
    # Disabled, a preset and saved with no key: the move drops it, writing nothing.
    install.save_model(name="gamma", provider="deepseek", model="deepseek-v4-pro", enabled=False)
    _start_keeping_the_file(install)

    report = command()
    assert "Not moved" not in report
    assert "The saved-models file is still on disk and is no longer served" in report

    # A Gateway still on the earlier release saves another model there.
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-pro", api_key=OTHER)
    report = command()
    assert [line for line in report.splitlines() if line.startswith("Not moved")] == ["Not moved: saved model beta: the Gateway moves it when it starts; if it could not, its log says why."]
    assert "still on disk" not in report


def _not_moved(report: str) -> list[str]:
    return [line for line in report.splitlines() if line.startswith("Not moved")]


def test_cn_models_names_what_stays_because_the_catalogue_lacks_its_provider(install, command):
    install.save_key("moonshot", OTHER)
    install.save_key("tavily", SEARCH)
    install.save_model(name="gamma", provider="openai", model="gpt-4o", api_key=SAVED)
    _without(install, "moonshot-cn")
    _without(install, "openai")
    install.start()

    # A search key is not a model key: it is not listed.
    assert _not_moved(command()) == [
        "Not moved: the key saved under Provider keys for MOONSHOT_API_KEY: this installation lacks a model provider its rows name.",
        "Not moved: saved model gamma: it names a model provider this installation does not have.",
    ]


def test_cn_models_names_a_setting_whose_value_another_setting_holds(install, command):
    install.save_key("deepseek", SAVED)
    install.save_key("moonshot", SAVED)
    _two_settings_at_deepseek(install.monkeypatch)
    install.start()

    assert _not_moved(command()) == ["Not moved: the key saved under Provider keys for MOONSHOT_API_KEY: another setting's company key already holds its value."]


def test_cn_models_names_a_saved_model_this_release_cannot_build(install, command, monkeypatch):
    # Disabled, so the file serving it does not stop the Gateway's start; with its key, it is not dropped.
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED, enabled=False)
    build = ManagedModel.runtime_config

    def broken(model):
        if model.name == "beta":
            raise ValueError("an override this release refuses")
        return build(model)

    monkeypatch.setattr(ManagedModel, "runtime_config", broken)
    install.start()

    # The one saved model cannot be built: no model can answer.
    assert _not_moved(command(code=1)) == ["Not moved: saved model beta: this release cannot build it."]


def test_cn_models_still_lists_a_key_when_its_rows_cannot_be_read(install, command, monkeypatch):
    from app.gateway.provider_keys import move

    install.save_key("deepseek", SAVED)

    def unreadable(*args, **kwargs):
        raise RuntimeError("a profile this command cannot render")

    # The move fails on it as well, and its log says why.
    monkeypatch.setattr(move, "setting_rows", unreadable)
    # The key is not moved and its rows cannot be read: no model can answer.
    assert _not_moved(command(code=1)) == ["Not moved: the key saved under Provider keys for DEEPSEEK_API_KEY: the Gateway moves it when it starts; if it could not, its log says why."]


def test_cn_models_says_the_saved_models_cannot_be_read(install, command):
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    install.catalog().write_bytes(b"not what the earlier release wrote")
    install.stop()

    # The saved-models file cannot be read and nothing else answers.
    assert _not_moved(command(code=1)) == ["Not moved: the saved models: the saved-models file cannot be read."]


def test_cn_models_reports_rows_served_by_the_settings_company_key(install, command, capsys):
    from app.connections import cli

    install.save_key("deepseek", SAVED)
    install.start()
    command()

    assert cli.main(["models"]) == 0
    running = json.loads(capsys.readouterr().out)["running"]
    row = next(line for line in running if line.startswith("deepseek-v4 ("))
    assert row.endswith("DEEPSEEK_API_KEY is one of the company's keys"), row


def test_cn_models_reports_a_row_the_moved_key_lacks(install, command, capsys):
    from app.connections import cli

    install.save_key("deepseek", SAVED)
    install.start()
    # A later release's file adds a row for the same setting: the moved key does not carry it.
    fragment = install.profile / "providers" / "models" / "40-deepseek.yaml"
    document = yaml.safe_load(fragment.read_text(encoding="utf-8"))
    document["models"].append({**document["models"][0], "name": "deepseek-added", "display_name": "DeepSeek Added"})
    fragment.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    install.stop()
    command()

    assert cli.main(["models"]) == 0
    running = json.loads(capsys.readouterr().out)["running"]
    states = {line.split(" (", 1)[0]: line.rsplit(") ", 1)[1] for line in running if line.startswith(("deepseek-v4 (", "deepseek-added ("))}
    assert states == {
        "deepseek-v4": "DEEPSEEK_API_KEY is one of the company's keys",
        "deepseek-added": "not served: the company's key for DEEPSEEK_API_KEY does not include this row; set that key again under Provider keys to include it",
    }

    # Set again under Provider keys, the key carries this release's rows.
    install.start()
    assert asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))["action"] == "replaced"
    (key,) = install.company()
    assert [model["name"] for model in key.models] == ["deepseek-v4", "deepseek-added"]


def test_cn_models_reach_uses_the_moved_key(install, command, capsys, monkeypatch):
    import ipaddress

    from app.connections import cli

    install.save_key("deepseek", SAVED)
    install.start()
    command()
    calls = []

    async def reply(self, request):
        calls.append(request)
        return httpx.Response(200, json={"data": [{"id": "deepseek-v4-flash"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    assert cli.main(["models", "reach", "DEEPSEEK_API_KEY"]) == 0
    assert json.loads(capsys.readouterr().out)["models"] == {"deepseek": ["deepseek-v4-flash"]}
    assert [call.headers["authorization"] for call in calls] == [f"Bearer {SAVED}"]
