"""A saved ordinary chat retains its real suggestion while the caller's eligibility changes."""

import pytest
from test_service_connection_acceptance import connect, enable
from test_service_connection_acceptance import gateway as gateway
from test_service_connection_setup import installation as installation


@pytest.mark.asyncio
async def test_saved_suggestion_survives_reopen_and_rechecks_after_personal_sign_in(gateway, tmp_path):
    from support.service_suggestion_chat import saved_suggestion_chats

    env = gateway("sample-mail")
    entry, provider = env.entries[0], env.providers["sample-mail"]
    async with env.client as client:
        await enable(client, entry, provider)
        with saved_suggestion_chats(env, tmp_path / "saved.db"):
            created = await client.post("/fixture/chats")
            assert created.status_code == 201
            path = "/fixture/chats/" + created.json()["thread_id"]
            saved = (await client.get(path)).json()["messages"]
            [offer] = [message for message in saved if message["type"] == "tool"]
            assert offer["name"] == "suggest_connection"
            assert offer["artifact"] == {"connection_card": {"kind": "connect", "service_id": "sample-mail", "service_name": "Sample Mail"}}
            assert (await client.post(path + "/eligible")).json() == {"eligible": True}
            await connect(client, entry, provider, scope="personal")
            assert (await client.post(path + "/eligible")).json() == {"eligible": False}
            assert (await client.get(path)).json()["messages"] == saved
