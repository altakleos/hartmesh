"""Typed credentials are checked before storage; probes may name only the caller's own row."""

import json
from unittest.mock import AsyncMock

import pytest
from test_service_connection_setup import _seed
from test_service_connection_setup import installation as installation

from app.connections.store import ConnectionRefusal
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow


@pytest.mark.asyncio
async def test_key_probe_before_storage_and_public_host_outage(installation, monkeypatch):
    from app.connections import probes

    build, sessions, _ = installation
    service = build(host=None)
    service.set_enabled("sample-pay", True, "ana")
    for model in (UserRow, DisabledIdentityRow):
        model.__table__.create(sessions.kw["bind"], checkfirst=True)
    with sessions.begin() as db:
        db.add(UserRow(id="ana", email="ana@example.com", system_role="admin"))
    values = {"api_key": "sample-checked-key"}
    seen = []

    async def check(service_id, provided):
        with sessions() as db:
            seen.append(db.query(ServiceConnectionRow).count())
        assert service_id == "sample-pay" and provided == values
        return ["read"]

    monkeypatch.setattr(probes, "probe_service_key", check)
    view = await probes.put_key(service, "sample-pay", "ana", values)
    assert seen == [0] and view["method"] == "key" and view["state"] == "connected"
    assert not any(v in json.dumps(view) for v in values.values())
    with sessions() as db:
        row = db.query(ServiceConnectionRow).one()
        assert "sample-checked-key" not in row.access_token_enc
        assert json.loads(service.store.open_connection_secrets(row)[0]) == values


@pytest.mark.asyncio
async def test_check_selects_only_the_owner_and_verification_never_leaks_names(installation, monkeypatch):
    from app.connections import probes

    build, sessions, _ = installation
    service = build(verification=True)
    service.set_enabled("sample-mail", True, "admin")
    with sessions.begin() as db:
        _seed(db, "a" * 32, owner="ana")
        _seed(db, "b" * 32, owner="ben")
    check = AsyncMock(return_value={"state": "connected", "tool_count": 2, "tool_names": ["read", "write"], "problem": None})
    monkeypatch.setattr(probes, "probe_connection", check)
    result = await probes.check(service, "sample-mail", "personal", "ana")
    assert result["tool_names"] == ["read", "write"]
    check.assert_awaited_once_with("a" * 32, verification=True)
    with pytest.raises(ConnectionRefusal, match="connection") as missing:
        await probes.check(service, "sample-mail", "personal", "other")
    assert missing.value.reason == "not-connected"
