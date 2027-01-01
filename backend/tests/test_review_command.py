"""Provider test review through the operator parser, real account checks and a synthetic endpoint."""

import json
import shutil
from io import StringIO
from types import SimpleNamespace

import pytest
from support.service_examples import EXAMPLE_PACK
from test_service_connection_runtime import installation  # noqa: F401

from app.connections import cli
from app.gateway.auth import config
from app.gateway.auth.jwt import create_access_token
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.user.model import UserRow


@pytest.fixture
def review(installation, tmp_path, monkeypatch):  # noqa: F811
    env = installation("sample-mail")
    root = shutil.copytree(EXAMPLE_PACK, tmp_path / "pack")
    path = root / "connections/services/sample-mail.json"
    data = json.loads(path.read_bytes())
    data.update(mcp_url=env.entry.mcp_url, token_endpoint=env.entry.token_endpoint)
    data["tools"]["company"].extend(["record" + str(i) for i in range(5)])
    path.write_text(json.dumps(data))
    calendar = path.with_name("sample-calendar.json")
    calendar.write_text(json.dumps(dict(json.loads(calendar.read_bytes()), token_endpoint=env.entry.token_endpoint)))
    env.store.catalog = load_service_pack(root, verification=True)
    env.entry = env.store.catalog.entry("sample-mail")
    assert env.entry, env.store.catalog.report.problems
    with env.store.transaction(write=True) as db:
        db.add_all([UserRow(id=actor, email=actor + "@example.test", system_role=role) for actor, role in (("reviewer", "admin"), ("ordinary", "user"))])
        db.get(ServiceConnectionRow, env.id).account_label = "Test label"
    monkeypatch.setattr(config, "_auth_config", config.AuthConfig(jwt_secret="s" * 40))
    env.service = SimpleNamespace(store=env.store, verification=True, reason=None, catalog=env.store.catalog)
    monkeypatch.setattr(cli, "_load_service", lambda: env.service)
    env.directory = tmp_path / "private"
    env.directory.mkdir(mode=0o700)
    env.path = root / "connections/tool-reviews/sample-mail.json"
    env.screen = StringIO()
    monkeypatch.setattr(env.screen, "close", lambda: None)
    env.actor = "reviewer"
    env.rows = [{"name": "record" + str(i), "description": "private prose\x1b\u202e", "inputSchema": {"type": "object", "properties": {"day": {"type": "string", "description": "new"}}}, "vendor": True} for i in range(5)]
    original = env.stub._mcp

    def endpoint(headers, message):
        result = original(headers, message)
        if message.get("method") == "tools/list" and result.status == 200:
            result.body["result"]["tools"] = env.rows
            if getattr(env, "incomplete", False):
                result.body["result"]["resultType"] = "input_required"
        return result

    monkeypatch.setattr(env.stub, "_mcp", endpoint)

    def run(*answers, scope="company"):
        from app.connections import review_command

        choices = iter(answers)

        def ask(prompt):
            if prompt.startswith("Session"):
                return create_access_token(env.actor) if env.actor else "bad-cookie"
            value = next(choices)
            if callable(value):
                value = value()
            return prompt.split()[1] if value == "confirm" else value

        monkeypatch.setattr(review_command, "_terminal", lambda: (env.screen, ask))
        monkeypatch.setattr(review_command, "_directory", lambda: env.directory)
        return cli.main(["review", "sample-mail", scope])

    env.run = run
    yield env
    assert b"tools/call" not in b"".join(env.stub.bodies("/mcp"))


def test_review_is_session_scoped_and_verification_only(review):
    review.service.verification = False
    assert review.run() == 1
    review.service.verification = True
    review.actor = None
    assert review.run() == 1
    review.actor = "ordinary"
    assert review.run() == 1
    with review.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, review.id)
        row.scope, row.owner_user_id, row.choice = "personal", "reviewer", None
    assert review.run(scope="personal") == 1
    assert not review.stub.bodies("/mcp") and not review.screen.getvalue() and not list(review.directory.iterdir())
    review.actor = "reviewer"
    assert review.run("cancel", scope="personal") == 0
    assert review.stub.bodies("/mcp")


def test_review_individual_versions(review, capsys, caplog):
    from deerflow.mcp.tool_reviews import service_identity, version

    old = json.loads(json.dumps(review.rows))
    for item in old:
        item["inputSchema"]["properties"]["day"]["description"] = "old"
    old[2]["vendor"] = 1
    old.append(dict(old[0], name="absent"))
    old_document = {"version": 1, "service": "sample-mail", "identity": service_identity(review.entry), "tools": {item["name"]: {"approved": [item]} for item in old}}
    review.path.parent.mkdir(exist_ok=True)
    review.path.write_text(json.dumps(old_document))
    review.service.catalog = review.store.catalog = load_service_pack(review.path.parents[2], verification=True)
    review.rows.append(dict(old[0], name="denied", description="hidden service detail"))
    assert review.run("approve", "use", "approve", "approve", "", "confirm") == 0
    public = capsys.readouterr()
    assert json.loads(public.out)["selected"] == 4
    assert "private prose" not in public.out + public.err + caplog.text
    screen = review.screen.getvalue()
    assert "hidden service detail" not in screen
    assert "wording only" in screen and "structural" in screen and "absent from listing" in screen
    assert r"\u001b\u202e" in screen and "\x1b" not in screen and '"day"' in screen and '"old"' in screen and '"new"' in screen
    assert json.loads(review.path.read_bytes()) == old_document
    candidate = review.directory / "sample-mail.json"
    assert candidate.stat().st_mode & 0o777 == 0o600
    assert all(secret not in candidate.read_text() for secret in ("Test label", "access-seed", review.id, "reviewer"))
    updated = json.loads(candidate.read_bytes())["tools"]
    assert [len(updated[item["name"]]["approved"]) for item in old] == [2, 2, 2, 2, 1, 1]
    assert updated["record1"]["use"] == version(review.rows[1])
    assert b"".join(review.stub.bodies("/mcp")).count(b"tools/list") == 2
    # Restart the reader on a separate staged pack.
    staged = shutil.copytree(review.path.parents[2], review.directory / "product.next")
    shutil.copyfile(candidate, staged / "connections/tool-reviews/sample-mail.json")
    deployed = load_service_pack(staged, verification=False)
    assert deployed.reviews["sample-mail"]["record1"].use == version(review.rows[1])
    assert deployed.report.digest != review.service.catalog.report.digest
    assert "denied" not in updated


@pytest.mark.parametrize("action", ["cancel", "none", "stale", "exists", "interrupted", "duplicate", "oversize", "private", "revoked", "incomplete", "pack", "unreviewable"])
def test_no_partial_review(review, action, monkeypatch):
    from app.connections import review_command

    out = review.directory / "sample-mail.json"
    review.rows = review.rows[:1]

    def finish():
        if action == "stale":
            review.rows[0]["vendor"] = 1
        elif action == "pack":
            path = review.path.parents[1] / "services/sample-mail.json"
            path.write_bytes(path.read_bytes() + b" ")
        elif action == "revoked":
            with review.store.transaction(write=True) as db:
                db.get(UserRow, "reviewer").token_version += 1
        elif action == "exists":
            out.write_bytes(b"other")
        return "cancel" if action == "cancel" else "confirm"

    if action == "interrupted":

        def interrupted(fd):
            raise OSError("private prose")

        monkeypatch.setattr(review_command.os, "fsync", interrupted)
    elif action == "incomplete":
        review.incomplete = True
    elif action == "unreviewable":
        review.rows[0]["outputSchema"] = "unsupported"
    elif action == "duplicate":
        review.rows *= 2
    elif action == "oversize":
        review.rows[0]["description"] = "x" * 300000
    elif action == "private":
        review.rows[0]["description"] = "Test label access-seed"
    assert review.run("" if action == "none" else "approve", finish) == (0 if action in {"none", "cancel"} else 1)
    if action == "exists":
        assert out.read_bytes() == b"other"
    else:
        assert not list(review.directory.iterdir())
    assert not review.path.exists()


def test_explicit_withdrawal_uses_inspected_baseline_and_preserves_other_versions():
    from app.connections.review_command import _inspect
    from deerflow.mcp.tool_reviews import ToolReview, version

    first = {"name": "read", "description": "first", "inputSchema": {"type": "object"}}
    second = dict(first, description="second")
    review = ToolReview({version(item): item for item in (first, second)}, version(first))
    screen = StringIO()
    choices = iter(["1", "withdraw"])
    records, decisions = _inspect(screen, lambda prompt: next(choices), {"read": second}, {"read": review})
    assert records == {"read": {"approved": [second]}}
    assert decisions == [["read", version(first), "withdraw", "Review changes"]]
    assert len(review.approved) == 2
