import { expect, test, type Page } from "@playwright/test";
import axe from "axe-core";

import {
  MOCK_THREAD_ID,
  mockLangGraphAPI,
  type MockThread,
} from "./utils/mock-api";

test.use({ reducedMotion: "reduce" });

const longSynth =
  "Quarterly delivery checklist and stock coordination reviewer";
const longPerson =
  "Marina Alexandra Cassandra Elise Whitaker Chesterfield-Smith";
const synths = [
  {
    title: "Check the loading list",
    name: "Dispatch assistant",
    requester: "default",
  },
  {
    title: "Tuesday shipping windows for the next four busy weeks",
    name: "Calendar assistant",
    requester: "default",
  },
  {
    title: "Orders waiting for a count",
    name: "Orders assistant",
    requester: "named-owner",
  },
  {
    title: "Warehouse staffing and outstanding stock adjustments",
    name: "Warehouse assistant",
    requester: "email-owner",
  },
  { title: "Move the spare pallets", name: longSynth, requester: "default" },
  {
    title: "Supplier notes from today",
    name: "Supplier assistant",
    requester: "default",
  },
];
const rows: MockThread[] = synths.map(({ title, name, requester }, index) => ({
  thread_id: index === 0 ? MOCK_THREAD_ID : `recent-synth-${index}`,
  title,
  metadata:
    index === 1
      ? { deerflow_pinned: true }
      : index === 5
        ? { channel_source: { type: "im_channel", provider: "telegram" } }
        : {},
  agent_instance: {
    id: String(index + 1).repeat(32),
    name,
    status: "active",
    requester_id: requester,
  },
}));
const ordinary = {
  thread_id: "ordinary-note",
  title: "Ordinary planning notes",
};

async function openRecentChats(page: Page, width: number, theme = "light") {
  await page.setViewportSize({ width, height: width === 360 ? 640 : 800 });
  await page.addInitScript(
    (value) => localStorage.setItem("theme", value),
    theme,
  );
  mockLangGraphAPI(page, { threads: [...rows, ordinary] });
  await page.route("**/api/v1/auth/users?**", (route) =>
    route.fulfill({
      json: {
        users: [
          {
            id: "named-owner",
            name: longPerson,
            email: "person@example.com",
            active: true,
          },
          {
            id: "email-owner",
            name: null,
            email: "staffing.coordinator@example.com",
            active: true,
          },
        ],
      },
    }),
  );
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const list = page.getByRole("list", { name: "Recent chats" });
  if (width === 360) {
    await page.getByRole("button", { name: "Open the menu" }).click();
  }
  await expect(list).toBeVisible();
  await expect(list.getByRole("link")).toHaveCount(7);
  return list;
}

function secondaryText(synth: (typeof synths)[number]) {
  if (synth.requester === "named-owner")
    return `${synth.name} · with ${longPerson}`;
  if (synth.requester === "email-owner")
    return `${synth.name} · with staffing.coordinator@example.com`;
  return synth.name;
}

for (const width of [360, 1280]) {
  test(
    `recent synth chats give titles their own line at ${width}px`,
    { tag: width === 360 ? "@phone" : [] },
    async ({ page }) => {
      const list = await openRecentChats(page, width);
      for (const [index, synth] of synths.entries()) {
        const link = list.getByRole("link", {
          name: new RegExp(`^${synth.title}, with `),
        });
        const title = link.getByText(synth.title, { exact: true });
        const subtitle = link.getByText(secondaryText(synth), { exact: true });
        await expect(title).toBeVisible();
        await expect(subtitle).toBeVisible();
        const row = link.locator("..");
        await expect(row.getByRole("link")).toHaveCount(1);
        const titleBox = (await title.boundingBox())!;
        const subtitleBox = (await subtitle.boundingBox())!;
        expect(titleBox.y + titleBox.height).toBeLessThanOrEqual(
          subtitleBox.y + 1,
        );
        expect(titleBox.width).toBeGreaterThan(100);
        const lineHeight = await title.evaluate((node) =>
          parseFloat(getComputedStyle(node).lineHeight),
        );
        expect(titleBox.height).toBeLessThanOrEqual(2 * lineHeight + 1);
        await expect(title).toHaveCSS("-webkit-line-clamp", "2");
        if (index === 1) {
          const pin = link.locator(".lucide-pin");
          const pinBox = (await pin.boundingBox())!;
          expect(pinBox.x + pinBox.width).toBeLessThan(titleBox.x);
        } else {
          expect(Math.abs(titleBox.x - subtitleBox.x)).toBeLessThan(1);
        }
        if (index === 5) {
          const mark = link.getByTitle("Telegram channel");
          const markBox = (await mark.boundingBox())!;
          expect(markBox.x).toBeGreaterThan(titleBox.x + titleBox.width);
          expect(markBox.y).toBeGreaterThanOrEqual(titleBox.y);
          expect(markBox.y + markBox.height).toBeLessThan(
            titleBox.y + lineHeight,
          );
        } else {
          expect(titleBox.x + titleBox.width).toBeCloseTo(
            subtitleBox.x + subtitleBox.width,
            0,
          );
        }
        if (synth.name === longSynth || synth.requester === "named-owner") {
          await expect(subtitle).toHaveCSS("text-overflow", "ellipsis");
          await expect(subtitle).toHaveCSS("white-space", "nowrap");
          expect(
            await subtitle.evaluate(
              (node) => node.scrollWidth > node.clientWidth,
            ),
          ).toBe(true);
        }
        if (width === 360) {
          expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        } else {
          const more = row.getByRole("button", { name: "More" });
          await link.hover();
          await expect(more).toHaveCSS("opacity", "1");
          expect((await more.boundingBox())!.x).toBeGreaterThanOrEqual(
            titleBox.x + titleBox.width - 1,
          );
          await page.mouse.move(width - 10, 10);
          await link.press("Tab");
          await expect(more).toBeFocused();
          await expect(more).toHaveCSS("opacity", "1");
        }
      }
    },
  );
}

for (const theme of ["light", "dark"]) {
  test(
    `recent chats pass the contrast audit in ${theme}`,
    { tag: "@phone" },
    async ({ page }, testInfo) => {
      const list = await openRecentChats(
        page,
        testInfo.project.name.endsWith("phone") ? 360 : 1280,
        theme,
      );
      const current = list.getByRole("link", {
        name: "Check the loading list, with Dispatch assistant",
      });
      await expect(current).toHaveAttribute("aria-current", "page");
      await expect(page.locator("html")).toHaveClass(
        new RegExp(`\\b${theme}\\b`),
      );
      await page.addScriptTag({ content: axe.source });
      const violations = await list.evaluate(async (node) => {
        const scanner = (window as unknown as { axe: typeof axe }).axe;
        const { violations } = await scanner.run(node, {
          runOnly: ["color-contrast"],
        });
        return violations;
      });
      expect(violations).toEqual([]);
    },
  );
}

for (const width of [360, 1280]) {
  test(
    `a chat's title gives way to its channel's name at ${width}px`,
    { tag: width === 360 ? "@phone" : [] },
    async ({ page }) => {
      await page.setViewportSize({ width, height: width === 360 ? 640 : 800 });
      const title = "Delivery windows agreed with the northern warehouse";
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title,
            metadata: {
              channel_source: { type: "im_channel", provider: "telegram" },
            },
          },
        ],
      });
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      if (width === 360)
        await page.getByRole("button", { name: "Open the menu" }).click();
      const row = page
        .getByRole("list", { name: "Recent chats" })
        .getByRole("link");
      const name = row.getByText("Telegram", { exact: true });
      await expect(name).toBeVisible();
      expect(
        await name.evaluate((node) => node.scrollWidth - node.clientWidth),
      ).toBe(0);
      const box = (await name.boundingBox())!;
      const link = (await row.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(link.x + link.width);
      const words = (await row.getByText(title).boundingBox())!;
      expect(words.x + words.width).toBeLessThanOrEqual(box.x);
    },
  );
}
