"""Stand-in sources for the pinned SearXNG, run inside its container on 127.0.0.1.

The path names the source; ``modes.json`` beside this file says how each one
answers: ``results``, ``empty``, ``refuse``, or the address of its one result. It is read on every request, so
the test changes an answer by rewriting the file.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODES = Path(__file__).with_name("modes.json")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.split("?", 1)[0].strip("/")
        mode = json.loads(MODES.read_text()).get(name, "empty")
        if mode == "refuse":
            self.send_response(403)
            self.end_headers()
            return
        rows = []
        if mode == "results" or mode.startswith("https://"):
            url = mode if mode.startswith("https://") else f"https://example.org/{name}"
            row = {"url": url, "title": f"Result from {name}", "content": "A result."}
            if name.startswith("i"):
                row.update(img_src=f"https://example.org/{name}.png", template="images.html")
            rows.append(row)
        body = json.dumps({"results": rows}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
