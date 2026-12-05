"""Submit queued files through Chromium and the installed Compose frontend."""

import os
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from _compose_browser_session import signed_in_browser


@contextmanager
def queued_file_composer(compose, session, thread, instance_id_or_none):
    from playwright.sync_api import expect

    origin = compose.url.rstrip("/")
    thread_path = quote(thread, safe="")
    submit_url = re.compile(rf"{re.escape(origin)}/api/threads/{re.escape(thread_path)}/runs/([^/?]+)/inputs")
    ordinary_upload_paths = {f"/api/threads/{thread_path}/uploads"}
    instance = instance_id_or_none
    if instance:
        files = f"/api/agent-instances/{quote(instance, safe='')}/conversations/{thread_path}/files"
        ordinary_upload_paths.update((files, files + "/operations"))

    with signed_in_browser(compose, session) as page:
        uploads = []

        def observe_upload(request):
            path = urlsplit(request.url).path
            if request.method == "POST" and path in ordinary_upload_paths:
                uploads.append(path)

        page.on("request", observe_upload)
        page.goto(f"{origin}/workspace/chats/{thread_path}", wait_until="domcontentloaded", timeout=30_000)
        send_update = page.get_by_role("button", name="Send update", exact=True)
        expect(send_update).to_be_visible(timeout=30_000)
        composer = page.locator("form").filter(has=send_update)
        textarea = composer.get_by_placeholder("How can I assist you today?", exact=True)
        mode = composer.get_by_role("button", name="Send while working", exact=True)
        if instance:
            address = "/workspace/instances?" + urlencode({"instance": instance})
            expect(page.locator(f'header a[href="{address}"]')).to_be_visible()
            expect(mode).to_have_count(0)
            expect(composer.get_by_text("Queue", exact=True)).to_be_visible()
        else:
            expect(mode).to_have_text("Queue")

        def send(text, filename, content):
            textarea.fill(text)
            attach = composer.get_by_test_id("add-attachments-button")
            expect(attach).to_be_enabled()
            with page.expect_file_chooser() as chooser:
                attach.click()
            chooser.value.set_files({"name": filename, "mimeType": "text/plain", "buffer": content})
            chip = composer.get_by_text(filename, exact=True)
            expect(chip).to_be_visible()
            with page.expect_response(lambda response: response.request.method == "POST" and bool(submit_url.fullmatch(response.url)), timeout=25_000) as received:
                send_update.click()

            response = received.value
            assert response.ok, f"Queue POST returned HTTP {response.status}"
            assert response.request.headers["content-type"].startswith("multipart/form-data; boundary=")
            receipt = response.json()
            assert str(uuid.UUID(receipt["id"])) == receipt["id"]
            assert receipt["target_run_id"] == submit_url.fullmatch(response.url)[1]
            assert (receipt["mode"], receipt["text"], receipt["status"]) == ("queue", text, "pending")
            assert receipt["files"] == [{"filename": filename, "size": len(content)}]

            row = page.get_by_test_id("run-input-item").filter(has=page.get_by_text(text, exact=True))
            expect(row).to_have_attribute("data-input-status", "pending", timeout=20_000)
            expect(row.get_by_text(filename, exact=True)).to_be_visible()
            expect(textarea).to_have_value("")
            expect(chip).to_have_count(0)
            assert not uploads, uploads
            return receipt

        yield send
        if evidence := os.environ.get("EVIDENCE"):
            kind = "synth" if instance else "ordinary"
            page.get_by_test_id("run-inputs").screenshot(path=Path(evidence) / f"queued-files-{kind}-composer.png")
        assert not uploads, uploads
