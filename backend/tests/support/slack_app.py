"""A company with Slack in some state, and everything the product tells people about it.

The pack is written here and not taken from the example pack, so that a change
of the example does not change the recorded answers. ``shared`` and ``address``
add what a provider supplies for a Slack app of its own.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from support.provider_app import SETTINGS, WRAPPING, write_pack

EXAMPLE = Path(__file__).resolve().parents[3] / "deploy/compose/examples/product/channels"
PERMISSIONS = ["app_mentions:read", "chat:write", "im:history"]
DAY = "2026-12-01"


def guide(permissions=PERMISSIONS):
    words = {"en": "Press **Create**.", "zh": "点击 **Create**。"}
    settings = {"display_information": {"name": "{product}"}, "oauth_config": {"scopes": {"bot": permissions}}}
    return {"format": 1, "settings": settings, "steps": [{"title": words, "text": words}]}


def write_slack_pack(root, *, shared="absent", address=None, verified=DAY, slack_guide=None):
    """The services of ``write_pack`` and the chat apps; ``shared="absent"`` is a pack of the release before."""
    write_pack(root, address=address)
    slack = {"id": "slack", "verified": verified} | ({} if shared == "absent" else {"shared": shared})
    documents = {"channels.json": {"format": 1, "apps": [slack, {"id": "discord", "verified": None}]}, "slack.json": guide() if slack_guide is None else slack_guide}
    (root / "channels").mkdir()
    for name, document in documents.items():
        (root / "channels" / name).write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return root


def ready_to_sign_in(monkeypatch, settings=SETTINGS):
    """Set the environment, and return the blocks of ``AppConfig``, that adding the app needs beside the pack."""
    for name, value in {**dict.fromkeys(SETTINGS, ""), **WRAPPING, **settings}.items():
        monkeypatch.setenv(name, value)
    return {"database": {"backend": "sqlite"}, "connection_sign_in": {"public_base_url": "https://app.example.test"}}


def copy_example_channels(root):
    """The example pack's chat apps, without the provider's app and without a guide."""
    shutil.copytree(EXAMPLE, root / "channels", ignore=shutil.ignore_patterns("slack.json"))
    file = root / "channels/channels.json"
    document = json.loads(file.read_text(encoding="utf-8"))
    for app in document["apps"]:
        app.pop("shared", None)
    file.write_text(json.dumps(document), encoding="utf-8")
    return root
