"""One tool on a published MCP server library, for ``run.py``.

``python server.py <library> <mode> <port> <file>``, with the library's version
chosen by whoever starts it. The tool adds a line to the file for each time it
runs, so that a call that arrives twice is seen.
"""

import sys

import uvicorn

library, mode, port, ran = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
stateless, plain = mode.startswith("stateless"), mode.endswith("json")


def act(text: str) -> str:
    """Do something that must not happen twice."""
    with open(ran, "a", encoding="utf-8") as log:
        log.write(text + "\n")
    if text == "fail":
        raise ValueError("The tool failed")
    return f"done:{text}"


if library == "fastmcp":
    from fastmcp import FastMCP

    server = FastMCP("matrix")
    server.tool(act)
    app = server.http_app(transport="sse") if mode == "sse" else server.http_app(path="/mcp", stateless_http=stateless, json_response=plain)
else:
    try:
        from mcp.server import MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP

        server = FastMCP("matrix", stateless_http=stateless, json_response=plain)
        server.tool()(act)
        app = server.sse_app() if mode == "sse" else server.streamable_http_app()
    else:
        server = MCPServer("matrix")
        server.tool()(act)
        app = server.sse_app() if mode == "sse" else server.streamable_http_app(stateless_http=stateless, json_response=plain)

uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
