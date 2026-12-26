"""Exercise the mounted rehearsal's browser driver against real loopback HTTP failures."""

import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from time import sleep

import pytest

pytestmark = pytest.mark.live


@pytest.mark.parametrize(
    ("opening", "should_reload", "should_fill"),
    [
        ("healthy", False, True),
        ("interrupted", True, True),
        ("history-ok", True, True),
        ("history-denied", False, False),
        ("history-malformed", False, False),
        ("history-invalid-entry", False, False),
        ("delayed-history", True, True),
        ("generic-failure", True, True),
        ("denied", False, False),
        ("interrupted-twice", True, False),
        ("unconfirmed-reload", True, False),
        ("foreign-metadata", True, False),
        ("foreign-initial", False, False),
        ("malformed-reload", True, False),
        ("wrong-thread", False, False),
        ("page-lost", True, True),
    ],
)
def test_browser_opens_only_the_requested_conversation(opening, should_reload, should_fill):
    playwright = pytest.importorskip("playwright.sync_api")
    from _compose_connection_evidence import fill_conversation_editor

    chat_path = "/workspace/chats/notice"
    thread_path = "/api/langgraph/threads/notice"
    page_path = "/api/threads/notice/messages/page"
    visits = []
    document = b"""<textarea disabled aria-label="Message" placeholder="Type your message"></textarea>
<button hidden onclick="location.reload()">Reload conversation</button><script>
const path = '/api/langgraph/threads/notice';
async function read(url, init) { const response = await fetch(url, init); await response.text(); return response.ok; }
const metadata = read(path), historyRead = read(path + '/history', {method: 'POST'});
Promise.allSettled([metadata, historyRead]);
// As the page does: a lost read of the messages shows the button at once, whatever else is still out.
if (window.pageRead) read('/api/threads/notice/messages/page').then(
  ok => { if (!ok) throw new Error(); },
).catch(() => { document.querySelector('textarea').disabled = true; document.querySelector('button').hidden = false; window.lost = true; });
Promise.allSettled(window.independentHistory ? [metadata] : [metadata, historyRead]).then(reads => {
  if (window.lost) return;
  if (window.fixtureEditable || reads.every(read => read.status === 'fulfilled' && read.value))
    document.querySelector('textarea').disabled = false;
  else document.querySelector('button').hidden = false;
});
</script>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == chat_path:
                visits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                if opening == "wrong-thread":
                    self.wfile.write(b"<script>history.replaceState(null, '', '/workspace/chats/another')</script>")
                if opening == "unconfirmed-reload" and len(visits) == 2:
                    self.wfile.write(b"<script>window.fixtureEditable = true</script>")
                if opening == "delayed-history":
                    self.wfile.write(b"<script>window.independentHistory = true</script>")
                if opening == "page-lost":
                    self.wfile.write(b"<script>window.pageRead = true</script>")
                self.wfile.write(document)
            elif self.path == page_path:
                if len(visits) == 1:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"data":[],"has_more":false}')
            elif self.path in {thread_path, thread_path + "/history"}:
                if opening == "page-lost" and self.path == thread_path:
                    sleep(0.4)
                if opening == "delayed-history" and self.path.endswith("/history"):
                    sleep(0.4)
                initial_failure = opening in {"interrupted", "unconfirmed-reload", "delayed-history", "foreign-metadata", "malformed-reload"} or (
                    opening in {"history-ok", "history-denied", "history-malformed", "history-invalid-entry"} and self.path == thread_path
                )
                if opening in {"interrupted-twice", "wrong-thread"} or (initial_failure and len(visits) == 1):
                    self.connection.shutdown(socket.SHUT_RDWR)
                else:
                    self.send_response(403 if opening in {"denied", "history-denied", "unconfirmed-reload"} else 200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    if self.path == thread_path:
                        self.wfile.write(b'{"thread_id":"another"}' if opening in {"foreign-initial", "foreign-metadata"} else b'{"thread_id":"notice"}')
                    elif opening == "history-invalid-entry":
                        self.wfile.write(b"[{}]")
                    elif opening == "delayed-history":
                        self.wfile.write(b'[{"checkpoint_id":"prior"}]')
                    else:
                        self.wfile.write(b"incorrect" if opening in {"malformed-reload", "history-malformed"} else b"[]")
            else:
                self.send_error(404)

        do_POST = do_GET

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with playwright.sync_playwright() as driver, driver.chromium.launch() as browser:
                page = browser.new_page()
                origin = f"http://127.0.0.1:{server.server_port}"
                evidence = {}
                if opening == "generic-failure":
                    page.route(lambda url: url in {origin + thread_path, origin + thread_path + "/history"}, lambda route: route.abort("failed") if len(visits) == 1 else route.continue_())

                def open_editor():
                    fill_conversation_editor(page, origin + chat_path, origin + thread_path, "Read the notice", evidence)

                if should_fill:
                    open_editor()
                    assert page.get_by_role("textbox").input_value() == "Read the notice"
                else:
                    with pytest.raises(AssertionError):
                        open_editor()
                    assert page.get_by_role("textbox").input_value() == ""
                assert len(visits) == (2 if should_reload else 1)
                assert ("reload_reads" in evidence) == should_reload
                for key in ("metadata", "history"):
                    initial = evidence["initial_reads"][key]["attempts"]
                    if opening == "wrong-thread":
                        continue  # The navigation can be rejected before any reads finish.
                    if opening == "foreign-initial":
                        if key == "metadata":
                            assert initial[-1]["valid_body"] is False
                        continue
                    if opening in {"history-malformed", "history-invalid-entry"} and key == "history":
                        assert initial[-1]["valid_body"] is False
                    elif opening == "healthy" or opening == "page-lost" or (opening == "history-ok" and key == "history"):
                        assert initial[-1]["http_status"] == 200
                    elif opening == "denied" or (opening == "history-denied" and key == "history"):
                        assert initial[-1]["http_status"] == 403
                    else:
                        assert all(row["state"] == "failed" and "http_status" not in row for row in initial)
                        if opening == "generic-failure":
                            assert {row["failure_kind"] for row in initial} == {"failed"}
                    if should_reload:
                        final = evidence["reload_reads"][key]["attempts"][-1]
                        if should_fill:
                            assert final["state"] == "completed" and final["http_status"] == 200 and final["valid_body"]
                        elif opening == "unconfirmed-reload":
                            assert final["http_status"] == 403
                        elif opening in {"foreign-metadata", "malformed-reload"}:
                            assert final["valid_body"] is (key != ("metadata" if opening == "foreign-metadata" else "history"))
                        else:
                            assert final["state"] == "failed" and "http_status" not in final
        finally:
            server.shutdown()
            thread.join()
