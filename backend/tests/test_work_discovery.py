"""The query belongs to a single view, even for one account."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.gateway.auth.config import AuthConfig
from app.gateway.work_discovery import Query, View, words


def request(source="session", person="reader", role="user"):
    auth = SimpleNamespace(user=SimpleNamespace(id=person, system_role=role), permissions=["threads:read"])
    return SimpleNamespace(state=SimpleNamespace(auth=auth, user=auth.user, auth_source=source))


def query(**options):
    return Query(**(dict(query="Straße.a-90_100% *", locale="en-US", time_zone="America/Los_Angeles") | options))


def test_terms_dates_and_context():
    assert words(query().query) == ("strasse", "a", "90", "100%", "*")
    assert words(". -- _") == ()
    date = datetime(2026, 1, 1, 0, 3, tzinfo=UTC)
    assert View(request(), query()).date(date) == ("december", "2025")
    assert View(request(), query(locale="zh-CN", time_zone="Asia/Shanghai")).date(date) == ("一月", "2026")
    with pytest.raises(HTTPException):
        View(request(), query(time_zone="../UTC"))


def test_view_specific(monkeypatch):
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    position = View(request(), query()).seal("chats", ["private", 5])
    assert "private" not in position
    assert View(request(), query()).open("chats", position) == ["private", 5]
    for actor, body, group, token in [
        (request("pat"), query(), "chats", position),
        (request(person="other"), query(), "chats", position),
        (request(role="admin"), query(), "chats", position),
        (request(), query(), "tasks", position),
        (request(), query(locale="zh-CN"), "chats", position),
        (request(), query(query="different"), "chats", position),
        (request(), query(time_zone="UTC"), "chats", position),
        (request(), query(), "chats", position + "x"),
    ]:
        with pytest.raises(HTTPException) as error:
            View(actor, body).open(group, token)
        assert error.value.status_code == 409
