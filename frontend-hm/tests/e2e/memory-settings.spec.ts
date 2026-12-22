import { expect, test, type Page } from "@playwright/test";

import type { MemoryFact, UserMemory } from "../../src/core/memory/types";

import { mockLangGraphAPI } from "./utils/mock-api";
import {
  openSettingsFromMenu,
  openSettingsSection,
  threeSizes,
} from "./utils/settings-menu";

const route = "/workspace/chats/new?settings=memory";
const source = "workshop-handover-2026";
const privateSource = "b1234567-0000-4000-8000-0123456789ab";
const blank = { summary: "", updatedAt: "" };
const memory: UserMemory = {
  version: "1",
  lastUpdated: "2026-12-06",
  user: {
    workContext: { ...blank, summary: "Coordinates weekly support handovers." },
    personalContext: blank,
    topOfMind: blank,
  },
  history: {
    recentMonths: blank,
    earlierContext: blank,
    longTermBackground: blank,
  },
  facts: [
    {
      id: "first",
      content: "Likes concise handover notes.",
      category: "preference",
      confidence: 0.72,
      createdAt: "2026-12-03T16:00:00Z",
      source,
    },
    {
      id: "second",
      content: "Keeps the checklist current.",
      category: "context",
      confidence: 0.9,
      createdAt: "2026-11-20T16:00:00Z",
      source: "manual",
    },
    {
      id: "third",
      content: "Checks the service calendar.",
      category: "context",
      confidence: 0.8,
      createdAt: "2026-11-19T16:00:00Z",
      source: privateSource,
    },
  ],
};

async function mockMemory(page: Page, initial = memory) {
  mockLangGraphAPI(page, {
    threads: [{ thread_id: source, title: "Weekly handover" }],
  });
  const state = { memory: structuredClone(initial), writes: [] as unknown[] };
  await page.route(
    /\/api\/memory(?:$|\/facts(?:\/[^/?]+)?$)/,
    async (route) => {
      const request = route.request();
      const method = request.method();
      const path = new URL(request.url()).pathname;
      const body = request.postDataJSON() as Record<string, unknown> | null;
      if (method !== "GET") state.writes.push({ method, path, body });
      if (method === "PATCH") {
        state.memory.facts = state.memory.facts.map((fact) =>
          path.endsWith("/" + fact.id) ? { ...fact, ...body } : fact,
        );
      } else if (method === "POST") {
        state.memory.facts.unshift({
          ...memory.facts[1],
          ...body,
          id: "new",
        } as MemoryFact);
      } else if (method === "DELETE") {
        if (path.endsWith("/memory")) {
          state.memory = {
            ...memory,
            facts: [],
            user: {
              workContext: blank,
              personalContext: blank,
              topOfMind: blank,
            },
          };
        } else {
          state.memory.facts = state.memory.facts.filter(
            (fact) => !path.endsWith("/" + fact.id),
          );
        }
      }
      await route.fulfill({ json: state.memory });
    },
  );
  return state;
}

test(
  "edits and adds a fact, with validation, the same fields and focus on the saved row",
  { tag: "@phone" },
  async ({ page }) => {
    const state = await mockMemory(page);
    await page.goto(route);
    await page
      .getByRole("button", { name: /Likes concise handover notes/ })
      .click();
    const dialog = page.getByRole("dialog", { name: "A fact about you" });
    await expect(
      dialog.getByText(memory.facts[0]!.content, { exact: true }),
    ).toBeVisible();
    await expect(
      dialog.getByRole("link", { name: "Open the conversation" }),
    ).toHaveAttribute("href", `/workspace/chats/${source}`);
    await dialog.getByRole("button", { name: "Change" }).click();
    const form = page.getByRole("dialog", { name: "Change this fact" });
    const field = form.getByLabel("What HartMesh should remember");
    await expect(field).toBeFocused();
    await expect(field).toHaveValue(memory.facts[0]!.content);
    await field.fill("");
    await form.getByRole("button", { name: "Save", exact: true }).click();
    await expect(
      form.getByText("Write what HartMesh should remember."),
    ).toBeVisible();
    await expect(field).toBeFocused();
    expect(state.writes).toEqual([]);

    await field.fill("Include dates in the handover notes.");
    await form.getByRole("button", { name: "Save", exact: true }).click();
    await expect(form).toHaveCount(0);
    await expect(page.getByText("Saved.", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Include dates in the handover notes/ }),
    ).toBeFocused();
    expect(state.writes).toEqual([
      {
        method: "PATCH",
        path: "/api/memory/facts/first",
        body: {
          content: "Include dates in the handover notes.",
          category: "preference",
          confidence: 0.72,
        },
      },
    ]);

    await page.getByRole("button", { name: "Add a fact", exact: true }).click();
    const adding = page.getByRole("dialog", { name: "Add a fact" });
    await adding
      .getByLabel("What HartMesh should remember")
      .fill("Group afternoon calls.");
    await adding.getByRole("button", { name: "Add", exact: true }).click();
    await expect(adding).toHaveCount(0);
    const row = page.getByRole("button", { name: /Group afternoon calls/ });
    await expect(row).toBeFocused();
    await expect(row).toContainText("Added by you");
    await expect(
      page
        .getByRole("region", { name: "Memory" })
        .getByRole("list")
        .getByRole("listitem")
        .first(),
    ).toContainText("Group afternoon calls.");
    await expect(page.getByText("Added.", { exact: true })).toBeVisible();
    expect(state.writes.at(-1)).toEqual({
      method: "POST",
      path: "/api/memory/facts",
      body: {
        content: "Group afternoon calls.",
        category: "context",
        confidence: 0.8,
      },
    });
  },
);

test(
  "deletes after a confirmation, then forgets everything and restores focus",
  { tag: "@phone" },
  async ({ page }) => {
    const state = await mockMemory(page);
    await page.goto(route);
    await page
      .getByRole("button", { name: /Likes concise handover notes/ })
      .click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    const question = page.getByRole("alertdialog");
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await expect(
      question.getByText(memory.facts[0]!.content, { exact: true }),
    ).toBeVisible();
    expect(state.writes).toEqual([]);
    await question.getByRole("button", { name: "Delete fact" }).click();
    await expect(question).toHaveCount(0);
    await expect(
      page.getByRole("dialog", { name: "A fact about you" }),
    ).toHaveCount(0);
    await expect(page.getByText("Deleted.", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("button", { name: /Keeps the checklist current/ }),
    ).toBeFocused();

    await page
      .getByRole("button", { name: "Forget everything", exact: true })
      .click();
    await expect(
      question.getByRole("button", { name: "Cancel" }),
    ).toBeFocused();
    await expect(
      question.getByText(/removes the summary and 2 facts/),
    ).toBeVisible();
    await question
      .getByRole("button", { name: "Forget everything", exact: true })
      .click();
    await expect(
      page.getByText("Everything is forgotten.", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Add a fact", exact: true }),
    ).toBeFocused();
    await expect(
      page.getByRole("heading", { name: "Facts", exact: true }),
    ).toHaveCount(0);
    expect(state.writes).toEqual([
      { method: "DELETE", path: "/api/memory/facts/first", body: null },
      { method: "DELETE", path: "/api/memory", body: null },
    ]);
  },
);

test(
  "links only readable source conversations and closes one sheet with Back",
  { tag: "@phone" },
  async ({ page }) => {
    await mockMemory(page);
    await page.goto(route);
    const fact = (name: RegExp) => page.getByRole("button", { name });
    await fact(/Checks the service calendar/).click();
    const dialog = page.getByRole("dialog", { name: "A fact about you" });
    await expect(dialog.getByText(/From a conversation on/)).toBeVisible();
    await expect(
      dialog.getByRole("link", { name: "Open the conversation" }),
    ).toHaveCount(0);
    await page.goBack();
    await expect(dialog).toHaveCount(0);
    await fact(/Keeps the checklist current/).click();
    await expect(dialog.getByText(/Added by you on/)).toBeVisible();
    await expect(
      dialog.getByRole("link", { name: "Open the conversation" }),
    ).toHaveCount(0);
    await dialog.getByRole("button", { name: "Delete", exact: true }).click();
    const confirmation = page.getByRole("alertdialog");
    await expect(confirmation).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(confirmation.locator(":focus")).toHaveCount(1);
    await page.goBack();
    await expect(confirmation).toHaveCount(0);
    await expect(dialog).toBeVisible();
    await page.goBack();
    await expect(dialog).toHaveCount(0);
    await fact(/Likes concise handover/).click();
    await dialog.getByRole("link", { name: "Open the conversation" }).click();
    await expect(page).toHaveURL(new RegExp(`/workspace/chats/${source}$`));
  },
);

for (const fact of [
  { text: "Likes concise handover notes.", action: "Open the conversation" },
  { text: "Keeps the checklist current.", action: "Change" },
]) {
  test(`opening a fact focuses ${fact.action} and returns to its row @phone`, async ({
    page,
    isMobile,
  }) => {
    await mockMemory(page);
    if (!isMobile) await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(route);
    const row = page.getByRole("button", { name: fact.text });
    await row.evaluate((button: HTMLElement) =>
      button.focus({ preventScroll: true }),
    );
    await expect(row).toBeFocused();
    await page.keyboard.press("Enter");
    const sheet = page.getByRole("dialog", { name: "A fact about you" });
    const action = sheet.getByRole(
      fact.action === "Change" ? "button" : "link",
      { name: fact.action, exact: true },
    );
    await expect(action).toBeFocused();
    await expect(action).toHaveCSS("outline-width", "2px");
    const controls = sheet.locator("a[href], button");
    await expect(controls).toHaveText(
      fact.action === "Change"
        ? ["Delete", "Change", "Close"]
        : ["Open the conversation", "Delete", "Change", "Close"],
    );
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(row).toBeFocused();
  });
}

for (const key of ["Tab", "Space"]) {
  test(`a delayed conversation link respects ${key} from Change @phone`, async ({
    page,
  }) => {
    await mockMemory(page);
    let finishLookup!: () => void;
    const lookup = new Promise<void>((resolve) => {
      finishLookup = resolve;
    });
    const sourcePath = `/threads/${source}`;
    await page.route(`**${sourcePath}`, async (sourceRoute) => {
      await lookup;
      await sourceRoute.fallback();
    });
    try {
      await page.goto(route);
      const row = page.getByRole("button", {
        name: "Likes concise handover notes.",
      });
      await row.evaluate((button: HTMLElement) =>
        button.focus({ preventScroll: true }),
      );
      await expect(row).toBeFocused();
      const requested = page.waitForRequest((request) =>
        new URL(request.url()).pathname.endsWith(sourcePath),
      );
      await page.keyboard.press("Enter");
      await requested;
      const sheet = page.getByRole("dialog", { name: "A fact about you" });
      const change = sheet.getByRole("button", { name: "Change", exact: true });
      const close = sheet.getByRole("button", { name: "Close", exact: true });
      await expect(change).toBeFocused();
      if (key === "Tab") await page.keyboard.press(key);
      else await page.keyboard.down(key);
      finishLookup();
      await expect(
        sheet.getByRole("link", { name: "Open the conversation" }),
      ).toBeVisible();
      const destination = key === "Tab" ? close : change;
      await expect(destination).toBeFocused();
      expect(
        await destination.evaluate(async (button) => {
          for (let frame = 0; frame < 15; frame += 1) {
            await new Promise(requestAnimationFrame);
            if (document.activeElement !== button) return false;
          }
          return true;
        }),
      ).toBe(true);
      if (key === "Space") {
        await page.keyboard.up(key);
        await expect(
          page.getByRole("dialog", { name: "Change this fact" }),
        ).toBeVisible();
      }
    } finally {
      finishLookup();
    }
  });
}

test(
  "long fact text wraps in the sheet and clamps in the list",
  { tag: "@phone" },
  async ({ page }) => {
    const content = "A".repeat(80) + " handover ".repeat(52);
    await mockMemory(page, {
      ...memory,
      facts: [{ ...memory.facts[0]!, content }],
    });
    for (const width of [320, 360, 375, 768, 1280]) {
      await page.setViewportSize({ width, height: 640 });
      for (const theme of ["light", "dark"] as const) {
        await page.addInitScript(
          (theme) => localStorage.setItem("theme", theme),
          theme,
        );
        await page.goto(route);
        const row = page.getByRole("button", {
          name: new RegExp(content.slice(0, 20)),
        });
        await expect(row).toBeVisible();
        const measure = await row
          .locator(".line-clamp-2")
          .evaluate((element) => ({
            height: element.getBoundingClientRect().height,
            lineHeight: Number.parseFloat(getComputedStyle(element).lineHeight),
          }));
        expect(measure.height).toBeLessThanOrEqual(measure.lineHeight * 2 + 1);
        await expect(row).toHaveCSS("width", /px/);
        await row.click();
        const dialog = page.getByRole("dialog", { name: "A fact about you" });
        await expect(dialog).toContainText(content.trim());
        const size = await dialog.evaluate((node) => ({
          height: node.getBoundingClientRect().height,
          width: node.clientWidth,
          scrollWidth: node.scrollWidth,
          targets: Array.from(
            node.querySelectorAll("button"),
            (button) => button.getBoundingClientRect().height,
          ),
          minimum: matchMedia("(width < 768px), (pointer: coarse)").matches
            ? 44
            : 36,
        }));
        expect(size.height).toBeLessThanOrEqual(616);
        expect(size.scrollWidth).toBeLessThanOrEqual(size.width + 1);
        expect(
          size.targets.every((height) => height >= size.minimum - 0.01),
          JSON.stringify(size),
        ).toBe(true);
      }
    }
  },
);

for (const [width, height] of threeSizes) {
  const phone = width < 768;

  test(`a fact's conversation opens from Settings at ${width}px${phone ? " @phone" : ""}`, async ({
    page,
    isMobile,
  }) => {
    test.skip(phone !== !!isMobile, "A phone size runs on the phones");
    await page.setViewportSize({ width, height });
    await mockMemory(page);
    await page.goto("/workspace/files");
    await openSettingsFromMenu(page);
    await openSettingsSection(page, "Memory");
    await page
      .getByRole("button", { name: /Likes concise handover notes/ })
      .click();
    await page.getByRole("link", { name: "Open the conversation" }).click();
    await expect(page).toHaveURL(new RegExp(`/workspace/chats/${source}$`));
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
}
