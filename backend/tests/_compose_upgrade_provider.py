"""Add one authenticated, deterministic MCP tool to the rehearsal's scripted model server."""

import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from runpy import run_path

from support.mcp_endpoint_stubs import EndpointStub

MODEL = Path(__file__).resolve().parents[2] / "docker/acceptance/provider.py"


class Handler(run_path(str(MODEL))["Handler"]):
    def do_POST(self):  # noqa: N802 - http.server protocol
        if self.path != "/rehearsal-mcp":
            return super().do_POST()
        if self.headers.get("Authorization") != "Bearer fixture-by-address-token":
            return self.send_error(401)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536:
            return self.send_error(413)
        reply = EndpointStub._answer(json.loads(self.rfile.read(size)))
        body = b"" if reply is None else json.dumps(reply).encode()
        self.send_response(202 if reply is None else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 18080), Handler).serve_forever()
