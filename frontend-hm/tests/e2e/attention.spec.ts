import { expect, test, type Page, type Locator } from "@playwright/test";

import { prepareAttention } from "./utils/attention";

const home = "/workspace/attention";
const rows = "[data-input-row]";
async function positionOf(scroll: Locator) {
  return scroll.evaluate(async (e) => {
    let stable = 0,
      last = e.scrollTop;
    while (stable < 15) {
      await new Promise(requestAnimationFrame);
      stable = e.scrollTop === last ? stable + 1 : 0;
      last = e.scrollTop;
    }
    return last;
  });
}
async function enter(page: Page, control: Locator) {
  await control.evaluate((element: HTMLElement) =>
    element.focus({ preventScroll: true }),
  );
  await expect(control).toBeFocused();
  await page.keyboard.press("Enter");
}
async function touch(page: Page, control: Locator) {
  const point = await control.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    const x = bounds.left + bounds.width / 2;
    const y = bounds.top + bounds.height / 2;
    if (!element.contains(document.elementFromPoint(x, y))) {
      throw new Error("The assignment control is outside its pressable area.");
    }
    return { x, y };
  });
  if (await page.evaluate(() => navigator.maxTouchPoints > 0)) {
    await page.touchscreen.tap(point.x, point.y);
  } else {
    await page.mouse.click(point.x, point.y);
  }
}

test("a long list keeps its older rows, place and focus on return @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const state = await prepareAttention(page, 120);
  await page.goto(home);
  const list = page.locator(rows);
  await expect(list).toHaveCount(120);
  await expect(
    page.getByRole("tab", { name: "Waiting for you 120" }),
  ).toBeVisible();
  expect(
    await list.evaluateAll((items) =>
      items.map((e) => e.getAttribute("data-input-row")),
    ),
  ).toEqual(state.rows.map((r) => r.id));
  await enter(page, page.getByRole("tab", { name: "All" }));
  await expect(list).toHaveCount(50);
  const older = page.getByRole("button", { name: "Show older" });
  await enter(page, older);
  await expect(list).toHaveCount(100);
  await expect(older).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(list).toHaveCount(120);
  await expect(older).toHaveCount(0);
  const target = list.nth(100);
  await expect(target).toBeFocused();
  const scroll = page.getByRole("tablist").locator("..");
  const position = await positionOf(scroll);
  expect(position).toBeGreaterThan(0);
  for (const browserBack of [false, true]) {
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(home + "?request=" + state.rows[100]!.id);
    await expect(
      page.getByRole("heading", { name: "Check shipment 101" }),
    ).toBeFocused();
    await expect(
      page.getByRole("link", { name: "Freight clerk" }),
    ).toHaveAttribute("href", /instance=/);
    if (browserBack) await page.goBack();
    else
      await touch(
        page,
        page.getByRole("button", { name: "Attention", exact: true }),
      );
    await expect(target).toBeFocused();
    await expect(list).toHaveCount(120);
    expect(await positionOf(scroll)).toBe(position);
  }
});

test("a wide list keeps the page through view changes and saving an answer", async ({
  page,
}) => {
  const state = await prepareAttention(page);
  await page.goto(home);
  await expect(page.getByText("Choose one to read it.")).toBeVisible();
  await touch(page, page.locator(rows).first());
  const title = page.getByRole("heading", { name: "Check shipment 1" });
  await expect(title).toBeFocused();
  const field = page.getByRole("textbox", { name: "Your answer" });
  await field.fill("Dock six.");
  await enter(page, page.getByRole("tab", { name: "All" }));
  await expect(page.locator(rows + '[aria-current="true"]')).toHaveCount(1);
  await expect(field).toHaveValue("Dock six.");
  await enter(page, page.getByRole("tab", { name: /Waiting for you/ }));
  await enter(page, page.getByRole("button", { name: "Save only" }));
  await expect(page.locator(rows)).toHaveCount(3);
  await expect(
    page.getByRole("tab", { name: "Waiting for you 3" }),
  ).toBeVisible();
  await expect(page.getByLabel("3 waiting for your reply")).toHaveCount(1);
  await expect(title).toBeVisible();
  expect(state.reads).toEqual([state.rows[0]!.id]);
});

test("the assignment stays under Attention for a named or legacy address @phone", async ({
  page,
}) => {
  const {
    rows: [row],
  } = await prepareAttention(page, 1);
  const title = page.getByRole("heading", { name: "Check shipment 1" });
  const line = page.getByText(/^That question is closed:/);
  for (const key of ["request=" + row!.id, "work=" + row!.work_id]) {
    await page.goto(home + "?" + key);
    await expect(title).toBeFocused();
    await expect(line).toHaveCount(0);
  }
  row!.state = "closed";
  row!.closed_reason = "resolved";
  await page.goto(home + "?work=" + row!.work_id);
  await expect(title).toBeFocused();
  await expect(line).toHaveCount(0);
  for (const purpose of ["information", "decision", "review"] as const) {
    row!.purpose = purpose;
    await page.goto(home + "?request=" + row!.id);
    await expect(title).toBeFocused();
    if (purpose === "review") await expect(line).toHaveCount(0);
    else
      await expect(
        page.getByRole("status").filter({ hasText: "That question" }),
      ).toHaveText(
        "That question is closed: " +
          (purpose === "decision" ? "decided." : "answered and checked."),
      );
  }
  await page.goto(home + "?work=" + "0".repeat(32));
  await expect(
    page.getByRole("button", { name: "Go to Attention" }),
  ).toBeVisible();
});

test("unavailable and failed addresses have distinct ways forward @phone", async ({
  page,
}) => {
  const state = await prepareAttention(page);
  for (const field of ["request", "work"]) {
    const address = home + "?" + field + "=" + "f".repeat(32);
    state.error = 404;
    await page.goto(address);
    await expect(
      page.getByRole("heading", {
        name: "This assignment is not available to you.",
      }),
    ).toBeFocused();
    await expect(page.getByText(/It may belong to a synth/)).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Attention", exact: true }),
    ).toBeVisible();
    await expect(page.getByText("Attention could not be loaded.")).toHaveCount(
      0,
    );
    await page.keyboard.press(
      process.platform === "darwin" &&
        (await page.evaluate(
          () =>
            navigator.userAgent.includes("Safari") &&
            !navigator.userAgent.includes("Chrome"),
        ))
        ? "Alt+Tab"
        : "Tab",
    );
    await expect(
      page.getByRole("button", { name: "Go to Attention" }),
    ).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("heading", { name: "Attention" }),
    ).toBeFocused();
    await expect(
      page.getByRole("tab", { selected: true, name: "Waiting for you 4" }),
    ).toBeVisible();
    state.error = 500;
    await page.goto(address);
    await expect(
      page
        .getByRole("alert")
        .filter({ hasText: "Attention could not be loaded." }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
  }
});

test("loading and retry lead to a single keyboard stop for the views @phone", async ({
  page,
}) => {
  const state = await prepareAttention(page);
  let release!: () => void;
  state.hold = new Promise((resolve) => {
    release = resolve;
  });
  state.listError = true;
  await page.goto(home, { waitUntil: "domcontentloaded" });
  await expect(
    page.getByRole("region", { name: "Loading Attention" }),
  ).toBeVisible();
  await expect(page.getByRole("tablist")).toHaveCount(0);
  release();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "Attention could not be loaded." }),
  ).toBeVisible();
  await expect(page.getByLabel("4 waiting for your reply")).toHaveCount(0);
  state.listError = false;
  await enter(page, page.getByRole("button", { name: "Try again" }));
  await expect(
    page.getByRole("tab", { name: "Waiting for you 4" }),
  ).toBeFocused();
  for (const name of ["Answered", "All"]) {
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name, selected: true })).toBeFocused();
  }
  await page.keyboard.press(
    process.platform === "darwin" &&
      (await page.evaluate(
        () =>
          navigator.userAgent.includes("Safari") &&
          !navigator.userAgent.includes("Chrome"),
      ))
      ? "Alt+Tab"
      : "Tab",
  );
  await expect(page.locator(rows).first()).toBeFocused();
});

test("long words wrap and the views stay reachable in both themes @phone", async ({
  page,
}) => {
  const state = await prepareAttention(page, 100);
  const row = state.rows[0]!;
  row.question = "w".repeat(80) + " abc".repeat(85);
  row.instance_name = "x".repeat(79);
  const address = "a".repeat(60) + "@example.org";
  await page.route("**/api/v1/auth/users?*", (r) =>
    r.fulfill({
      json: {
        users: [{ id: "other", name: null, email: address, active: true }],
      },
    }),
  );
  for (const colorScheme of ["light", "dark"] as const) {
    state.shared = false;
    await page.emulateMedia({ colorScheme });
    await page.goto(home);
    for (const width of [320, 360, 375, 640, 768, 1280]) {
      await page.setViewportSize({ width, height: width === 640 ? 400 : 700 });
      const first = page.locator(rows).first();
      await expect(first).toBeVisible();
      expect(
        await first.evaluate(
          (e) =>
            e.scrollWidth <= e.clientWidth &&
            document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
      expect(
        await first.locator(".line-clamp-2").evaluate((e) => e.clientHeight),
      ).toBeLessThanOrEqual(40);
      for (const tab of await page.getByRole("tab").all()) {
        await tab.evaluate((e) =>
          e.scrollIntoView({ block: "nearest", inline: "nearest" }),
        );
        await expect(tab).toBeInViewport();
        expect(
          await tab.evaluate((e) =>
            Math.min(e.clientWidth, e.getBoundingClientRect().height),
          ),
        ).toBeGreaterThanOrEqual(
          await page.evaluate(() => (navigator.maxTouchPoints ? 44 : 36)),
        );
      }
    }
    await page.setViewportSize({ width: 768, height: 700 });
    await touch(page, page.locator(rows).first());
    await expect(
      page.getByRole("heading", { name: "Check shipment 1" }),
    ).toBeFocused();
    await expect(page.getByRole("tablist")).toHaveCount(0);
    state.shared = true;
    await page.goto(home);
    await expect(page.getByText("Nothing needs your input.")).toBeVisible();
    await enter(page, page.getByRole("tab", { name: "All" }));
    const first = page.locator(rows).first();
    await expect(first).toContainText(address);
    for (const width of [320, 360, 375, 640, 768, 1280]) {
      await page.setViewportSize({ width, height: width === 640 ? 400 : 700 });
      expect(
        await first.evaluate(
          (e) =>
            e.scrollWidth <= e.clientWidth &&
            e.scrollHeight <= e.clientHeight &&
            document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
    }
    await enter(page, first);
    await expect(
      page.getByRole("heading", { name: "Check shipment 1" }),
    ).toBeFocused();
  }
});

test("history returns to the question and an answered row gives focus back to its tab @phone", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 640 });
  const state = await prepareAttention(page);
  await page.goto(home);
  await touch(page, page.locator(rows).first());
  const heading = page.getByRole("heading", { name: "Check shipment 1" });
  await expect(heading).toBeFocused();
  await enter(page, page.getByRole("button", { name: "History", exact: true }));
  await expect(
    page.getByRole("heading", { name: "History", exact: true }),
  ).toBeFocused();
  await touch(
    page,
    page.getByRole("button", { name: "Assignment", exact: true }),
  );
  await expect(heading).toBeFocused();
  await page.getByRole("textbox", { name: "Your answer" }).fill("Dock nine.");
  await enter(page, page.getByRole("button", { name: "Save only" }));
  await expect(page.locator(rows)).toHaveCount(3);
  await touch(
    page,
    page.getByRole("button", { name: "Attention", exact: true }),
  );
  await expect(
    page.getByRole("tab", { name: "Waiting for you 3" }),
  ).toBeFocused();
  expect(state.reads).toEqual([state.rows[0]!.id]);
});

test("large text beside the menu leaves room for one of list and question", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1120, height: 800 });
  await prepareAttention(page, 3);
  await page.goto(home);
  const row = page.locator(rows).first();
  await row.click();
  const heading = page.getByRole("heading", { name: "Check shipment 1" });
  await expect(heading).toBeVisible();
  await expect(row).toBeVisible();
  // As high as every other button.
  const cannot = page.getByRole("button", { name: "I can’t answer" });
  expect((await cannot.boundingBox())!.height).toBe(36);
  await page.addStyleTag({ content: "html{font-size:200%!important}" });
  await expect(row).toBeHidden();
  const { width } = (await heading.boundingBox())!;
  expect(width).toBeGreaterThan(400);
  await page.getByRole("button", { name: "Attention" }).click();
  await expect(row).toBeVisible();
  await expect(heading).toBeHidden();
});
