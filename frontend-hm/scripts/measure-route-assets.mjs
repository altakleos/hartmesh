#!/usr/bin/env node

import { spawn } from "node:child_process";
import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import net from "node:net";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const NEW_CHAT_ROUTE = "/workspace/chats/new";
const DEMO_THREAD_ID = "7cfa5f8f-a2f8-47ad-acbd-da7137baf990";
export const ROUTES = [
  "/login",
  "/workspace/chats",
  NEW_CHAT_ROUTE,
  `/workspace/chats/${DEMO_THREAD_ID}`,
];

/**
 * @param {boolean} staticWebsiteOnly
 * @param {Readonly<Record<string, string | undefined>>} baseEnvironment
 */
export function createBuildEnvironment(
  staticWebsiteOnly,
  baseEnvironment = process.env,
) {
  const environment = { ...baseEnvironment };
  if (staticWebsiteOnly) {
    environment.NEXT_PUBLIC_STATIC_WEBSITE_ONLY = "true";
  } else {
    delete environment.NEXT_PUBLIC_STATIC_WEBSITE_ONLY;
  }
  return environment;
}

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(scriptDir, "..");

export function extractAssetPaths(html) {
  const assets = { css: [], js: [] };
  const seen = { css: new Set(), js: new Set() };
  const attributePattern = /(?:src|href)=["']([^"']+)["']/g;
  for (const match of html.matchAll(attributePattern)) {
    const value = match[1];
    if (!value?.startsWith("/_next/static/")) continue;
    const relativePath = value.slice("/_next/static/".length).split("?", 1)[0];
    if (!relativePath) continue;
    const kind = relativePath.endsWith(".css")
      ? "css"
      : relativePath.endsWith(".js")
        ? "js"
        : null;
    if (kind && !seen[kind].has(relativePath)) {
      seen[kind].add(relativePath);
      assets[kind].push(relativePath);
    }
  }
  return assets;
}

export function evaluateBudgets(measurements, budgets) {
  const failures = [];
  for (const [route, limits] of Object.entries(budgets)) {
    const actual = measurements[route];
    if (!actual) {
      failures.push(`${route}: route was not measured`);
      continue;
    }
    for (const kind of ["css", "js"]) {
      if (actual[kind] <= limits[kind]) continue;
      const overage = actual[kind] - limits[kind];
      failures.push(
        `${route} ${kind}: ${actual[kind]} bytes exceeds ${limits[kind]} bytes by ${overage} ${overage === 1 ? "byte" : "bytes"}`,
      );
    }
  }
  return failures;
}

// CI measures the build it already has and leaves the script budgets to
// `--check`. The stylesheet is one file for every page, so New chat's is the one
// each page waits for.
export function evaluateStylesheet(measurements, budgets) {
  return evaluateBudgets(measurements, {
    [NEW_CHAT_ROUTE]: { css: budgets[NEW_CHAT_ROUTE].css, js: Infinity },
  });
}

export function evaluateDictionary(measurements) {
  return Object.entries(measurements).flatMap(
    ([route, { chinese, markBuilt }]) => [
      ...chinese.map(
        (file) =>
          `${route}: English document links the Chinese dictionary in ${file}`,
      ),
      // Every build has the dictionary somewhere. Where it can't be found, a
      // page that links it would pass unseen.
      ...(markBuilt === false
        ? [
            `${route}: no built script holds the Chinese dictionary's mark, so this check can't see it`,
          ]
        : []),
    ],
  );
}

// The tracing client's own service address. next.config.js keeps the package out
// of browser bundles.
export function containsTracingClient(source) {
  return source.includes("api.smith.langchain.com");
}

export function evaluateTracingClient(measurements) {
  return Object.values(measurements).flatMap(({ tracingClient = [] }) =>
    tracingClient.map(
      (file) => `browser script ${file} holds the langsmith tracing client`,
    ),
  );
}

async function builtScriptsMatching(matches) {
  const directory = path.join(frontendDir, ".next", "static", "chunks");
  const found = [];
  for (const file of await readdir(directory, { recursive: true })) {
    if (
      file.endsWith(".js") &&
      matches(await readFile(path.join(directory, file), "utf8"))
    ) {
      found.push(file);
    }
  }
  return found;
}

export function formatMeasurementSummary(measurements) {
  const lines = ["Route asset summary"];
  for (const [route, measurement] of Object.entries(measurements)) {
    lines.push(
      `${route} [${measurement.buildMode}] JS ${measurement.js} B | CSS ${measurement.css} B | HTML ${measurement.html} B`,
    );
  }
  return lines.join("\n");
}

async function getFreePort() {
  return await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") {
        server.close();
        reject(new Error("Failed to allocate a local port"));
        return;
      }
      const { port } = address;
      server.close((error) => (error ? reject(error) : resolve(port)));
    });
  });
}

function run(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd: frontendDir,
      env: process.env,
      stdio: "inherit",
      ...options,
    });
    child.on("error", reject);
    child.on("exit", (code, signal) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} exited with ${code ?? signal}`));
    });
  });
}

async function waitForServer(baseUrl, child) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`Next.js server exited with ${child.exitCode}`);
    }
    try {
      const response = await fetch(baseUrl, { redirect: "manual" });
      if (response.status < 500) return;
    } catch {
      // The server is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("Timed out waiting for the Next.js production server");
}

export function containsChineseDictionary(source) {
  return /localName:\s*["']中文["']/.test(source);
}

async function measureRoute(baseUrl, route) {
  const response = await fetch(`${baseUrl}${route}`, { redirect: "manual" });
  if (!response.ok) {
    throw new Error(`${route} returned HTTP ${response.status}`);
  }
  const html = await response.text();
  const assets = extractAssetPaths(html);
  const totals = { css: 0, js: 0 };
  const chinese = [];
  for (const kind of ["css", "js"]) {
    for (const relativePath of assets[kind]) {
      const assetPath = path.join(frontendDir, ".next", "static", relativePath);
      totals[kind] += (await stat(assetPath)).size;
      if (
        route === NEW_CHAT_ROUTE &&
        kind === "js" &&
        containsChineseDictionary(await readFile(assetPath, "utf8"))
      ) {
        chinese.push(relativePath);
      }
    }
  }
  return {
    ...totals,
    assets,
    chinese,
    ...(route === NEW_CHAT_ROUTE
      ? {
          markBuilt:
            (await builtScriptsMatching(containsChineseDictionary)).length > 0,
          tracingClient: await builtScriptsMatching(containsTracingClient),
        }
      : {}),
    html: Buffer.byteLength(html),
  };
}

async function measureBuild(routes, staticWebsiteOnly) {
  const env = createBuildEnvironment(staticWebsiteOnly);
  await run("pnpm", ["exec", "next", "build"], { env });
  return measureServer(
    routes,
    env,
    staticWebsiteOnly ? "static-demo" : "normal",
  );
}

async function measureServer(routes, env, buildMode) {
  const port = await getFreePort();
  const server = spawn(
    "pnpm",
    [
      "exec",
      "next",
      "start",
      "--hostname",
      "127.0.0.1",
      "--port",
      String(port),
    ],
    {
      cwd: frontendDir,
      env,
      stdio: ["ignore", "inherit", "inherit"],
    },
  );

  try {
    const baseUrl = `http://127.0.0.1:${port}`;
    await waitForServer(baseUrl, server);
    const measurements = {};
    for (const route of routes) {
      measurements[route] = {
        ...(await measureRoute(baseUrl, route)),
        buildMode,
      };
    }
    return measurements;
  } finally {
    if (server.exitCode === null) {
      await new Promise((resolve) => {
        const forceStop = setTimeout(() => server.kill("SIGKILL"), 5_000);
        server.once("exit", () => {
          clearTimeout(forceStop);
          resolve();
        });
        server.kill("SIGTERM");
      });
    }
  }
}

async function measureSignedInNewChat() {
  const gatewayPort = await getFreePort();
  const gatewayUrl = `http://127.0.0.1:${gatewayPort}`;
  const gateway = spawn(
    process.execPath,
    ["tests/fixtures/product-gateway.mjs"],
    {
      cwd: frontendDir,
      env: { ...process.env, E2E_PRODUCT_GATEWAY_PORT: String(gatewayPort) },
      stdio: ["ignore", "inherit", "inherit"],
    },
  );
  try {
    await waitForServer(`${gatewayUrl}/api/v1/auth/product-identity`, gateway);
    return await measureServer(
      [NEW_CHAT_ROUTE],
      {
        ...createBuildEnvironment(false),
        DEER_FLOW_AUTH_DISABLED: "1",
        DEER_FLOW_INTERNAL_GATEWAY_BASE_URL: gatewayUrl,
      },
      "normal",
    );
  } finally {
    if (gateway.exitCode === null) gateway.kill("SIGTERM");
  }
}

async function measureBothBuilds() {
  return {
    ...(await measureBuild(["/login"], false)),
    ...(await measureSignedInNewChat()),
    ...(await measureBuild(
      ROUTES.filter((route) => route !== "/login" && route !== NEW_CHAT_ROUTE),
      true,
    )),
  };
}

async function main() {
  const check = process.argv.includes("--check");
  // Signed-in New chat alone, on the `next build` that is already there.
  const built = process.argv.includes("--built");
  const measurements = built
    ? await measureSignedInNewChat()
    : await measureBothBuilds();
  await writeFile(
    path.join(frontendDir, ".next", "performance-results.json"),
    `${JSON.stringify(measurements, null, 2)}\n`,
  );
  process.stdout.write(`${JSON.stringify(measurements, null, 2)}\n`);
  process.stdout.write(`${formatMeasurementSummary(measurements)}\n`);

  const failures = [
    ...evaluateDictionary(measurements),
    ...evaluateTracingClient(measurements),
  ];
  const budgets = JSON.parse(
    await readFile(path.join(frontendDir, "performance-budgets.json"), "utf8"),
  );
  if (!check && built) {
    failures.push(...evaluateStylesheet(measurements, budgets));
  }
  if (check) {
    const expected = built
      ? { [NEW_CHAT_ROUTE]: budgets[NEW_CHAT_ROUTE] }
      : budgets;
    failures.push(...evaluateBudgets(measurements, expected));
  }
  if (failures.length > 0) {
    throw new Error(`Route asset check failed:\n${failures.join("\n")}`);
  }
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  main().catch((error) => {
    process.stderr.write(
      `${error instanceof Error ? error.stack : String(error)}\n`,
    );
    process.exitCode = 1;
  });
}
