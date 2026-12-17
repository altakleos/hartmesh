import { expect, test } from "@playwright/test";

import { mockLangGraphAPI } from "./utils/mock-api";
import { pressControl } from "./utils/pressable-target";

for (const base of ["", '<base href="">']) {
  test(`saved HTML ${base || "without a base"} keeps pictures and section jumps in one history entry @workspace-smoke`, async ({
    page,
    isMobile,
    hasTouch,
  }) => {
    const thread = "00000000-0000-0000-0000-000000002361";
    const file = "/mnt/user-data/outputs/attendance.html";
    mockLangGraphAPI(page, {
      threads: [
        {
          thread_id: thread,
          title: "Course attendance",
          artifacts: [file],
          messages: [
            {
              id: "question",
              type: "human",
              content: "Summarize attendance by month.",
            },
            {
              id: "answer",
              type: "ai",
              content: "Here is the breakdown.",
              additional_kwargs: { presented_files: [file] },
            },
          ],
        },
      ],
    });
    await page.route("**/api/threads/" + thread + "/artifacts/**", (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith(file))
        return route.fulfill({
          contentType: "text/html",
          body: `<!doctype html><html><head>${base}</head>
        <body><a href="#totals"><span>Totals</span></a><img alt="Trend" src="trend.svg">
        <div style="height:1400px"></div><h2 id="totals">Totals</h2><a href="#notes">Notes</a>
        <div style="height:1400px"></div><h2 id="notes">Notes</h2></body></html>`,
        });
      if (path.endsWith("/outputs/trend.svg"))
        return route.fulfill({
          contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="30"><circle cx="15" cy="15" r="12"/></svg>',
        });
      return route.fulfill({ status: 404 });
    });
    const address = "/workspace/chats/" + thread;
    await page.goto(address);
    const card = page
      .getByRole("log")
      .getByRole("button", { name: /^Open attendance\.html/ });
    await pressControl(page, card);
    const viewer = page.getByTestId("returned-file-view");
    await expect(viewer).toBeVisible();
    const frame = viewer
      .frameLocator('iframe[title="Artifact preview"]')
      .frameLocator("iframe");
    await expect(frame.getByRole("img", { name: "Trend" })).toHaveJSProperty(
      "naturalWidth",
      50,
    );
    const length = await page.evaluate(() => history.length);
    for (const name of ["Totals", "Notes"]) {
      const link = frame.getByRole("link", { name });
      const heading = frame.getByRole("heading", { name });
      expect(
        await heading.evaluate(
          (e) => e.getBoundingClientRect().top >= innerHeight,
        ),
      ).toBe(true);
      await expect(link).toBeInViewport();
      const hit = await link.evaluate(async (e) => {
        let previous = "";
        let stable = 0;
        while (stable < 15) {
          await new Promise(requestAnimationFrame);
          const rect = e.getBoundingClientRect();
          const current = [
            rect.left,
            rect.top,
            rect.width,
            rect.height,
            scrollY,
          ].join(",");
          stable = previous === current ? stable + 1 : 0;
          previous = current;
        }
        const r = e.getBoundingClientRect();
        return e.contains(
          document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2),
        );
      });
      expect(hit).toBe(true);
      const box = (await link.boundingBox())!;
      const x = box.x + box.width / 2,
        y = box.y + box.height / 2;
      if (hasTouch) await page.touchscreen.tap(x, y);
      else await page.mouse.click(x, y);
      await expect
        .poll(() =>
          heading.evaluate(async (e) => {
            const top = e.getBoundingClientRect().top;
            if (
              !e.matches(":target") ||
              top < -1 ||
              e.getBoundingClientRect().bottom > innerHeight
            )
              return false;
            for (let i = 0; i < 15; i++) {
              await new Promise(requestAnimationFrame);
              if (e.getBoundingClientRect().top !== top) return false;
            }
            return true;
          }),
        )
        .toBe(true);
    }
    expect(await page.evaluate(() => history.length)).toBe(length);
    if (isMobile) {
      await page.goBack();
      await expect(viewer).toBeHidden();
      await expect(card).toBeInViewport();
      expect(new URL(page.url()).pathname).toBe(address);
    }
  });
}
