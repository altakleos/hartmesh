"""A company with Slack in some state, and everything the product tells people about it.

The pack is written here and not taken from the example pack, so that a change
of the example does not change the recorded answers. ``shared`` and ``address``
add what a provider supplies for a Slack app of its own.
"""

from __future__ import annotations

import json

from support.provider_app import write_pack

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
