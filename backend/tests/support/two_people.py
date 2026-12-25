"""The whole Gateway with two people in it, for what one of them may do with a chat of the other's.

Toni begins the chats, Casey is somebody else with an account. A chat loses its owner
in its row, as an earlier release or a failed write left it.
"""

import uuid
from contextlib import contextmanager

import pytest
import sqlalchemy as sa

from deerflow.persistence.engine import get_session_factory
from support.real_gateway import ANSWER, PASSWORD
from support.real_gateway import real_gateway as real_gateway

WORDS = "What only Toni wrote."
NO_OWNER, NO_ROW = "UPDATE threads_meta SET user_id = NULL WHERE thread_id = :chat", "DELETE FROM threads_meta WHERE thread_id = :chat"


def run_with(words, chat=None):
    """A message; with *chat* for the routes that take a conversation from the body and begin a new one."""
    named = {"config": {"configurable": {"thread_id": chat}}} if chat else {}
    return {"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": words}]}, **named}


class House:
    """The Gateway with two people in it, and its database beside it."""

    def __init__(self, browser):
        self.browser = browser
        self.people = {"toni": self._leaves()}
        joined = browser.post("/api/v1/auth/register", json={"email": "casey@example.com", "password": PASSWORD})
        assert joined.status_code == 201, joined.text
        browser.headers["X-CSRF-Token"] = browser.cookies["csrf_token"]
        self.people["casey"] = self._leaves()
        self.ids = {}
        for person in self.people:
            with self.as_(person) as asks:
                self.ids[person] = asks.get("/api/v1/auth/me").json()["id"]

    def _leaves(self):
        kept = dict(self.browser.cookies), self.browser.headers.pop("X-CSRF-Token")
        self.browser.cookies.clear()
        return kept

    @contextmanager
    def as_(self, person):
        cookies, token = self.people[person]
        self.browser.cookies.update(cookies)
        self.browser.headers["X-CSRF-Token"] = token
        try:
            yield self.browser
        finally:
            self._leaves()

    def ask(self, person, chat, name):
        method, path, body = requests_for(chat)[name]
        with self.as_(person) as asks:
            return asks.request(method, path, json=body)

    def sql(self, statement, **values):
        async def ask():
            async with get_session_factory()() as session, session.begin():
                result = await session.execute(sa.text(statement), {key: value for key, value in values.items() if f":{key}" in statement})
                return [tuple(row) for row in result] if result.returns_rows else None

        return self.browser.portal.call(ask)

    def owner(self, chat):
        """The owner of the row, None where it names nobody, or that there is no row."""
        rows = self.sql("SELECT user_id FROM threads_meta WHERE thread_id = :chat", chat=chat)
        return rows[0][0] if rows else "no row"

    def holds(self, chat):
        """How much is saved of a chat, and for whom."""
        counted = {table: self.sql(f"SELECT count(*) FROM {table} WHERE thread_id = :chat", chat=chat)[0][0] for table in ("runs", "run_events", "checkpoints")}
        return counted | {"owner": self.owner(chat)}

    def chat(self, *, person="toni", words=WORDS, lost=None):
        chat = str(uuid.uuid4())
        with self.as_(person) as asks:
            answered = asks.post("/api/runs/wait", json=run_with(words, chat))
        assert answered.status_code == 200 and ANSWER in answered.text, answered.text
        assert self.owner(chat) == self.ids[person]
        if lost:
            self.sql(lost, chat=chat)
        return chat


@pytest.fixture
def house(real_gateway):
    return House(real_gateway)


def requests_for(chat):
    """Every way to read, change, claim or delete a chat by its address."""
    at = f"/api/threads/{chat}"
    return {
        "chat": ("GET", at, None),
        "state": ("GET", f"{at}/state", None),
        "history": ("POST", f"{at}/history", {"limit": 5}),
        "messages": ("GET", f"{at}/messages", None),
        "page": ("GET", f"{at}/messages/page", None),
        "runs": ("GET", f"{at}/runs", None),
        "usage": ("GET", f"{at}/token-usage", None),
        "goal": ("GET", f"{at}/goal", None),
        "write": ("POST", f"{at}/state", {"values": {"title": "Changed"}}),
        "rename": ("PATCH", at, {"metadata": {"title": "Changed"}}),
        "run": ("POST", f"{at}/runs/wait", run_with("Let me in.")),
        "stream": ("POST", f"{at}/runs/stream", run_with("Let me in.")),
        "run named in the body": ("POST", "/api/runs/wait", run_with("Let me in.", chat)),
        "stream named in the body": ("POST", "/api/runs/stream", run_with("Let me in.", chat)),
        "goal set": ("PUT", f"{at}/goal", {"objective": "Take it"}),
        "claim": ("POST", "/api/threads", {"thread_id": chat, "metadata": {}}),
        "delete": ("DELETE", at, None),
    }
