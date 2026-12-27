import { describe, expect, it } from "@rstest/core";

import {
  containsChineseDictionary,
  createBuildEnvironment,
  evaluateBudgets,
  evaluateDictionary,
  evaluateStylesheet,
  extractAssetPaths,
  formatMeasurementSummary,
  ROUTES,
} from "../../../scripts/measure-route-assets.mjs";

describe("route asset measurement", () => {
  it("covers every approved representative route", () => {
    expect(ROUTES).toContain("/login");
    expect(ROUTES).toContain("/workspace/chats/new");
  });

  it("detects the compiled Chinese dictionary in linked scripts", () => {
    expect(containsChineseDictionary('const locale={localName:"中文"}')).toBe(
      true,
    );
    expect(
      containsChineseDictionary('const locale={localName:"English"}'),
    ).toBe(false);
  });

  it("removes an inherited static-mode flag from the normal build", () => {
    expect(
      createBuildEnvironment(false, {
        KEEP_ME: "yes",
        NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "true",
      }),
    ).toEqual({ KEEP_ME: "yes" });
    expect(createBuildEnvironment(true, {})).toEqual({
      NEXT_PUBLIC_STATIC_WEBSITE_ONLY: "true",
    });
  });

  it("extracts unique Next.js scripts and styles", () => {
    const html = `
      <link rel="stylesheet" href="/_next/static/css/app.css?dpl=1">
      <script src="/_next/static/chunks/app.js"></script>
      <script src="/_next/static/chunks/app.js"></script>
      <script src="https://cdn.example.com/external.js"></script>
    `;

    expect(extractAssetPaths(html)).toEqual({
      css: ["css/app.css"],
      js: ["chunks/app.js"],
    });
  });

  it("reports every route budget overage with exact values", () => {
    const result = evaluateBudgets(
      {
        "/": { css: 101, js: 200 },
        "/en/docs": { css: 50, js: 301 },
      },
      {
        "/": { css: 100, js: 200 },
        "/en/docs": { css: 50, js: 300 },
      },
    );

    expect(result).toEqual([
      "/ css: 101 bytes exceeds 100 bytes by 1 byte",
      "/en/docs js: 301 bytes exceeds 300 bytes by 1 byte",
    ]);
  });

  it("holds New chat's stylesheet to its budget and leaves its scripts", () => {
    const budgets = { "/workspace/chats/new": { css: 100, js: 200 } };

    expect(
      evaluateStylesheet(
        { "/workspace/chats/new": { css: 101, js: 999 } },
        budgets,
      ),
    ).toEqual([
      "/workspace/chats/new css: 101 bytes exceeds 100 bytes by 1 byte",
    ]);
  });

  it("names every English New chat script with the Chinese dictionary", () => {
    expect(
      evaluateDictionary({
        "/workspace/chats/new": { chinese: ["chunks/a.js", "chunks/b.js"] },
        "/workspace/chats": { chinese: [] },
      }),
    ).toEqual([
      "/workspace/chats/new: English document links the Chinese dictionary in chunks/a.js",
      "/workspace/chats/new: English document links the Chinese dictionary in chunks/b.js",
    ]);
  });

  it("fails when no built script holds the dictionary's mark", () => {
    expect(
      evaluateDictionary({
        "/workspace/chats/new": { chinese: [], markBuilt: false },
      }),
    ).toEqual([
      "/workspace/chats/new: no built script holds the Chinese dictionary's mark, so this check can't see it",
    ]);
  });

  it("formats a stable human-readable route summary", () => {
    expect(
      formatMeasurementSummary({
        "/": { css: 12, js: 345, html: 67, buildMode: "static-demo" },
      }),
    ).toBe(
      "Route asset summary\n/ [static-demo] JS 345 B | CSS 12 B | HTML 67 B",
    );
  });
});
