import pytest

from deerflow.config.review_wait import END, installation_wait, validate_wait


def test_wait_from_installation_snapshot_does_not_reload(monkeypatch):
    from deerflow.config import app_config

    monkeypatch.setattr(app_config, "get_app_config", lambda **kwargs: pytest.fail("Unexpected configuration reload"))
    snapshot = app_config.AppConfig.model_construct
    assert installation_wait(snapshot=snapshot()) == 259200
    assert installation_wait(snapshot=snapshot(action_review_wait_seconds=20)) == 20
    with pytest.raises(ValueError):
        installation_wait(snapshot=snapshot(action_review_wait_seconds=False))


def test_provider_wait(monkeypatch):
    from deerflow.config import app_config

    data = {}

    def installed(*, use_runtime_override):
        assert use_runtime_override is False
        return app_config.AppConfig.model_construct(**data)

    monkeypatch.setattr(app_config, "get_app_config", installed)
    assert installation_wait() == 259200
    data["action_review_wait_seconds"] = 15
    assert installation_wait() == 15
    for value in (None, True, 0, -1, "1", 1.5, END):
        data["action_review_wait_seconds"] = value
        with pytest.raises(ValueError, match="Action unavailable"):
            installation_wait()
    with pytest.raises(ValueError):
        validate_wait(5, now=END - 5)
