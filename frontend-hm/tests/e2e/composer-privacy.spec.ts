import { expect, test, type Page } from "@playwright/test";

import {
  agent,
  COLLEAGUE,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { mockLangGraphAPI } from "./utils/mock-api";

const name = "Quote follow-up";
const ordinaryThread = "00000000-0000-0000-0000-000000004280";
const history = Array.from({ length: 24 }, (_, index) => ({
  type: index % 2 === 0 ? "human" : "ai",
  id: `message-${index}`,
  content: `Message ${index}. ${"The draft includes the latest measurements and installation notes. ".repeat(8)}`,
}));

function composer(page: Page) {
  return page
    .locator("form")
    .filter({ has: page.getByRole("button", { name: "Send", exact: true }) });
}

async function lowerViewport(page: Page) {
  await expect(composer(page)).toBeVisible();
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const box = (await composer(page).boundingBox())!;
  const viewport = page.viewportSize()!;
  const y = Math.ceil(box.y + box.height);
  return {
    x: Math.ceil(box.x),
    y,
    width: Math.floor(box.width),
    height: viewport.height - y,
  };
}

for (const width of [360, 768, 1280]) {
  test.describe(`composer at ${width}px`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: width === 360,
      colorScheme: "light",
      reducedMotion: "reduce",
    });

    for (const [sharing, start] of [
      ["private", false],
      ["shared", false],
      ["shared", true],
    ] as const) {
      test(
        `${sharing} synth privacy text is unobstructed${start ? " and names who may hear it" : ""}`,
        { tag: width === 360 ? "@phone" : [] },
        async ({ page }, testInfo) => {
          const state = await setupAgents(page, {
            instance: agent({
              name,
              sharing,
              ...(sharing === "private" ? { memory_enabled: false } : {}),
            }),
            messages: history,
          });
          state.people = [COLLEAGUE.id];
          if (start) state.feature.synth_start = true;
          await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
          const privacy = page.getByText(
            sharing === "private"
              ? `Only you can use ${name}. It can never be shared.`
              : start
                ? `${COLLEAGUE.name} can't open this conversation, but ${name} may tell ${COLLEAGUE.name.split(" ")[0]} things you say here.`
                : `Only the people in this conversation can read it. ${name} remembers what it learns here and may use it with anyone it is shared with, now or later.`,
            { exact: true },
          );
          await expect(privacy).toBeVisible();
          const clip = await lowerViewport(page);
          await page.screenshot({
            path: testInfo.outputPath("privacy.png"),
            clip,
            animations: "disabled",
          });
          const points = await privacy.evaluate((paragraph) => {
            const range = document.createRange();
            range.selectNodeContents(paragraph);
            return [...range.getClientRects()].map(({ x, y, width, height }) =>
              [0.15, 0.5, 0.85].flatMap((dy) =>
                [0.1, 0.3, 0.5, 0.7, 0.9].map((dx) =>
                  paragraph.contains(
                    document.elementFromPoint(x + dx * width, y + dy * height),
                  ),
                ),
              ),
            );
          });
          expect(points.length).toBeGreaterThanOrEqual(
            sharing === "shared" && (!start || width === 360) ? 2 : 1,
          );
          expect(points.map((row) => row.filter(Boolean).length)).toEqual(
            points.map((row) => row.length),
          );
        },
      );
    }
  });
}

for (const shared of [false, true]) {
  test(`scrolling a long ${shared ? "synth" : "ordinary"} conversation keeps the area below the composer clear`, async ({
    page,
  }, testInfo) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.emulateMedia({ colorScheme: "light", reducedMotion: "reduce" });
    if (shared) {
      await setupAgents(page, { instance: agent({ name }), messages: history });
    } else {
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: ordinaryThread,
            title: "Project notes",
            messages: history,
          },
        ],
      });
    }
    await page.goto(
      `/workspace/chats/${shared ? MOCK_THREAD_ID : ordinaryThread}`,
    );
    const scroller = page
      .getByTestId("main-message-list")
      .locator(":scope > div")
      .first();
    await expect
      .poll(() =>
        scroller.evaluate((node) => node.scrollHeight - node.clientHeight),
      )
      .toBeGreaterThan(800);
    const clip = await lowerViewport(page);
    const screenshots: Buffer[] = [];
    for (const fraction of [0, 0.5, 1]) {
      const scrollTop = await scroller.evaluate((node, progress) => {
        node.scrollTop = Math.round(
          (node.scrollHeight - node.clientHeight) * progress,
        );
        return node.scrollTop;
      }, fraction);
      if (fraction > 0) expect(scrollTop).toBeGreaterThan(0);
      screenshots.push(
        await page.screenshot({
          path: testInfo.outputPath(`below-composer-${fraction}.png`),
          clip,
          animations: "disabled",
        }),
      );
    }
    expect(screenshots[1]!.equals(screenshots[0]!)).toBe(true);
    expect(screenshots[2]!.equals(screenshots[0]!)).toBe(true);
  });
}
