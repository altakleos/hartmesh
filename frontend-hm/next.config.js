import { fileURLToPath } from "node:url";

/**
 * Run `build` or `dev` with `SKIP_ENV_VALIDATION` to skip env validation. This is especially useful
 * for Docker builds.
 */
import "./src/env.js";
import { getAllowedDevOrigins } from "./src/dev-origins.js";

function getInternalServiceURL(envKey, fallbackURL) {
  const configured = process.env[envKey]?.trim();
  return configured && configured.length > 0
    ? configured.replace(/\/+$/, "")
    : fallbackURL;
}

/** @type {import("next").NextConfig} */
const config = {
  // `next dev` would otherwise write its own block into AGENTS.md when a coding
  // agent runs it, which leaves the tree changed and uses the guide's budget.
  agentRules: false,
  distDir: process.env.NEXT_DIST_DIR || ".next",
  typescript: {
    tsconfigPath: process.env.NEXT_TSCONFIG_PATH || "tsconfig.build.json",
  },
  output:
    process.env.NEXT_CONFIG_BUILD_OUTPUT === "standalone"
      ? "standalone"
      : undefined,
  // Fewer script requests keep New chat interactive on high-latency links.
  experimental: { turbopackChunking: { minChunkSize: 60_000 } },
  turbopack: {
    root: fileURLToPath(new URL(".", import.meta.url)),
    // The browser never traces. Server bundles keep the real package.
    resolveAlias: Object.fromEntries(
      [
        "langsmith",
        "langsmith/run_trees",
        "langsmith/singletons/traceable",
      ].map((specifier) => [
        specifier,
        { browser: "./src/core/langsmith-stub.js" },
      ]),
    ),
  },
  devIndicators: false,
  // The product renders no next/image, so the Image Optimization API serves
  // nothing it needs. Keep it off: /_next/image is reachable without signing
  // in, and it is where Next.js's remote-code-execution and SSRF advisories
  // live.
  images: { unoptimized: true },
  allowedDevOrigins: getAllowedDevOrigins(),
  async headers() {
    // No other site may show a page in a frame. Said here and in no proxy, so
    // that every way of running the product has it and none says it twice. What
    // the Gateway answers under /api passes with the Gateway's own headers.
    //
    // /start is opened by whoever brings a secret along. It passes no address
    // on, search engines leave it out, and not even this origin can show it in
    // a frame and cover the line that says whose account it is about. It comes
    // last: for a header set twice, Next.js sends the later value only.
    return [
      {
        source: "/((?!api/).*)",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'self'" },
          { key: "X-Frame-Options", value: "SAMEORIGIN" },
        ],
      },
      {
        source: "/start",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
        ],
      },
    ];
  },
  async rewrites() {
    const rewrites = [];
    const gatewayURL = getInternalServiceURL(
      "DEER_FLOW_INTERNAL_GATEWAY_BASE_URL",
      "http://127.0.0.1:8001",
    );

    if (!process.env.NEXT_PUBLIC_LANGGRAPH_BASE_URL) {
      rewrites.push({
        source: "/api/langgraph",
        destination: `${gatewayURL}/api`,
      });
      rewrites.push({
        source: "/api/langgraph/:path*",
        destination: `${gatewayURL}/api/:path*`,
      });
    }

    if (!process.env.NEXT_PUBLIC_BACKEND_BASE_URL) {
      rewrites.push({
        source: "/api/agents",
        destination: `${gatewayURL}/api/agents`,
      });
      rewrites.push({
        source: "/api/agents/:path*",
        destination: `${gatewayURL}/api/agents/:path*`,
      });
      rewrites.push({
        source: "/api/skills",
        destination: `${gatewayURL}/api/skills`,
      });
      rewrites.push({
        source: "/api/skills/:path*",
        destination: `${gatewayURL}/api/skills/:path*`,
      });

      // Catch-all for remaining gateway API routes (models, threads, memory,
      // mcp, artifacts, uploads, suggestions, runs, etc.) that don't have
      // their own NEXT_PUBLIC_* env var toggle.
      //
      // NOTE: this must come AFTER the /api/langgraph rewrite above so that
      // LangGraph-compatible routes keep their public prefix while Gateway
      // receives its native /api/* paths.
      rewrites.push({
        source: "/api/:path*",
        destination: `${gatewayURL}/api/:path*`,
      });
    }

    return rewrites;
  },
};

export default config;
