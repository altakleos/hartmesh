import { expect, test, type Page } from "@playwright/test";

import {
  agent,
  MOCK_THREAD_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

/**
 * A synth conversation's parts load when the chat turns out to be a synth's.
 * Waiting for them has to look like waiting for the synth itself: one step from
 * there to the conversation, with nothing moving twice and nothing lost.
 */

const path = `/workspace/chats/${MOCK_THREAD_ID}?welcome=1`;
/** What only the welcome's own script says. */
const PARTS = 'get("welcome")';

const talk = [
  { type: "human", id: "asked", content: "What should I sow?" },
  { type: "ai", id: "answered", content: "Sow the beans first." },
];

/** Holds back either the parts' script or the synth itself, until released. */
async function open(
  page: Page,
  held: "parts" | "synth",
  messages: unknown[],
  locale: string,
  baseURL: string,
) {
  const state = await setupAgents(page, {
    messages,
    instance: agent({
      name: "Gardener",
      sharing: "private",
      memory_enabled: true,
      job: {
        needs: [
          {
            file: { en: "A seed list", zh: "一份种子清单" },
            for: "message",
          },
        ],
        first: { en: "Sow. ", zh: "播种。" },
        conversation: null,
        given: {},
        hidden: false,
      },
    }),
  });
  state.feature.synth_start = true;
  await page
    .context()
    .addCookies([{ name: "locale", value: locale, url: baseURL }]);
  let release!: () => void;
  const released = new Promise<void>((go) => (release = go));
  const waiting = { count: 0 };
  if (held === "parts")
    await page.route("**/_next/static/chunks/*.js", async (route) => {
      const response = await route.fetch();
      if ((await response.text()).includes(PARTS)) {
        waiting.count += 1;
        await released;
      }
      await route.fulfill({ response });
    });
  else
    await page.route(/\/api\/agent-instances\/[^/?]+$/, async (route) => {
      waiting.count += 1;
      await released;
      await route.fallback();
    });
  await page.goto(path);
  return { release, waiting };
}

const box = (page: Page) => page.locator("textarea[name='message']");
const card = (page: Page) =>
  page.locator("[data-theme-part='card']").filter({ visible: true });
const place = async (page: Page) => {
  const found = (await box(page).boundingBox())!;
  return [Math.round(found.x), Math.round(found.y), Math.round(found.width)];
};

for (const locale of ["en-US", "zh-CN"])
  for (const [kind, messages] of [
    ["a first conversation", []],
    ["a chat with a job card", talk],
  ] as const)
    test(`${kind} waits for its parts as for the synth, in ${locale} @phone`, async ({
      browser,
      baseURL,
      viewport,
    }) => {
      const places: number[][][] = [];
      for (const held of ["synth", "parts"] as const) {
        const context = await browser.newContext({ baseURL, viewport });
        const page = await context.newPage();
        const { release, waiting } = await open(
          page,
          held,
          [...messages],
          locale,
          baseURL!,
        );
        await expect(box(page)).toBeVisible();
        await expect.poll(() => waiting.count).toBeGreaterThan(0);
        if (messages.length)
          await expect(page.getByText("Sow the beans first.")).toBeVisible();
        // What the page knows without the held thing has arrived.
        await page.waitForTimeout(1_000);
        await expect(card(page)).toHaveCount(0);
        // The same wait either way: nothing can be typed or pressed that the
        // synth's arrival would then move.
        await expect(box(page)).toBeDisabled();
        const before = await place(page);

        // Every place the message box takes from here on, frame by frame.
        await page.evaluate(() => {
          const seen: string[] = [];
          Object.assign(window, { seen });
          const look = () => {
            const at = document
              .querySelector("textarea[name='message']")
              ?.getBoundingClientRect();
            const now = at ? `${Math.round(at.x)} ${Math.round(at.y)}` : "gone";
            if (seen.at(-1) !== now) seen.push(now);
            requestAnimationFrame(look);
          };
          look();
        });
        release();
        await expect(card(page)).toHaveCount(1);
        await page.waitForTimeout(500);
        if (messages.length) {
          // The first press on the message box counts.
          await box(page).click();
        } else {
          // Once it opens it has the focus, with the first message written.
          await expect(box(page)).toHaveValue(/播种|Sow/);
        }
        await expect(box(page)).toBeFocused();
        const written = await box(page).inputValue();
        await page.keyboard.press("End");
        await page.keyboard.type("Beans");
        await expect(box(page)).toHaveValue(`${written}Beans`);
        const moves = await page.evaluate(
          () => (window as unknown as { seen: string[] }).seen,
        );
        // Never gone, and at most the one step the synth's answer makes.
        expect(moves).not.toContain("gone");
        expect(moves.length).toBeLessThanOrEqual(2);
        places.push([before, await place(page)]);
        await context.close();
      }
      // Holding the parts leaves the page as holding the synth does.
      expect(places[1]).toEqual(places[0]);
    });
