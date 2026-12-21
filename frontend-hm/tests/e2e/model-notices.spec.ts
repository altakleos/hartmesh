import { expect, test, type Page } from "@playwright/test";

import { key, PROVIDER, read, row } from "../fixtures/ai-models";

import { mockAIModels } from "./utils/ai-models";
import { mockLangGraphAPI } from "./utils/mock-api";

const host = "H".repeat(40),
  model = "M".repeat(40);
function notice(id: string, kind: string, company = false) {
  return {
    id,
    kind,
    asks: true,
    since: "2025-05-30T18:01:00Z",
    key: company
      ? { kind: "company", id: "k", model_provider: "relayco" }
      : { kind: "provider", model_provider: "relayco" },
    models: ["item"],
    meanwhile: [
      { model: "item", answered_by: "other", through: { kind: "provider" } },
    ],
    nobody_can_reply: false,
    provider_keeps_keys: false,
  };
}
async function mock(page: Page, admin = true) {
  mockLangGraphAPI(page, {
    threads: [],
    features: {
      branding: {
        provider: {
          display_name: host,
          support_url: "https://help.example.test/",
        },
      },
    },
  });
  if (!admin)
    await page.route("**/api/v1/auth/me", (route) =>
      route.fulfill({
        json: {
          id: "reader",
          email: "reader@example.test",
          system_role: "user",
          needs_setup: false,
        },
      }),
    );
  const held = {
    id: "k",
    provider: "relayco",
    address: null,
    last_four: "1091",
    models: ["item"],
    version: 1,
  };
  const gateway = await mockAIModels(page, {
    keys: [held],
    read: read(
      [
        row("item", {
          display_name: model,
          asked: [PROVIDER, key("k", "relayco")],
        }),
        row("other", { default: true }),
      ],
      { keys: [{ id: "k", state: "at_limit" }] },
    ),
  });
  const summary = () => ({
    notices: gateway.read.notices,
    asks_for_administrator: true,
    switched_on: 2,
  });
  let reads = 0;
  await page.route("**/api/ai-models/summary", (route) => {
    reads++;
    return route.fulfill({ json: summary() });
  });
  await page.route("**/api/ai-models/notices/check", (route) => {
    const { notice: id } = route.request().postDataJSON() as { notice: string };
    gateway.read.notices = gateway.read.notices.filter((n) => n.id !== id);
    return route.fulfill({
      json: {
        ...summary(),
        checks: [{ works: true, kind: null, at: new Date().toISOString() }],
      },
    });
  });
  return { gateway, reads: () => reads };
}
test("retrying setup does not put another action under the pointer @phone", async ({
  page,
}, info) => {
  const { gateway } = await mock(page);
  gateway.keys = [];
  const issue = {
    ...notice("a", "provider_key_limit"),
    nobody_can_reply: true,
  };
  gateway.read = read([row("item", { default: true })], {
    notices: [issue],
  });
  let calls = 0;
  await page.route("**/api/provider-keys/catalog", (route) =>
    ++calls < 3
      ? route.fulfill({ status: 503, json: {} })
      : route.fulfill({ json: { providers: [] } }),
  );
  await page.goto("/workspace/chats/new?settings=aiModels");
  const dialog = page.locator(".settings-navigation");
  const retry = dialog.getByRole("button", { name: "Try again" });
  await expect(retry).toBeVisible();
  const large = await page.addStyleTag({
    content: "html { font-size: 200% !important }",
  });
  expect(
    await retry.evaluate((button) => {
      const alert = button.closest('[role="alert"]');
      return alert && alert.scrollWidth <= alert.clientWidth + 1;
    }),
  ).toBe(true);
  await large.evaluate((node) => node.parentNode?.removeChild(node));
  await retry.scrollIntoViewIfNeeded();
  const point = await retry.evaluate((button) => {
    const box = button.getBoundingClientRect();
    return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  });
  for (const attempt of [2, 3]) {
    await expect(retry).toBeVisible();
    expect(
      await retry.evaluate(
        (button, { x, y }) => button.contains(document.elementFromPoint(x, y)),
        point,
      ),
    ).toBe(true);
    if (info.project.use.hasTouch) await page.touchscreen.tap(point.x, point.y);
    else await page.mouse.click(point.x, point.y);
    await expect.poll(() => calls).toBe(attempt);
  }
  await expect(retry).toHaveCount(0);
  await expect(
    dialog.getByRole("button", { name: "Check again" }),
  ).toBeVisible();
  expect(
    await page.evaluate(({ x, y }) => {
      const hit = document.elementFromPoint(x, y);
      return !!hit?.closest('[role="group"]') && !hit.closest("button,a");
    }, point),
  ).toBe(true);
});

for (const zh of [false, true]) {
  test(`notices fit long labels, ${zh ? "Chinese" : "English"} @phone`, async ({
    page,
  }) => {
    if (zh)
      await page.addInitScript(() => {
        document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
      });
    const { gateway } = await mock(page);
    const all = [
      notice("a", "company_key_limit", true),
      notice("b", "company_key_refused", true),
      {
        ...notice("c", "company_key_refused", true),
        provider_keeps_keys: true,
      },
      notice("d", "provider_key_limit"),
      { ...notice("e", "provider_key_limit"), nobody_can_reply: true },
      { ...notice("f", "provider_key_unanswered"), models: ["item", "other"] },
      notice("g", "provider_key_unanswered"),
      notice("h", "model_gone"),
      notice("i", "unknown_refusal"),
      { ...notice("j", "default_unanswered"), asks: false, key: null },
      notice("k", "model_gone", true),
    ];
    gateway.read.notices = all;
    await page.goto("/workspace/chats/new?settings=aiModels");
    const dialog = page.locator(".settings-navigation");
    const buttons = dialog.getByRole("button", {
      name: zh ? "重新检查" : "Check again",
    });
    await expect(buttons).toHaveCount(11);
    for (const large of [false, true]) {
      if (large)
        await page.addStyleTag({ content: "html{font-size:200% !important}" });
      const groups = dialog.getByRole("group").filter({
        has: page.getByRole("button", {
          name: zh ? "重新检查" : "Check again",
        }),
      });
      await expect(groups).toHaveCount(11);
      await expect(groups.first()).toHaveAccessibleName(/Relayco/);
      expect(
        await groups.evaluateAll(async (nodes) => {
          const elements = nodes.flatMap((node) => [
            node,
            ...node.querySelectorAll("button,a,p"),
          ]);
          const size = () =>
            JSON.stringify(
              elements.map((el) => [
                el.getBoundingClientRect(),
                el.scrollWidth,
              ]),
            );
          let frames = 0,
            last = size();
          while (frames < 15) {
            await new Promise(requestAnimationFrame);
            const next = size();
            frames = last === next ? frames + 1 : 0;
            last = next;
          }
          return elements
            .filter((el) => el.scrollWidth > el.clientWidth + 1)
            .map((el) => el.textContent);
        }),
      ).toEqual([]);
    }
    await buttons
      .first()
      .evaluate((el: HTMLElement) => el.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
    await expect(buttons).toHaveCount(10);
    const heading = dialog.getByRole("heading", { level: 1 });
    await expect(heading).toBeFocused();
    expect(
      await heading.evaluate(async (el) => {
        for (let i = 0; i < 15; i++) {
          await new Promise(requestAnimationFrame);
          if (document.activeElement !== el) return false;
        }
        return true;
      }),
    ).toBe(true);
  });
}
test("each dismissal belongs to an occurrence and account @phone", async ({
  page,
}) => {
  const { gateway } = await mock(page);
  const first = notice("alpha", "company_key_limit", true);
  const second = notice("beta", "company_key_limit", true);
  gateway.read.notices = [
    first,
    second,
    { ...notice("gamma", "default_unanswered"), asks: false },
  ];
  await page.goto("/workspace/chats/new");
  const open = page.getByRole("button", { name: "Open AI models" });
  await expect(open).toHaveCount(2);
  const dismiss = async () => {
    await page
      .getByRole("button", { name: /Dismiss.*Relayco/ })
      .first()
      .evaluate((el: HTMLElement) => el.focus({ preventScroll: true }));
    await page.keyboard.press("Enter");
  };
  await dismiss();
  await expect(open).toHaveCount(1);
  await expect(open).toBeFocused();
  await page.reload();
  await expect(open).toHaveCount(1);
  await dismiss();
  await expect(open).toHaveCount(0);
  const input = page.getByPlaceholder("Type your message");
  await expect(input).toBeFocused();
  expect(
    await input.evaluate(async (el) => {
      for (let i = 0; i < 15; i++) {
        await new Promise(requestAnimationFrame);
        if (document.activeElement !== el) return false;
      }
      return true;
    }),
  ).toBe(true);
  gateway.read.notices = [{ ...first, id: "new" }, second];
  await page.reload();
  await expect(open).toHaveCount(1);
  await open.first().press("Enter");
  await expect(
    page.getByRole("heading", { level: 1, name: "AI models" }),
  ).toBeVisible();
});
test("a member gets no administrative read or action @phone", async ({
  page,
}) => {
  const { gateway, reads } = await mock(page, false);
  gateway.read.notices = [notice("beta", "company_key_limit", true)];
  await page.route("**/api/models", (route) =>
    route.fulfill({ json: { models: [], token_usage: { enabled: false } } }),
  );
  await page.goto("/workspace/chats/new");
  // The development server starts every page with its synthetic admin.
  await expect(
    page.getByRole("button", { name: /Dismiss.*Relayco/ }),
  ).toBeVisible();
  const before = reads();
  await page.evaluate(() =>
    document.dispatchEvent(new Event("visibilitychange")),
  );
  await expect(page.getByTestId("model-availability")).toHaveText(
    "No AI model is set up here yet. Ask an administrator.",
  );
  await expect(page.getByText("Open AI models")).toHaveCount(0);
  expect(reads()).toBe(before);
});
