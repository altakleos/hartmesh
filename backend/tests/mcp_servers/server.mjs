// One tool on a published TypeScript MCP server library, for run.py:
// node server.mjs <package> <mode> <port> <file>, run beside its node_modules.
// The tool adds a line to the file for each time it runs.
import { appendFileSync } from "node:fs";
import { createServer } from "node:http";
import { randomUUID } from "node:crypto";
import { Readable } from "node:stream";
import { z } from "zod";

const [library, mode, port, ran] = process.argv.slice(2);

function act({ text }) {
  appendFileSync(ran, `${text}\n`);
  if (text === "fail") throw new Error("The tool failed");
  return { content: [{ type: "text", text: `done:${text}` }] };
}

function named(McpServer) {
  const server = new McpServer({ name: "matrix", version: "1" });
  if (library.endsWith("/sdk")) server.tool("act", "Do something that must not happen twice.", { text: z.string() }, act);
  else server.registerTool("act", { description: "Do something that must not happen twice.", inputSchema: z.object({ text: z.string() }) }, act);
  return server;
}

async function handler() {
  if (!library.endsWith("/sdk")) {
    const { McpServer, createMcpHandler } = await import("@modelcontextprotocol/server");
    const mcp = createMcpHandler(() => named(McpServer), { legacy: mode === "new-form-only" ? "reject" : "stateless" });
    return async (req, res) => {
      const body = req.method === "POST" ? { body: Readable.toWeb(req), duplex: "half" } : {};
      const answer = await mcp.fetch(new Request(`http://127.0.0.1:${port}${req.url}`, { method: req.method, headers: req.headers, ...body }));
      res.writeHead(answer.status, Object.fromEntries(answer.headers));
      if (answer.body) Readable.fromWeb(answer.body).pipe(res);
      else res.end();
    };
  }
  const { McpServer } = await import("@modelcontextprotocol/sdk/server/mcp.js");
  const { StreamableHTTPServerTransport } = await import("@modelcontextprotocol/sdk/server/streamableHttp.js");
  const { SSEServerTransport } = await import("@modelcontextprotocol/sdk/server/sse.js");
  const sessions = new Map();
  if (mode === "sse") {
    return async (req, res) => {
      const url = new URL(req.url, "http://127.0.0.1");
      if (req.method === "POST") return sessions.get(url.searchParams.get("sessionId")).handlePostMessage(req, res);
      const transport = new SSEServerTransport("/messages", res);
      sessions.set(transport.sessionId, transport);
      await named(McpServer).connect(transport);
    };
  }
  if (mode === "stateless") {
    return async (req, res) => {
      const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined });
      await named(McpServer).connect(transport);
      await transport.handleRequest(req, res);
    };
  }
  return async (req, res) => {
    let transport = sessions.get(req.headers["mcp-session-id"]);
    if (!transport) {
      transport = new StreamableHTTPServerTransport({ sessionIdGenerator: randomUUID, onsessioninitialized: (id) => void sessions.set(id, transport) });
      await named(McpServer).connect(transport);
    }
    await transport.handleRequest(req, res);
  };
}

const serve = await handler();
createServer((req, res) => serve(req, res).catch(() => res.writableEnded || res.writeHead(500).end())).listen(Number(port), "127.0.0.1");
