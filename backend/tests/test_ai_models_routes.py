"""``/api/ai-models``, and what the company keys and "Provider keys" routes answer when a change would take the default model away.

The Gateway is the one ``test_provider_keys_routes`` builds on the compose
profile's rendered config, started as a Gateway start starts it
(``test_provider_key_routes_after_the_move.started``).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from fastapi.testclient import TestClient
from test_company_model_keys import ADD, IDS, KEY, last
from test_company_model_keys import catalogue as catalogue
from test_company_model_keys import remote as remote
from test_migration_0059_synths import template as template
from test_move_saved_keys import command as command
from test_move_saved_keys import install as install
from test_provider_key_routes_after_the_move import keys, started
from test_provider_keys_routes import SEED, _admin, _csrf, _person, gateway  # noqa: F401 - fixture

from app.gateway.provider_keys import company, model_checks
from app.gateway.provider_keys import key_states as store
from deerflow.config import company_keys, key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.run.model import RunModelAnswerRow, RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

ROOT = "/api/ai-models"
KEYS = "/api/company-model-keys"
# At its revised address the model provider is somebody new, whom the page names before the change.
SHOWN = {"companies": [f"provider:{ADD['provider']}"]}
COLLEAGUE = company.Actor("colleague-id", "colleague")


@pytest.fixture
def app(gateway, monkeypatch):  # noqa: F811
    from deerflow.persistence.agents import sql as agents
    from deerflow.persistence.managed_subagents import sql as subagents

    monkeypatch.setattr(subagents, "get_sync_sessionmaker", agents.get_sync_sessionmaker)
    return started(gateway, monkeypatch)


@pytest.fixture
def admin(app):
    client = _admin(app)
    client.headers.update(_csrf(client))
    return client


@pytest.fixture
def providers(admin, monkeypatch):
    """The model providers as the keys and the pages both read them, for a test that moves one."""
    catalog = load_providers(None)
    monkeypatch.setattr(company, "catalogue", lambda config=None: catalog.providers)
    monkeypatch.setattr("app.gateway.where_text_goes.load_providers", lambda path: catalog)
    return catalog.providers


def rows(client) -> list[str]:
    return [model["name"] for model in client.get("/api/models").json()["models"]]


def events() -> list[tuple]:
    from sqlalchemy import select

    from deerflow.persistence.model_choices import ModelChoiceEvent

    async def read():
        async with get_session_factory()() as db:
            return [(row.action, row.name, row.actor_id) for row in await db.scalars(select(ModelChoiceEvent).order_by(ModelChoiceEvent.sequence))]

    return asyncio.run(read())


def test_switch_route_takes_a_row_out_and_answers_its_facts(admin):
    before = rows(admin)
    assert len(before) >= 2
    last = before[-1]

    switched = admin.put(ROOT + "/switch", json={"name": last, "on": False})
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert (body["name"], body["on"], body["by"]) == (last, False, "owner@example.com") and body["at"]
    assert "no-store" in switched.headers["cache-control"]
    assert rows(admin) == before[:-1]
    # The page's own act again: the same facts, nothing more written.
    recorded = events()
    assert admin.put(ROOT + "/switch", json={"name": last, "on": False}).json() == body
    assert events() == recorded
    assert admin.put(ROOT + "/switch", json={"name": last, "on": True}).json()["on"] is True
    assert rows(admin) == before


def test_switch_route_refuses_a_colleagues_change_with_what_is_so_now(admin):
    from app.gateway.provider_keys import model_choices

    last = rows(admin)[-1]
    asyncio.run(model_choices.switch(get_session_factory(), last, False, COLLEAGUE))
    recorded = events()

    refused = admin.put(ROOT + "/switch", json={"name": last, "on": False})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert (detail["code"], detail["name"], detail["on"], detail["by"]) == ("changed", last, False, "colleague") and detail["at"] and detail["message"]
    assert "no-store" in refused.headers["cache-control"]
    assert events() == recorded


def test_switch_route_refusals_each_have_a_code(admin):
    first, *others = rows(admin)
    assert admin.put(ROOT + "/switch", json={"name": first, "on": False}).json()["detail"]["code"] == "default"
    for other in others:
        assert admin.put(ROOT + "/switch", json={"name": other, "on": False}).status_code == 200
    only = admin.put(ROOT + "/switch", json={"name": first, "on": False})
    assert (only.status_code, only.json()["detail"]["code"]) == (409, "only_model")
    absent = admin.put(ROOT + "/switch", json={"name": "a/b:c@d", "on": False})
    assert (absent.status_code, absent.json()["detail"]["code"]) == (409, "absent")
    for body in ({"name": first}, {"name": first, "on": "no"}, {"name": first, "on": False, "extra": 1}, [first], {"name": "", "on": True}):
        refused = admin.put(ROOT + "/switch", json=body)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "invalid")


def test_default_route_checks_what_the_page_saw_only_when_told(admin):
    first, second, *_ = rows(admin)
    chosen = admin.put(ROOT + "/default", json={"name": second, "from": first})
    assert chosen.status_code == 200, chosen.text
    assert (chosen.json()["name"], chosen.json()["source"], chosen.json()["by"]) == (second, "administrator", "owner@example.com")
    assert rows(admin)[0] == second
    recorded = events()
    # Already chosen by this administrator: the same facts again.
    assert admin.put(ROOT + "/default", json={"name": second}).json() == chosen.json()
    # ``from`` is stale now: refused with the default in force, nothing written.
    stale = admin.put(ROOT + "/default", json={"name": first, "from": first})
    assert stale.status_code == 409
    assert (stale.json()["detail"]["code"], stale.json()["detail"]["name"], stale.json()["detail"]["source"]) == ("changed", second, "administrator")
    assert events() == recorded
    # Without ``from`` nothing is checked.
    assert admin.put(ROOT + "/default", json={"name": first}).status_code == 200
    assert rows(admin)[0] == first
    switched = admin.put(ROOT + "/switch", json={"name": second, "on": False})
    assert switched.status_code == 200
    off = admin.put(ROOT + "/default", json={"name": second})
    assert (off.status_code, off.json()["detail"]["code"]) == (409, "off")


def test_choices_routes_are_for_administrators_in_their_own_session(app):
    from app.gateway.routers import ai_models
    from app.gateway.routers.auth import require_session_source
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

    for route in ai_models.router.routes:
        assert any(dependency.call is require_session_source for dependency in route.dependant.dependencies), route.path
    app.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    admin = _admin(app)
    name = rows(admin)[-1]
    person = _person(app)
    for client in (person, TestClient(app)):
        for path, body in (("/switch", {"name": name, "on": False}), ("/default", {"name": name})):
            refused = client.put(ROOT + path, json=body, headers=_csrf(client))
            assert refused.status_code in {401, 403}
            assert "no-store" in refused.headers["cache-control"]
    minted = admin.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read", "threads:write"]}, headers=_csrf(admin))
    bearer = TestClient(app, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    assert bearer.put(ROOT + "/switch", json={"name": name, "on": False}).status_code in {401, 403}
    for client in (person, bearer, TestClient(app)):
        for response in (client.get(ROOT), client.get(ROOT + "/summary"), client.post(ROOT + "/notices/check", headers=_csrf(client), json={"notice": "abc"})):
            assert response.status_code in {401, 403}
            assert "no-store" in response.headers["cache-control"]
        assert "ai_models_attention" not in client.get("/api/features").json()
    assert name in rows(admin)


def overview(client, path=""):
    response = client.get(ROOT + path)
    assert response.status_code == 200, response.text
    assert "no-store" in response.headers["cache-control"]
    assert not any(value in response.text for value in (KEY, SEED, "OPENAI_API_KEY"))
    return response.json()


def test_sources_follow_priority_without_moving_the_rows(admin, remote):
    first = rows(admin)
    preferred = first[-1]
    assert admin.put(ROOT + "/default", json={"name": preferred}).status_code == 200
    key_id = last(admin.post(KEYS, json=ADD))["id"]
    read = overview(admin)
    assert [r["name"] for r in read["rows"]] == [*first, "openai:gpt-4.1"]
    assert read["default"]["name"] == read["default"]["answered_by"] == preferred
    assert read["default"]["source"] == "administrator"
    assert read["default"]["by"] == "owner@example.com" and read["default"]["at"]
    assert read["rows"][-2]["default"] is True
    included = {"kind": "provider"}
    own = {"model_provider": "openai", "key": key_id, "kind": "company", "model_id": IDS[0]}
    assert [dict(own, model_id=IDS[1])] == read["rows"][-1]["asked"]
    assert [included] in [r["asked"] for r in read["rows"]]
    both = next(r for r in read["rows"] if r["asked"] == [included, own])
    assert both["logo"]["letter"] and "picture" in both["logo"]
    assert read["model_providers"]["openai"]["letter"] == "O"
    assert "logo" not in admin.get("/api/models").json()["models"][0]
    assert admin.put(f"{KEYS}/{key_id}/first", json={"first": True}).status_code == 200
    assert next(r for r in overview(admin)["rows"] if r["name"] == both["name"])["asked"] == [own, included]
    off = admin.put(ROOT + "/switch", json={"name": first[0], "on": False}).json()
    row = overview(admin)["rows"][0]
    assert row["name"] == first[0] and not row["on"] and not row["answering"]
    assert row["switched_off"] == {"by": off["by"], "at": off["at"]}


def test_admin_list_distinguishes_key_aliases(admin, catalogue, remote):
    catalogue["openai"].same_as["narrow"] = "openai:" + IDS[0]
    key_id = last(admin.post(KEYS, json=dict(ADD, models=["narrow"])))["id"]
    listed = next(r for r in get_app_config().row_infos() if r.model_id == IDS[0])
    row = next(r for r in overview(admin)["rows"] if r["name"] == listed.name)
    assert row["asked"] == [{"kind": "provider"}, {"kind": "company", "key": key_id, "model_provider": "openai", "model_id": "narrow"}]
    assert "narrow" not in admin.get("/api/models").text


def test_usage_joins_live_threads_and_deduplicates_people_per_key(admin, remote, monkeypatch):
    from deerflow.persistence import agents, managed_subagents

    names = ["gpt-4.1", "narrow"]
    key_id = last(admin.post(KEYS, json=dict(ADD, models=[*IDS, names[-1]])))["id"]
    a, b = (f"openai:{name}" for name in names)
    shared = next(r.name for r in get_app_config().row_infos() if r.model_id == IDS[0])
    assert admin.put(ROOT + "/switch", json={"name": b, "on": False}).status_code == 200
    now = datetime.now(UTC)
    monkeypatch.setattr(key_states, "clock", lambda: now)

    async def seed():
        async with get_session_factory().begin() as db:
            db.add(ThreadMetaRow(thread_id="here", created_at=now - timedelta(days=55)))

            def run(name, user, *, days=1, legacy=False, deleted=False, status="success", operation="run", child=False):
                stamp = now - timedelta(days=days)
                run_id = f"{name}-{user}"
                entry = RunRow(run_id=run_id, thread_id="removed" if deleted else "here", model_name=shared if not legacy else name, user_id=user, created_at=stamp, status=status, operation_kind=operation)
                if not legacy:
                    entry.model_record = {"rows": {}}
                    db.add(RunModelAnswerRow(run_id=run_id, user_id=user, row=name, display_name="shown", message_id="msg", key_kind="company", subagent=child, at=stamp))
                db.add(entry)

            run(a, "one")
            run(a, "two", child=True)
            run(a, "three", legacy=True)
            run(a, "four", days=40)
            run(a, "missing", deleted=True)
            run(a, "old", deleted=True, legacy=True)
            run(a, "expired", days=40, legacy=True)
            db.add(RunRow(run_id="cancelled", user_id="cancelled", thread_id="here", model_name=a, status="interrupted", model_record=None, created_at=now))
            run(a, "other", legacy=True, operation="rollback")
            run(b, "one")
            run(shared, "elsewhere")

    asyncio.run(seed())

    def workers():
        assert not _on_loop()
        return [("owner", SimpleNamespace(model=model)) for model in (a, a, b, shared)]

    monkeypatch.setattr(agents, "make_agent_store", lambda config: SimpleNamespace(list_all=workers))
    monkeypatch.setattr(managed_subagents, "get_managed_subagent_store", lambda config: SimpleNamespace(list=lambda: [SimpleNamespace(model=m) for m in (b, "inherit", shared)]))
    read = overview(admin)
    by_name = {item["name"]: item for item in read["rows"]}
    assert by_name[a]["people_last_30_days"] == 3 and by_name[a]["custom_agents"] == 2
    assert by_name[b]["people_last_30_days"] == by_name[b]["custom_agents"] == by_name[b]["subagents"] == 1
    assert by_name[shared]["people_last_30_days"] == 1
    assert read["keys"] == [{"id": key_id, "state": "working", "custom_agents": 3, "subagents": 1, "people_last_30_days": 3}]


def test_interrupted_admissions_remain_unanswered_when_choices_initialize_later(admin):
    from sqlalchemy import delete

    from deerflow.persistence.model_choices import ModelChoiceEvent
    from deerflow.persistence.run.sql import RunRepository

    name = get_app_config().default_row()
    sessions = get_session_factory()
    runs = RunRepository(sessions)

    async def seed():
        now = datetime.now(UTC)
        async with sessions.begin() as db:
            await db.execute(delete(ModelChoiceEvent))
            db.add(ThreadMetaRow(thread_id="still-here", created_at=now - timedelta(days=3)))
            db.add(RunRow(run_id="legacy", user_id="previous", thread_id="still-here", model_name=name, status="success", created_at=now - timedelta(days=1)))
        await runs.put("aborted", thread_id="still-here", user_id="second", model_name=name, status="interrupted")
        admitted, _ = await runs.create_thread_operation_atomic("cancelled", thread_id="still-here", user_id="third", model_name=name, owner_worker_id="worker", lease_expires_at=None)
        assert admitted.get("model_record") is None
        assert await runs.update_run_completion("cancelled", status="interrupted")
        assert (await runs.get("cancelled", user_id="third")).get("model_record") is None

    async def initialize():
        async with sessions.begin() as db:
            db.add(ModelChoiceEvent(action="upgraded", actor="runtime", actor_id="runtime", at=datetime.now(UTC)))

    def count():
        return next(item["people_last_30_days"] for item in overview(admin)["rows"] if item["name"] == name)

    asyncio.run(seed())
    assert count() == 1
    asyncio.run(initialize())
    assert count() == 1


def test_history_boundary_survives_run_updates_and_migration(template):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.gateway.provider_keys.model_overview import _activity
    from deerflow.persistence.run.sql import RunRepository

    db = template.blank()
    db.upgrade("0073_service_questions")
    db.run(lambda con: con.execute(RunRow.__table__.insert().values(run_id="old", thread_id="chat", user_id="earlier", model_name="alpha", status="success")) and None)
    db.upgrade("head")

    async def exercise():
        sessions = async_sessionmaker(db.engine, expire_on_commit=False)
        runs = RunRepository(sessions)
        async with sessions.begin() as session:
            session.add(ThreadMetaRow(thread_id="chat"))
        await runs.put("old", thread_id="chat", user_id="earlier", model_name="alpha", status="success")
        await runs.put("no-call", thread_id="chat", user_id="new", model_name="alpha", status="interrupted")
        await runs.create_thread_operation_atomic("next", thread_id="chat", user_id="latest", owner_worker_id="worker", lease_expires_at=None)
        await runs.update_model_name("next", "alpha")

        async def counts():
            async with sessions() as session:
                return sorted((await session.execute(_activity(datetime.now(UTC), {"alpha": "a"}))).all())

        assert await counts() == [("a", 1, True), ("alpha", 1, False)]
        for run_id, user in [("old", "earlier"), ("no-call", "new"), ("next", "latest")]:
            assert (await runs.get(run_id, user_id=user))["model_record"] is None
        answer = dict(row="alpha", display_name="Alpha", message_id="m", key_kind="company", subagent=False)
        assert await runs.update_run_completion("next", status="success", model_record={"rows": {}}, model_answers=[answer])
        assert (await runs.get("next", user_id="latest"))["model_record"] == {"rows": {}}
        assert await counts() == [("a", 2, True), ("alpha", 2, False)]

    asyncio.run(exercise())
    assert db.execute("SELECT run_id FROM runs WHERE model_record IS NULL") == [("old",)]


def _on_loop():
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def test_summary_omits_statistics_and_features_needs_no_model_store(admin, monkeypatch):
    from app.gateway.routers import ai_models
    from deerflow.persistence import agents, managed_subagents

    def unexpected(*args):
        pytest.fail("unexpected store access")

    for module, method in ((agents, "make_agent_store"), (managed_subagents, "get_managed_subagent_store")):
        monkeypatch.setattr(module, method, unexpected)
    first, *remaining = rows(admin)
    config = get_app_config()
    subject = config.key_ref_of(first)
    assert overview(admin, "/summary") == {"switched_on": len(remaining) + 1, "asks_for_administrator": False, "notices": []}
    assert asyncio.run(store.begin(get_session_factory(), config, subject, "at_limit", provider="openai"))
    alert = overview(admin, "/summary")
    assert alert["asks_for_administrator"] and alert["notices"][0]["kind"] == "provider_key_limit"
    monkeypatch.setattr(ai_models, "_sessions", unexpected)
    assert admin.get("/api/features").json()["ai_models_attention"] is True
    assert asyncio.run(store.end(get_session_factory(), subject, by="operator"))
    assert admin.get("/api/features").json()["ai_models_attention"] is False


# ── the company keys routes ───────────────────────────────────────────────────


def _only_key(admin, monkeypatch) -> str:
    """An OpenAI key for gpt-4.1, a row the lists lack, made the default; returns the key id."""
    from app.gateway.provider_keys.discovery import address

    actor = company.Actor("owner-id", "owner")
    openai = load_providers(None).providers["openai"]
    key_id = asyncio.run(company.change(get_session_factory(), company.new_key("openai", address(openai.address), actor, False), actor, "added", key="stand-in-for-testing-only-1234", models=[{"id": "gpt-4.1"}]))
    assert admin.put(ROOT + "/default", json={"name": "openai:gpt-4.1", "company_pays": True}).status_code == 200
    return key_id


def test_company_key_routes_refuse_taking_the_default_and_take_the_last_model_when_told(admin, monkeypatch):
    key_id = _only_key(admin, monkeypatch)
    removal = admin.delete(f"{KEYS}/{key_id}")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "default")
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).status_code == 200
    removal = admin.delete(f"{KEYS}/{key_id}")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "last_model")
    assert admin.delete(f"{KEYS}/{key_id}?last_model=0").json()["detail"]["code"] == "last_model"
    assert admin.delete(f"{KEYS}/{key_id}?last_model=maybe").status_code == 422
    assert admin.delete(f"{KEYS}/{key_id}?last_model=1").status_code == 200
    assert rows(admin) == [] and get_app_config().default_row() is None
    empty = overview(admin)
    assert empty["rows"] and empty["switched_on"] == 0 and empty["default"] is None
    assert empty["asks_for_administrator"] is True and admin.get("/api/features").json()["ai_models_attention"] is True


def test_company_key_selection_takes_the_last_model_only_when_told(admin, monkeypatch, remote):  # noqa: F811
    key_id = _only_key(admin, monkeypatch)
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).status_code == 200
    unticked = admin.put(f"{KEYS}/{key_id}/models", json={"models": []})
    assert (unticked.status_code, unticked.json()["detail"]["code"]) == (409, "last_model")
    assert admin.put(f"{KEYS}/{key_id}/models", json={"models": [], "last_model": "yes"}).status_code == 422
    assert admin.put(f"{KEYS}/{key_id}/models", json={"models": [], "last_model": True}).status_code == 200
    assert rows(admin) == []


def test_company_key_check_says_which_models_are_switched_off(admin, remote):  # noqa: F811
    from test_company_model_keys import CANDIDATE, IDS

    admin.app.state.connection_service = type("Service", (), {"model_providers": load_providers(None)})()
    config = get_app_config()
    (row,) = [info.name for info in config.row_infos() if info.model_id == IDS[0]]
    other = next(name for name in rows(admin) if name != row)
    assert admin.put(ROOT + "/default", json={"name": other}).status_code == 200
    assert admin.put(ROOT + "/switch", json={"name": row, "on": False}).status_code == 200
    checked = admin.post(KEYS + "/check", json=CANDIDATE)
    assert checked.status_code == 200, checked.text
    by_id = {model["id"]: model for model in checked.json()["models"]}
    assert by_id[IDS[0]]["off"] is True and by_id[IDS[0]]["offered"] is True
    assert by_id[IDS[1]]["off"] is False


# ── "Provider keys" ───────────────────────────────────────────────────────────


def test_legacy_deletion_cannot_remove_the_only_key(admin, monkeypatch):
    key_id = _only_key(admin, monkeypatch)
    for name in rows(admin)[1:]:
        assert admin.put(ROOT + "/switch", json={"name": name, "on": False}).is_success
    removal = admin.delete("/api/provider-keys/openai")
    assert (removal.status_code, removal.json()["detail"]["code"]) == (409, "moved")
    assert [key.id for key in keys()] == [key_id]


def test_limit_reports_the_key_covering_the_same_model(admin, remote):
    key_id = last(admin.post(KEYS, json=ADD))["id"]
    config = get_app_config()
    first = next(r.name for r in config.row_infos() if r.model_id == IDS[0])
    subject = config.key_ref_of(first)
    assert asyncio.run(store.begin(get_session_factory(), config, subject, "at_limit", provider="openai"))
    (notice,) = overview(admin)["notices"]
    assert notice["kind"] == "provider_key_limit"
    assert notice["answering_key"] == {"id": key_id, "model_provider": "openai"}
    meanwhile = next(item for item in notice["meanwhile"] if item["model"] == first)
    assert meanwhile == {"model": first, "answered_by": first, "through": {"model_provider": "openai", "key": key_id, "kind": "company"}}
    assert not notice["nobody_can_reply"]


@pytest.mark.parametrize("replacement", [KEY, "replacement-value"])
def test_rebind_after_catalogue_update_uses_input_and_drops_previous_failures(admin, providers, remote, monkeypatch, replacement):
    catalog = providers
    key_id = last(admin.post(KEYS, json=ADD))["id"]
    sessions = get_session_factory()
    ref = company_keys.KeyRef("company", key_id)
    previous = get_app_config()
    assert asyncio.run(store.begin(sessions, previous, ref, "not_answering", model=IDS[-1], provider="openai"))
    assert asyncio.run(store.note(sessions, previous, ref, model=IDS[-1], provider="openai", status=401, code=None))
    catalog["openai"].address = "https://revised.example/v1"
    asyncio.run(company.load(sessions, previous))
    issue = next(item for item in overview(admin)["notices"] if item["kind"] == "company_key_moved")
    assert issue["since"] is None and issue["key"]["id"] == key_id
    assert admin.get("/api/features").json()["ai_models_attention"] is True
    remote.clear()
    path = f"{KEYS}/{key_id}"
    assert admin.put(path, json={"key": replacement, "address": "https://ignored.example/v1"}).status_code == 422
    assert not remote
    (old,) = keys()
    read = company.read_key

    def guard(row, wrapper):
        assert row.ciphertext != old.ciphertext
        return read(row, wrapper)

    monkeypatch.setattr(company, "read_key", guard)
    assert last(admin.put(path, json={"key": replacement, **SHOWN}))["replaced"]
    assert len(remote) == 1 + len(IDS)
    assert all(call.headers["host"] == call.extensions["sni_hostname"] == "revised.example" and call.headers["authorization"] == "Bearer " + replacement for call in remote)
    (current,) = keys()
    assert current.address == catalog["openai"].address and read(current, company.cipher()).key == replacement
    active = get_app_config()
    entries = [model for model in active.models if active.key_ref_of(model.name) == ref]
    assert {model.model for model in entries} == set(IDS)
    assert all(active.address_of(model.name) == current.address for model in entries)
    assert not key_states.noted() and not key_states.held_states().by_subject
    assert not asyncio.run(store.begin(sessions, previous, ref, "at_limit", provider="openai"))
    assert overview(admin)["notices"] == []


def test_unreadable_occurrence_tracks_value_events_only(admin, remote, monkeypatch):
    from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV

    key_id = last(admin.post(KEYS, json=ADD))["id"]
    monkeypatch.setenv(WRAPPING_KEY_ENV, "k" * 44)
    sessions = get_session_factory()
    asyncio.run(company.load(sessions, get_app_config()))
    (issue,) = overview(admin)["notices"]
    assert issue["kind"] == "company_key_unreadable" and issue["since"] is None and issue["asks"]
    assert overview(admin)["keys"][0]["state"] == "needs_replacing"
    url = f"{KEYS}/{key_id}"
    assert admin.put(url + "/first", json={"first": True}).status_code == 200
    assert overview(admin)["notices"][0]["id"] == issue["id"]
    remote.clear()
    assert admin.post(ROOT + "/notices/check", json={"notice": issue["id"]}).json()["notices"] == [issue]
    assert remote == []
    monkeypatch.setenv(WRAPPING_KEY_ENV, "w" * 44)
    assert admin.post(ROOT + "/notices/check", json={"notice": issue["id"]}).json()["notices"] == []
    assert not remote
    monkeypatch.setenv(WRAPPING_KEY_ENV, "k" * 44)
    asyncio.run(company.load(sessions, get_app_config()))
    assert overview(admin)["notices"] == [issue]
    assert last(admin.put(url, json={"key": KEY}))["replaced"]
    assert overview(admin)["notices"] == []
    monkeypatch.setenv(WRAPPING_KEY_ENV, "w" * 44)
    asyncio.run(company.load(sessions, get_app_config()))
    assert overview(admin)["notices"][0]["id"] != issue["id"]
    monkeypatch.delenv(WRAPPING_KEY_ENV)
    asyncio.run(company.load(sessions, get_app_config()))
    read = overview(admin)
    assert read["problem"] and read["notices"] == read["keys"] == []


@pytest.mark.parametrize("own", [True, False])
def test_unknown_refusal_lifetime_and_manual_probe(admin, remote, monkeypatch, own):
    config = get_app_config()
    if own:
        key_id = last(admin.post(KEYS, json=ADD))["id"]
        config = get_app_config()
        subject = company_keys.KeyRef("company", key_id)
    else:
        subject = config.key_ref_of(config.default_row())
    sent = []

    async def send(target):
        sent.append(target)
        return key_states.CheckOutcome(True, None, datetime.now(UTC))

    monkeypatch.setattr(model_checks, "send", send)
    assert asyncio.run(store.note(get_session_factory(), config, subject, model=IDS[0], provider="openai", status=403, code="unclassified"))
    read = overview(admin)
    if own:
        assert read["keys"][0]["state"] == "turns_away"
    (issue,) = read["notices"]
    assert issue["kind"] == "unknown_refusal" and issue["key"]["kind"] == subject.kind
    assert issue["asks"] and issue["since"]
    assert admin.get("/api/features").json()["ai_models_attention"] is True
    checked = admin.post(ROOT + "/notices/check", json={"notice": issue["id"]})
    assert checked.status_code == 200 and checked.json()["notices"] == []
    assert len(sent) == 1 and sent[0].key == subject and sent[0].purpose == "asked"
    assert not key_states.noted()
    assert admin.post(ROOT + "/notices/check", json={"notice": issue["id"]}).status_code == 404
    assert len(sent) == 1


def test_withdrawn_model_suppressed_when_disabled_and_probed_per_source(admin, remote, monkeypatch):
    key_id = last(admin.post(KEYS, json=ADD))["id"]
    config = get_app_config()
    affected = next(item.name for item in config.row_infos() if item.model_id == IDS[0])
    other = next(name for name in rows(admin) if name != affected)
    if config.default_row() != other:
        assert admin.put(ROOT + "/default", json={"name": other}).status_code == 200
    ref = config.key_ref_of(affected)
    sessions = get_session_factory()
    assert asyncio.run(store.begin(sessions, config, ref, "gone", model=IDS[0], provider="openai"))
    (item,) = overview(admin)["notices"]
    assert item["kind"] == "model_gone" and item["models"] == [affected]
    assert admin.put(ROOT + "/switch", json={"name": affected, "on": False}).status_code == 200
    assert overview(admin)["notices"] == []
    assert admin.put(ROOT + "/switch", json={"name": affected, "on": True}).status_code == 200
    seen = []

    async def send(target):
        seen.append(target.key)
        return key_states.CheckOutcome(True, None, datetime.now(UTC))

    monkeypatch.setattr(model_checks, "send", send)
    assert admin.post(ROOT + "/notices/check", json={"notice": item["id"]}).json()["notices"] == []
    assert seen == [ref, company_keys.KeyRef("company", key_id)]


def test_secondary_silence_marks_only_the_row(admin):
    config = get_app_config()
    first, second, *_ = config.rows()
    ref = config.key_ref_of(first.name)
    sessions = get_session_factory()
    assert asyncio.run(store.begin(sessions, config, ref, "not_answering", model=first.model, provider="openai"))
    read = overview(admin)
    assert read["default"]["answered_by"] == second.name and read["default"]["answering"] is False
    assert not read["asks_for_administrator"] and read["notices"][0]["kind"] == "default_unanswered"
    assert not admin.get("/api/features").json()["ai_models_attention"]
    assert admin.put(ROOT + "/default", json={"name": second.name}).status_code == 200
    read = overview(admin)
    assert read["notices"] == [] and read["rows"][0]["answering"] is False
    assert not read["asks_for_administrator"]


def test_check_stops_on_silence_then_reports_current_conditions(admin, monkeypatch):
    config = get_app_config()
    initial = config.rows()
    subject = config.key_ref_of(initial[0].name)
    assert len(initial) >= 2 and all(config.key_ref_of(m.name) == subject for m in initial)
    for model in initial:
        assert asyncio.run(store.begin(get_session_factory(), config, subject, "not_answering", model=model.model, provider="openai"))
    seen = []

    async def send(target):
        seen.append(target.row)
        return key_states.CheckOutcome(len(seen) > 1, None, datetime.now(UTC))

    monkeypatch.setattr(model_checks, "send", send)
    (issue,) = overview(admin)["notices"]
    assert issue["nobody_can_reply"] and issue["kind"] == "provider_key_unanswered"
    before = key_states.held_states()
    path = ROOT + "/notices/check"
    body = {"notice": issue["id"]}
    failed = admin.post(path, json=body).json()
    assert seen == [initial[0].name] and failed["notices"] == [issue]
    assert not failed["checks"][0]["works"] and key_states.held_states() == before
    checked = admin.post(path, json=body).json()
    assert seen[1:] == [m.name for m in initial] and all(item["works"] for item in checked["checks"])
    assert checked["notices"] == [] and not key_states.held_states().by_subject


@pytest.mark.parametrize("change", ["move", "value", "renew"])
def test_probe_cannot_clear_a_new_failure(admin, providers, remote, monkeypatch, change):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    catalog = providers
    key_id = last(admin.post(KEYS, json=ADD))["id"]
    sessions = get_session_factory()
    ref = company_keys.KeyRef("company", key_id)
    config = get_app_config()
    assert asyncio.run(store.begin(sessions, config, ref, "at_limit", provider="openai"))
    assert asyncio.run(store.note(sessions, config, ref, model=IDS[-1], provider="openai", status=401, code=None))
    old = next(i for i in overview(admin)["notices"] if i["kind"] == "company_key_limit")
    started_probe, finish = Event(), Event()
    targets = []

    async def delayed(target):
        targets.append(target)
        started_probe.set()
        assert await asyncio.to_thread(finish.wait, 20)
        return key_states.CheckOutcome(True, None, datetime.now(UTC))

    monkeypatch.setattr(model_checks, "send", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(admin.post, ROOT + "/notices/check", json={"notice": old["id"]})
        try:
            assert started_probe.wait(20)
            if change == "renew":
                assert asyncio.run(store.end(sessions, ref, by="operator"))
                assert asyncio.run(store.end_note(sessions, ref))
            else:
                if change == "move":
                    catalog["openai"].address = "https://revised.example/v1"
                    asyncio.run(company.load(sessions, config))
                assert last(admin.put(f"{KEYS}/{key_id}", json={"key": KEY if change == "move" else "new-value", **SHOWN}))["replaced"]
            active = get_app_config()
            current = asyncio.run(store.begin(sessions, active, ref, "refused", provider="openai"))
            assert current
            assert asyncio.run(store.note(sessions, active, ref, model=IDS[-1], provider="openai", status=401, code=None))
            fresh = key_states.target_of(active.without_states(), current, "asked")
            assert fresh.model == targets[0].model
            before = overview(admin)["notices"]
        finally:
            finish.set()
        response = request.result()
        assert response.status_code == 200 and response.json()["checks"][0]["works"]
    assert {i["kind"] for i in before} == {"company_key_refused", "unknown_refusal"}
    assert overview(admin)["notices"] == before
    assert not key_states._joins(fresh, targets[0])


def test_overlapping_checks_do_not_duplicate_a_probe(admin, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    config = get_app_config()
    subject = config.key_ref_of(config.default_row())
    assert asyncio.run(store.begin(get_session_factory(), config, subject, "refused", provider="openai"))
    (issue,) = overview(admin)["notices"]
    started_probe, finish = Event(), Event()
    sent = []

    async def send(target):
        sent.append(target)
        if len(sent) == 1:
            started_probe.set()
            assert await asyncio.to_thread(finish.wait, 20)
        return key_states.CheckOutcome(True, None, datetime.now(UTC))

    monkeypatch.setattr(model_checks, "send", send)
    url = ROOT + "/notices/check"
    payload = {"notice": issue["id"]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(admin.post, url, json=payload)
        try:
            assert started_probe.wait(20)
            second = admin.post(url, json=payload)
            assert second.status_code == 429 and second.json()["detail"]["code"] == "busy"
            assert len(sent) == 1
        finally:
            finish.set()
        assert first.result().json()["notices"] == []


def test_removing_a_key_during_a_read_keeps_its_snapshot(admin, remote, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from deerflow.persistence import agents

    key_id = last(admin.post(KEYS, json=ADD))["id"]
    reading, finish = Event(), Event()
    inventory = agents.make_agent_store

    def pause(config):
        reading.set()
        assert finish.wait(20)
        return inventory(config)

    monkeypatch.setattr(agents, "make_agent_store", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        old = pool.submit(overview, admin)
        try:
            assert reading.wait(20)
            assert admin.delete(f"{KEYS}/{key_id}").status_code == 200
        finally:
            finish.set()
        before = old.result()
    after = overview(admin)
    assert before["keys"][0]["id"] == before["rows"][-1]["asked"][0]["key"] == key_id
    assert after["keys"] == [] and len(after["rows"]) == len(before["rows"]) - 1


def test_company_and_operator_receive_relocation_status(install, command, monkeypatch):
    from test_move_saved_keys import SAVED as sample

    install.save_key("openai", sample)
    install.start()
    providers = load_providers(None).providers
    providers["openai"].address = "https://elsewhere.example/v1"
    monkeypatch.setattr(company, "pack_providers", lambda path: providers)
    report = command()
    assert "openai (OPENAI_API_KEY): address moved" in report and sample not in report


def test_replacement_refreshes_explicit_endpoint_in_imported_model(admin, providers, remote):
    catalog = providers
    first = catalog["openai"]
    old = first.address.rstrip("/")
    saved = dict(id=IDS[1], name="from-backup", place=0, entry={"use": first.use, "model": IDS[1], "model_provider": "openai", first.address_field: old})
    row = company.new_key("openai", old, COLLEAGUE, False)
    key_id = asyncio.run(company.change(get_session_factory(), row, COLLEAGUE, "added", key=KEY, models=[saved]))
    first.address = "https://changed.example/v1"
    assert last(admin.put(f"{KEYS}/{key_id}", json={"key": "new-secret", **SHOWN}))["replaced"]
    assert get_app_config().address_of("from-backup") == first.address


def test_search_attention_is_for_administrator_navigation_only(admin, app):
    app.state.search_service = SimpleNamespace(needs_attention=lambda: True)
    for path in ("", "/summary"):
        view = overview(admin, path)
        assert view["asks_for_administrator"] is True
        assert view["notices"] == []
    assert "ai_models_attention" not in _person(app).get("/api/features").json()
    assert admin.get("/api/features").json()["ai_models_attention"] is True
    app.state.search_service = SimpleNamespace(needs_attention=lambda: False)
    assert admin.get("/api/features").json()["ai_models_attention"] is False
