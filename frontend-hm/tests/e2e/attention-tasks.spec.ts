import { expect, test } from "@playwright/test";

import { questionEntry, taskEntry } from "../fixtures/synth-tasks";

import { ago, prepareTaskAttention } from "./utils/attention-tasks";

test("an opened result stays at its place and leaves the number @phone", async ({
  page,
}) => {
  const state = await prepareTaskAttention(page);
  await page.goto("/workspace/attention");
  const rows = page.locator("[data-input-row]");
  await expect(rows).toHaveCount(3);
  if (page.viewportSize()!.width < 1024)
    await expect(
      page.getByRole("button", { name: "Open the menu, 3 waiting for you" }),
    ).toBeVisible();
  const before = await rows.evaluateAll((all) =>
    all.map((row) => row.getAttribute("data-input-row")),
  );
  const result = rows.filter({ hasText: "New result" });
  await result.focus();
  await page.keyboard.press("Enter");

  await expect(page.getByText("All 40 shelves are counted.")).toBeVisible();
  await expect.poll(() => state.opened).toEqual(["e".repeat(32)]);
  await page.goBack();
  await expect(
    page.getByRole("tab", { name: "Waiting for you 2" }),
  ).toBeVisible();
  await expect(rows).toHaveCount(3);
  await expect(result).toContainText("New result · opened");
  expect(
    await rows.evaluateAll((all) =>
      all.map((row) => row.getAttribute("data-input-row")),
    ),
  ).toEqual(before);
  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth -
        document.documentElement.clientWidth,
    ),
  ).toBe(0);

  await page.reload();
  await expect(rows).toHaveCount(2);
});

for (const locale of ["en-US", "zh-CN"] as const)
  test(`what ended, who stopped it and for whom a synth asks fit in large text @phone, ${locale}`, async ({
    page,
    isMobile,
  }) => {
    if (isMobile) await page.setViewportSize({ width: 320, height: 640 });
    const state = await prepareTaskAttention(page);
    const work = (n: string) => ({
      key: n,
      work_id: n.repeat(32),
      time_id: null,
      task: { id: null, name: "Compare the two supplier price lists" },
    });
    state.entries = [
      questionEntry({
        id: "1".repeat(32),
        question: "Which of the two lists counts?",
        updated_at: ago(0),
        giver_id: "bo",
        mine: null,
      }),
      {
        ...questionEntry({
          id: "2".repeat(32),
          work_id: "9".repeat(32),
          state: "answered",
          updated_at: ago(1),
          giver_id: "default",
          mine: "giver",
        }),
        to_resume: true,
      },
      taskEntry({ ...work("3"), kind: "stopped", by: "bo", at: ago(2) }),
      taskEntry({
        ...work("4"),
        kind: "unfinished",
        state: "error",
        at: ago(3),
      }),
    ];
    await page.route("**/api/v1/auth/users**", (route) =>
      route.fulfill({
        json: {
          users: [
            {
              id: "bo",
              name: "Bo Lind",
              email: "bo@example.com",
              active: true,
            },
          ],
        },
      }),
    );
    await page.addInitScript((value) => {
      document.cookie = `locale=${value}; path=/`;
    }, locale);
    await page.goto("/workspace/attention");
    const rows = page.locator("[data-input-row]");
    await expect(rows).toHaveCount(4);
    await expect(rows.first()).toContainText("Bo Lind");
    for (const size of ["100%", "200%"]) {
      await page.addStyleTag({
        content: `html{font-size:${size}!important}`,
      });
      expect(
        await rows.evaluateAll((all) =>
          all.every(
            (row) =>
              row.scrollWidth <= row.clientWidth &&
              row.getBoundingClientRect().right <= window.innerWidth,
          ),
        ),
      ).toBe(true);
      if (process.env.TASK_FORM_PICTURES)
        await page.screenshot({
          path: `${process.env.TASK_FORM_PICTURES}/attention-${locale}-${isMobile ? "phone" : "desk"}-${size.slice(0, 3)}.png`,
        });
    }
  });

test("when the row with the focus leaves, the next one has it, and then what is told @phone", async ({
  page,
}) => {
  const state = await prepareTaskAttention(page);
  await page.goto("/workspace/attention");
  const rows = page.locator("[data-input-row]");
  await expect(rows).toHaveCount(3);
  const [first, second, third] = await rows.evaluateAll((all) =>
    all.map((row) => row.getAttribute("data-input-row")),
  );
  const without = async (key: string | null | undefined, left: number) => {
    state.entries = state.entries.filter((entry) => entry.key !== key);
    await page.evaluate(() =>
      window.dispatchEvent(new Event("visibilitychange")),
    );
    await expect(rows).toHaveCount(left);
  };
  await rows.nth(1).focus();
  await without(second, 2);
  await expect(page.locator(`[data-input-row="${third}"]`)).toBeFocused();
  await without(third, 1);
  await expect(page.locator(`[data-input-row="${first}"]`)).toBeFocused();
  await without(first, 0);
  await expect(page.getByText("Nothing needs your input.")).toBeFocused();
});
