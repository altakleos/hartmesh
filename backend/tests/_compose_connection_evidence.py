"""Measure initial browser reads and correlate its final notice with the durable run."""

from contextlib import contextmanager
from time import monotonic

_BROWSER_FAILURES = {
    "net::ERR_ABORTED": "aborted",
    "net::ERR_ACCESS_DENIED": "access-denied",
    "net::ERR_BLOCKED_BY_ADMINISTRATOR": "blocked-by-policy",
    "net::ERR_BLOCKED_BY_CLIENT": "blocked-by-client",
    "net::ERR_BLOCKED_BY_CSP": "blocked-by-policy",
    "net::ERR_BLOCKED_BY_ORB": "blocked-by-policy",
    "net::ERR_BLOCKED_BY_RESPONSE": "blocked-by-response",
    "net::ERR_CACHE_MISS": "cache-miss",
    "net::ERR_CACHE_READ_FAILURE": "cache-read-failure",
    "net::ERR_CERT_AUTHORITY_INVALID": "certificate-error",
    "net::ERR_CONNECTION_CLOSED": "connection-closed",
    "net::ERR_CONNECTION_FAILED": "connection-failed",
    "net::ERR_CONNECTION_REFUSED": "connection-refused",
    "net::ERR_CONNECTION_RESET": "connection-reset",
    "net::ERR_EMPTY_RESPONSE": "empty-response",
    "net::ERR_FAILED": "failed",
    "net::ERR_INTERNET_DISCONNECTED": "disconnected",
    "net::ERR_NAME_NOT_RESOLVED": "name-not-resolved",
    "net::ERR_NETWORK_CHANGED": "network-changed",
    "net::ERR_TIMED_OUT": "timed-out",
}

_INTERRUPTED = {
    "aborted",
    "cache-miss",
    "cache-read-failure",
    "connection-closed",
    "connection-failed",
    "connection-refused",
    "connection-reset",
    "disconnected",
    "empty-response",
    "failed",
    "name-not-resolved",
    "network-changed",
    "timed-out",
}


def _valid_thread_body(request, thread_id):
    try:
        body = request.response().json()
    except Exception:
        # An unreadable browser response cannot establish authority. Keep its contents out of evidence.
        return False
    if request.url.partition("?")[0].endswith("/messages/page"):
        return isinstance(body, dict) and isinstance(body.get("data"), list) and isinstance(body.get("has_more"), bool)
    if request.method == "GET":
        return isinstance(body, dict) and body.get("thread_id") == thread_id
    return isinstance(body, list) and all(isinstance(item, dict) and isinstance(item.get("checkpoint_id"), str) for item in body)


@contextmanager
def observe_initial_thread_reads(page, thread_url, evidence, *, key="initial_reads"):
    """Observe only the reads that decide whether a conversation opens, between navigation and the first edit."""
    page_url = thread_url.replace("/api/langgraph/threads/", "/api/threads/") + "/messages/page"
    endpoints = {("GET", thread_url): "metadata", ("POST", thread_url + "/history"): "history", ("GET", page_url): "page"}
    attempts = {"metadata": [], "history": [], "page": []}
    tracked = {}
    start = monotonic()

    def elapsed_ms():
        return round((monotonic() - start) * 1000)

    def issued(request):
        kind = endpoints.get((request.method, request.url.partition("?")[0]))
        if kind is not None:
            row = {"state": "pending", "started_ms": elapsed_ms()}
            attempts[kind].append(row)
            tracked[request] = row

    def headers(response):
        if response.request in tracked:
            tracked[response.request]["http_status"] = response.status

    def ended(request, state):
        if request in tracked:
            row = tracked.pop(request)
            if state == "completed" and 200 <= row.get("http_status", 0) < 300:
                row["valid_body"] = _valid_thread_body(request, thread_url.rsplit("/", 1)[-1])
            row.update(state=state, elapsed_ms=elapsed_ms() - row["started_ms"])
            if state == "failed":
                row["failure_kind"] = _BROWSER_FAILURES.get(request.failure, "other")

    listeners = {"request": issued, "response": headers, "requestfinished": lambda req: ended(req, "completed"), "requestfailed": lambda req: ended(req, "failed")}
    for event, handler in listeners.items():
        page.on(event, handler)
    try:
        yield attempts
    finally:
        duration = elapsed_ms()
        for row in tracked.values():
            row["elapsed_ms"] = duration - row["started_ms"]
        evidence[key] = {
            "observation_ms": duration,
            **{kind: {"state": rows[-1]["state"] if rows else "not-issued", "attempts": rows} for kind, rows in attempts.items()},
        }
        for event, handler in listeners.items():
            page.remove_listener(event, handler)


def opening_read_state(attempts, *, editable):
    for rows in attempts.values():
        for row in rows:
            status = row.get("http_status")
            if status is not None and not 200 <= status < 300:
                return "refused"
            if row["state"] == "completed" and row.get("valid_body") is not True:
                return "refused"
            if row["state"] == "failed" and (status is not None or row.get("failure_kind") not in _INTERRUPTED):
                return "refused"
    # A conversation need not have asked for its message page yet; the other two reads it must have.
    if not all(rows for kind, rows in attempts.items() if kind != "page"):
        return "pending"
    last = {kind: rows[-1]["state"] for kind, rows in attempts.items() if rows}
    if editable:
        return "confirmed" if all(state == "completed" for state in last.values()) else "pending"
    # The Reload button answers a failed metadata lookup or a failed read of the message page, and can
    # render while the other reads are still out, or between SDK attempts at the history.
    if "pending" in last.values():
        return "pending"
    if last["metadata"] != "failed" and last.get("page") != "failed":
        return "refused"
    if last["history"] == "completed" or len(attempts["history"]) >= len(attempts["metadata"]):
        return "interrupted"
    return "pending"


def _await_opening_reads(page, attempts, *, editable):
    # The editor and Reload button can render before the independent SDK history read finishes.
    deadline = monotonic() + 30
    while (state := opening_read_state(attempts, editable=editable)) == "pending":
        assert monotonic() < deadline, "Conversation reads did not settle before the opening deadline"
        page.wait_for_timeout(50)  # Dispatch the observer's Playwright events while checking both reads.
    assert state == ("confirmed" if editable else "interrupted"), "Conversation reads do not qualify for this edit or reload"


def fill_conversation_editor(page, chat_url, thread_url, prompt, evidence):
    from playwright.sync_api import expect

    editor = page.get_by_role("textbox", name="Message", exact=True)
    editable = editor.and_(page.locator("textarea:enabled"))
    reload = page.get_by_role("button", name="Reload conversation", exact=True)
    for key in ("initial_reads", "reload_reads"):
        with observe_initial_thread_reads(page, thread_url, evidence, key=key) as attempts:
            if key == "initial_reads":
                document = page.goto(chat_url, wait_until="domcontentloaded")
            else:
                assert page.url == chat_url, "Conversation changed before reload"
                with page.expect_navigation(wait_until="domcontentloaded") as navigation:
                    reload.click()
                document = navigation.value
            assert document and document.ok and page.url == chat_url, "The requested conversation did not open"
            expect(editable.or_(reload)).to_be_visible(timeout=30000)
            assert page.url == chat_url, "Conversation changed before the first edit"
            ready = editable.is_visible()
            if ready and key == "initial_reads":
                _await_opening_reads(page, {"metadata": attempts["metadata"]}, editable=True)
            elif (not ready and key == "initial_reads") or (ready and key == "reload_reads"):
                _await_opening_reads(page, attempts, editable=ready)
        if ready:
            assert page.url == chat_url, "Conversation changed before the first edit"
            editor.fill(prompt)
            assert page.url == chat_url, "Conversation changed during the first edit"
            return
        assert key == "initial_reads", "Conversation unavailable after reload"


def _answer_text(message):
    content = message.get("content")
    if not isinstance(content, list):
        return content
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "".join(parts)


def registry_assignment_call(changes, *, instance_id, connection_id, name):
    """Check the address-based connection's public receipt against the grant under test."""
    binding = {"scope": "company", "origin": "assignment", "instance_id": instance_id, "connection_id": connection_id, "connection_name": name}
    required = binding.keys() | {"call_id", "outcome", "reason"}
    return isinstance(changes, dict) and changes.keys() == required and all(changes[field] == value for field, value in binding.items())


def confirmed_browser_notice(thread_id, run_id, expected, messages, events):
    final = next((message for message in reversed(messages) if message.get("type") == "ai" and not message.get("additional_kwargs", {}).get("hide_from_ui")), None)
    if not final or not final.get("id") or final.get("tool_calls") or _answer_text(final) != expected:
        return None
    for event in events:
        if event.get("thread_id") != thread_id or event.get("run_id") != run_id or event.get("event_type") != "llm.ai.response" or event.get("category") != "message":
            continue
        message = event.get("content")
        if isinstance(message, dict) and message.get("type") == "ai" and message.get("id") == final["id"] and _answer_text(message) == expected:
            return final["id"]
    return None
