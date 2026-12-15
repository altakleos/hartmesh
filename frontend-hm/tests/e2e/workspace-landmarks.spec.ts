import { expect, test } from "@playwright/test";
import axe from "axe-core";

import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
import { setupSynthList } from "./utils/synth-list";

test.use({ reducedMotion: "reduce" });
const publication = "1".repeat(32);
const paths = [
  "agents",
  "agents/new",
  "agents/test-agent/chats/new",
  "attention",
  "chats",
  "chats/new",
  "chats/" + MOCK_THREAD_ID,
  "files",
  "files/conversations/" + publication,
  "instances",
  "scheduled-tasks",
  "spaces",
  "synths",
  "synths/new",
  "synths/company",
  "extensions/example.workspace/details",
];

for (const path of paths) {
  test("landmarks for " + path, { tag: "@phone" }, async ({ page }) => {
    const synth = path === "instances" || path.startsWith("synths");
    let destination = "/workspace/" + path;
    if (synth) {
      const { id } = await setupSynthList(page, "ready", "admin");
      if (path === "instances") destination += "?instance=" + id;
    } else
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Monday memo",
            updated_at: "2026-10-02T10:00:00Z",
            messages: [
              { type: "human", id: "ask", content: "Write a memo." },
              { type: "ai", id: "memo", content: "The office opens at nine." },
            ],
          },
        ],
        agents: [{ name: "test-agent" }],
      });
    if (path.startsWith("files/conversations/")) {
      await page.route("**/api/features", (r) =>
        r.fulfill({
          json: { shared_conversations: { version: 1, operations: ["read"] } },
        }),
      );
      await page.route("**/api/shared-conversations/" + publication, (r) =>
        r.fulfill({
          json: {
            publication_id: publication,
            title: "Weekly summary",
            publisher: "Lee",
            published_at: "2026-10-01T04:00:00Z",
            with: { kind: "employee", id: "employee", name: "Maya" },
            answerer: { kind: "assistant" },
            messages: [
              { type: "human", content: "What changed?" },
              { type: "ai", content: "The weekly numbers are ready." },
            ],
            files: [],
            transcript: { path: "weekly.md", available: false },
            can_remove: false,
          },
        }),
      );
    }
    await page.goto(destination);
    const content = page.locator("#workspace-content");
    await expect(content).toBeVisible();
    await expect(content).not.toBeEmpty();
    if (path.startsWith("files/conversations/"))
      await expect(content).toContainText("Weekly summary");
    await expect(
      page.locator("h1:visible:not(#workspace-content *)"),
    ).toHaveCount(0);
    await page.evaluate(async () => {
      await document.fonts.ready;
      const start = performance.now();
      for (let i = 0; i < 15 || performance.now() - start < 250; i++)
        await new Promise(requestAnimationFrame);
    });
    await page.addScriptTag({ content: axe.source });
    const result = await page.evaluate(async () => {
      const scanner = (window as unknown as { axe: typeof axe }).axe;
      const report = await scanner.run(document, {
        runOnly: [
          "landmark-no-duplicate-main",
          "landmark-main-is-top-level",
          "landmark-unique",
          "region",
        ],
      });
      return report.violations.map((v) => [v.id, v.nodes.map((n) => n.target)]);
    });
    expect(result).toEqual([]);
    const main = page.getByRole("main");
    await expect(main).toHaveCount(1);
    await expect(main).toHaveAttribute("id", "workspace-content");
    await expect(main).not.toHaveText("");
    if (path === "synths/new" || path.startsWith("files/conversations/")) {
      // The heading receives initial focus on these pages. Start sequential
      // navigation at the document boundary without focusing the skip link.
      await expect(
        page.getByRole("heading", {
          name: path === "synths/new" ? "New synth" : "Weekly summary",
          exact: true,
        }),
      ).toBeFocused();
      await page.evaluate(() => {
        const start = document.createElement("span");
        start.tabIndex = -1;
        document.body.prepend(start);
        start.focus({ preventScroll: true });
        start.remove();
      });
    }
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", {
      name: path.includes("chats/")
        ? "Skip to the message box"
        : "Skip to the content",
      exact: true,
    });
    await expect(skip).toBeFocused();
    await page.keyboard.press("Enter");
    await expect
      .poll(() =>
        content.evaluate((node) => node.contains(document.activeElement)),
      )
      .toBe(true);
  });
}
test(
  "settings uses a dialog without another main",
  { tag: "@phone" },
  async ({ page }) => {
    mockLangGraphAPI(page);
    await page.goto("/workspace/chats/new?settings=appearance");
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    await expect(dialog.locator("main, [role=main]")).toHaveCount(0);
    await expect(page.locator("main, [role=main]")).toHaveCount(1);
  },
);
