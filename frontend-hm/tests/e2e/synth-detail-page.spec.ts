import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  AGENT_ID,
  MOCK_THREAD_ID,
  NOW,
  SHARED,
  WORK_ID,
  agent,
  assignment,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";

import { expectSeenWhole } from "./utils/seen-whole";

const detail = `/workspace/instances?instance=${AGENT_ID}`;
const heading = "Inventory checker";
const longName =
  "The quarterly stock requests for all buildings in the southern service district";
const address = `${"inventory".repeat(6)}@branchoffice.test`;
const longTitle =
  "Expected delivery dates, recent adjustments, and the outstanding stock checks for the main warehouse and nearby storage buildings.";

async function nativePress(page: Page, target: Locator, touch: boolean) {
  await expect(target).toBeVisible();
  const location = await target.evaluate(async (element) => {
    let prior = "";
    let stable = 0;
    let x = 0;
    let y = 0;
    for (let frame = 0; frame < 90 && stable < 15; frame += 1) {
      await new Promise(requestAnimationFrame);
      const { left, top, width, height } = element.getBoundingClientRect();
      const next = [left, top, width, height].join(",");
      stable = next === prior ? stable + 1 : 0;
      prior = next;
      x = left + width / 2;
      y = top + height / 2;
    }
    return {
      x,
      y,
      hit: stable >= 15 && element.contains(document.elementFromPoint(x, y)),
    };
  });
  expect(location.hit).toBe(true);
  if (touch) await page.touchscreen.tap(location.x, location.y);
  else await page.mouse.click(location.x, location.y);
  return location;
}

async function focusWithoutScrolling(control: Locator) {
  await expect(control).toBeVisible();
  await control.evaluate((element) => element.focus({ preventScroll: true }));
  await expect(control).toBeFocused();
}

function panel(page: Page) {
  return page.getByRole("tabpanel", { name: "Conversations" });
}

test("the synth title, owner and conversation fit while the back bar keeps one row @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page, {
    instance: agent({ ...SHARED, name: longName, shared_count: 2 }),
  });
  await page.route("**/api/v1/auth/users**", (route) =>
    route.fulfill({
      json: {
        users: [{ id: "colleague", name: null, email: address, active: true }],
      },
    }),
  );
  await page.route(
    `**/api/agent-instances/${AGENT_ID}/conversations?**`,
    (route) =>
      route.fulfill({
        json: {
          conversations: [
            {
              thread_id: MOCK_THREAD_ID,
              title: longTitle,
              updated_at: NOW,
              running: true,
              participant_count: 2,
              participant_ids: ["default", "colleague"],
            },
          ],
        },
      }),
  );
  await page.goto(detail);
  await expect(page.getByRole("heading", { name: longName })).toBeVisible();
  const bar = page
    .locator("header")
    .filter({ has: page.getByRole("link", { name: "Synths", exact: true }) });
  const back = bar.getByRole("link", { name: "Synths", exact: true });
  const card = panel(page).getByRole("link", { name: longTitle });
  await expect(card).toBeVisible();
  await expect(
    page.locator("header").getByText(`Owner: ${address}`, { exact: false }),
  ).toBeVisible();
  await expect(card).toContainText("Working");

  for (const [width, height] of [
    [320, 568],
    [360, 640],
    [375, 667],
    [768, 800],
    [1280, 800],
    [640, 400],
  ] as const) {
    await page.setViewportSize({ width, height });
    await expect.poll(async () => (await bar.boundingBox())?.height).toBe(56);
    await expect(bar).not.toContainText(longName);
    const measurements = await page
      .locator("[data-synth-detail-scroll]")
      .evaluate((container) => {
        const controls = [
          ...container.querySelectorAll<HTMLElement>(
            '[role="tab"], header button, header a',
          ),
        ];
        const tabs = controls.filter(
          (item) => item.getAttribute("role") === "tab",
        );
        return {
          room: container.clientWidth - container.scrollWidth,
          rows: new Set(
            tabs.map((tab) => Math.round(tab.getBoundingClientRect().top)),
          ).size,
          smallest: Math.min(
            ...controls.map(
              (control) => control.getBoundingClientRect().height,
            ),
          ),
        };
      });
    expect(measurements.room).toBeGreaterThanOrEqual(0);
    expect(measurements.rows).toBe(width < 360 ? 2 : 1);
    expect(measurements.smallest).toBeGreaterThanOrEqual(hasTouch ? 44 : 36);
    expect((await card.boundingBox())!.height).toBeGreaterThanOrEqual(64);
    await expect(
      card.getByRole("link").or(card.getByRole("button")),
    ).toHaveCount(0);
  }
  await page.setViewportSize({ width: 360, height: 640 });
  await nativePress(page, back, hasTouch);
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

for (const [locale, names] of [
  ["en-US", ["Settings", "Assignments"]],
  ["zh-CN", ["设置", "任务"]],
] as const) {
  test(`${locale}: the way back is whole at 320px and 390px with text twice as large @phone`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      { name: "locale", value: locale, url: baseURL! },
    ]);
    const state = await setupAgents(page);
    state.work = [assignment()];
    for (const [width, name, address] of [
      [320, names[0], `${detail}&tab=settings&section=brief`],
      [320, names[1], `${detail}&tab=work&work=${WORK_ID}`],
      [390, names[0], `${detail}&tab=settings&section=brief`],
      [390, names[1], `${detail}&tab=work&work=${WORK_ID}`],
    ] as const) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto(address);
      await page.addStyleTag({ content: "html{font-size:200%!important}" });
      const back = page.locator("header").getByRole("link", { name });
      await expectSeenWhole(back.locator("span"));
      // The menu button leaves its focus ring, 3px wide, room at the edge.
      const menu = page.locator('header [data-sidebar="trigger"]');
      expect((await menu.boundingBox())!.x).toBeGreaterThanOrEqual(3);
    }
  });
}

for (const locale of ["en-US", "zh-CN"]) {
  test(`${locale}: no page of a synth is wider than a 320px or 390px window with text twice as large @phone`, async ({
    page,
    context,
    baseURL,
  }) => {
    await context.addCookies([
      { name: "locale", value: locale, url: baseURL! },
    ]);
    const state = await setupAgents(page, {
      instance: agent({ name: longName, sharing: "shared" }),
    });
    state.work = [assignment()];
    await page.route(
      new RegExp(`/api/agent-instances/${AGENT_ID}/(my-)?connections$`),
      (route) => route.fulfill({ json: { connections: [] } }),
    );
    const content = page.locator("[data-synth-detail-scroll]");
    // Each address with what shows that its content has arrived.
    const addresses = [
      ["", "#synth-page-name"],
      ["&tab=work", "h2"],
      [`&tab=work&work=${WORK_ID}`, "h1"],
      ["&tab=work&assignment=new", 'button[type="submit"]'],
      ["&tab=settings&section=memory", '[role="switch"]'],
    ] as const;
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 });
      for (const [address, arrived] of addresses) {
        await page.goto(detail + address);
        await page.addStyleTag({ content: "html{font-size:200%!important}" });
        await expect(
          content.locator(arrived).filter({ visible: true }).first(),
        ).toBeVisible();
        await expect
          .poll(
            () => content.evaluate((box) => box.scrollWidth - box.clientWidth),
            { message: `${width} ${address}` },
          )
          .toBeLessThanOrEqual(0);
        if (address) continue;
        const tabs = page.getByRole("tab");
        for (const tab of await tabs.all()) await expectSeenWhole(tab);
        expect(
          await tabs.evaluateAll((all) => {
            const labels = all.map((tab) => {
              const range = document.createRange();
              range.selectNodeContents(tab);
              return range.getBoundingClientRect();
            });
            return labels.flatMap((a, i) =>
              labels
                .slice(i + 1)
                .filter(
                  (b) =>
                    a.left < b.right &&
                    b.left < a.right &&
                    a.top < b.bottom &&
                    b.top < a.bottom,
                )
                .map(() => all[i]!.textContent),
            );
          }),
        ).toEqual([]);
      }
    }
  });
}

for (const reader of ["owner", "colleague"] as const) {
  test(`the first conversation is on the first phone screen for its ${reader} @phone`, async ({
    page,
    hasTouch,
  }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await setupAgents(page, {
      instance: agent({
        ...(reader === "colleague" && SHARED),
        name: heading,
        shared_count: 2,
      }),
    });
    await page.goto(detail);
    const tabs = page.getByRole("tablist", { name: heading });
    await expect(tabs).toBeVisible();
    expect((await tabs.boundingBox())!.y).toBeLessThan(420);
    const card = panel(page).getByRole("link", { name: "Guide discussion" });
    await expect(card).toBeInViewport();
    await nativePress(page, card, hasTouch);
    await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}$`));
  });
}

test("a paused owner can resume in place and a paused colleague is told who can resume @phone", async ({
  page,
  hasTouch,
}) => {
  const state = await setupAgents(page, {
    instance: agent({ name: heading, status: "suspended" }),
  });
  await page.goto(detail);
  const start = page.getByRole("button", { name: "New conversation" });
  await expect(start).toHaveAttribute("aria-disabled", "true");
  await expect(start).toHaveAccessibleDescription(/Nobody can talk to it/);
  await focusWithoutScrolling(start);
  await page.keyboard.press("Enter");
  expect(state.lifecycle).toHaveLength(0);
  await expect(page).toHaveURL(detail);
  const resume = page.getByRole("button", { name: "Resume", exact: true });
  await nativePress(page, resume, hasTouch);
  const success = page
    .getByRole("status")
    .filter({ hasText: `${heading} is working again.` });
  await expect(success).toBeFocused();
  await expect(page.getByText("Paused", { exact: true })).toHaveCount(0);
  expect(state.lifecycle.map((entry) => entry.action)).toEqual(["restore"]);
  await expect(start).not.toHaveAttribute("aria-disabled", "true");
  await nativePress(page, start, hasTouch);
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}$`));

  state.instance = { ...state.instance, ...SHARED, status: "suspended" };
  await page.goto(detail);
  await expect(start).toHaveAccessibleDescription(
    /until Alex Rivera resumes it/,
  );
  await expect(resume).toHaveCount(0);
  await expect(start).toHaveAttribute("aria-disabled", "true");
  await focusWithoutScrolling(start);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(detail);
});

test("the tab stops follow the reading order and Share restores its own focus @phone", async ({
  page,
}) => {
  await setupAgents(page, {
    instance: agent({ name: heading, shared_count: 2 }),
  });
  await page.goto(detail);
  const back = page
    .locator("header")
    .getByRole("link", { name: "Synths", exact: true });
  const people = page.getByRole("link", { name: "Shared with 2 people" });
  await expect(people).toBeVisible();
  await focusWithoutScrolling(back);
  await page.keyboard.press("Tab");
  await expect(people).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("button", { name: "New conversation" }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  const share = page.getByRole("button", { name: "Share", exact: true });
  await expect(share).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog")).toHaveAccessibleName(
    `Share ${heading}`,
  );
  await page.keyboard.press("Escape");
  await expect(share).toBeFocused();
  await page.keyboard.press("Tab");
  const tabs = page.getByRole("tablist", { name: heading });
  const conversations = tabs.getByRole("tab", { name: "Conversations" });
  await expect(conversations).toBeFocused();
  await expect(conversations).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ArrowLeft");
  const settings = tabs.getByRole("tab", { name: "Settings" });
  await expect(settings).toBeFocused();
  await expect(settings).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/&tab=settings$/);
  await page.keyboard.press("ArrowRight");
  await expect(conversations).toBeFocused();
  await expect(panel(page)).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(
    panel(page).getByRole("link", { name: "Guide discussion" }),
  ).toBeFocused();
  const refresh = panel(page).getByRole("button", { name: "Refresh" });
  await expect(refresh).toBeEnabled();
  await page.keyboard.press("Tab");
  await expect(refresh).toBeFocused();
  await page.goBack();
  await expect(page.getByRole("tabpanel", { name: "Settings" })).toBeVisible();
});

test("an unavailable synth keeps the same back bar and a working return button @phone", async ({
  page,
  hasTouch,
}) => {
  const state = await setupAgents(page, { empty: true });
  state.withdrawn = true;
  await page.goto(detail);
  await expect(
    page.getByRole("heading", { name: "This synth is not available to you." }),
  ).toBeVisible();
  await nativePress(
    page,
    page.getByRole("link", { name: "Back to Synths" }),
    hasTouch,
  );
  await expect(page).toHaveURL(/\/workspace\/synths$/);
});

test("a refused conversation leaves Start under the press and explains the failure @phone", async ({
  page,
  hasTouch,
}) => {
  await setupAgents(page, { instance: agent({ name: heading }) });
  let attempts = 0;
  await page.route(
    `**/api/agent-instances/${AGENT_ID}/conversations`,
    async (route) => {
      if (route.request().method() !== "POST" || attempts++ > 0)
        return route.fallback();
      return route.fulfill({
        status: 503,
        json: { detail: "Transport problem", reason: "unavailable" },
      });
    },
  );
  await page.goto(detail);
  const start = page.getByRole("button", { name: "New conversation" });
  await expect(start).toBeVisible();
  const pressed = await nativePress(page, start, hasTouch);
  const alert = page
    .getByRole("alert")
    .filter({ hasText: "This synth is not available to you." });
  await expect(alert).toBeVisible();
  await expect(alert).not.toContainText("Transport problem");
  const hasSameTarget = await start.evaluate(
    (element, point) =>
      element.contains(document.elementFromPoint(point.x, point.y)),
    pressed,
  );
  expect(hasSameTarget).toBe(true);
  await nativePress(page, start, hasTouch);
  await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}$`));
  expect(attempts).toBe(2);
});
