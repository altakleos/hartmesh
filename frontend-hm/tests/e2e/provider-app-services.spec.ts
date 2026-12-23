import { expect, test, type Locator, type Page } from "@playwright/test";

import type { ProviderApp } from "../../src/core/connections/types";
import { adminService, appService } from "../fixtures/connection-rows";

import { connections, CONNECTIONS, listPage } from "./utils/connections";
import {
  atEverySize,
  expectLowRow,
  lowRow,
  settled,
  sideways,
  SIZES,
} from "./utils/low-rows";
import { expectPressableTarget, pressControl } from "./utils/pressable-target";
import { expectUncoveredFocus } from "./utils/uncovered-focus";
import { expectWholeTitle } from "./utils/whole-title";

test.use({ timezoneId: "UTC" });

const BOTH = "Sample Calendar and Sample Mail";
const FAILED = "Could not save the change. Try again.";
type Answer = "done" | "refused" | "lost";

const rows = (app: Partial<ProviderApp>) => [
  appService("sample-mail", 5, app),
  appService("sample-calendar", 3, app, { status: "off" }),
  adminService("sample-notes", 0),
];

/** A company whose server does what its administrator asks, unless told otherwise. */
async function company(page: Page, start: Partial<ProviderApp>, zh = false) {
  let app = start;
  const state = await connections(page, rows(app), { zh });
  const server = {
    calls: state.calls,
    next: "done" as Answer,
    reason: undefined as string | undefined,
    /** Holds the next answer until it is let go. */
    held: null as Promise<void> | null,
    become(changes: Partial<ProviderApp>) {
      app = { ...app, ...changes };
      state.view = { ...state.view, services: rows(app) };
    },
  };
  state.onChange = async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (!url.pathname.includes("/clients/")) return false;
    await server.held;
    if (server.next === "refused") {
      await route.fulfill({
        status: server.reason ? 409 : 500,
        json: { reason: server.reason },
      });
      return true;
    }
    const body = request.postDataJSON() as {
      use?: ProviderApp["in_use"];
      allowed?: boolean;
    } | null;
    const accounts = { number: 0, by: null, at: null };
    if (url.pathname.endsWith("/app")) server.become({ in_use: body!.use });
    else if (url.pathname.endsWith("/private-accounts"))
      server.become({
        private_accounts: {
          ...accounts,
          ...app.private_accounts,
          allowed: body!.allowed!,
        },
      });
    else if (request.method() === "DELETE")
      server.become({ in_use: "provider", own_app: false, own_connections: 0 });
    else server.become({ in_use: "own", own_app: true });
    if (server.next === "lost") {
      await route.abort();
      return true;
    }
    if (request.method() === "DELETE") await route.fulfill({ status: 204 });
    else {
      const now = state.view.services[0]!.setup!;
      await route.fulfill({
        json: {
          client_key: now.client_key,
          app: now.app,
          private_accounts: now.app!.private_accounts,
          ...(!url.pathname.endsWith("/app") && { client_id: now.client_id }),
        },
      });
    }
    return true;
  };
  await page.goto(CONNECTIONS);
  const entry = page.getByRole("button", {
    name: zh ? "服务" : "Services",
    exact: true,
  });
  await entry.scrollIntoViewIfNeeded();
  await pressControl(page, entry);
  const list = listPage(page);
  await expect(list.getByRole("switch").first()).toBeVisible();
  await settled(list);
  return { list, server };
}

const link = (list: Locator, name: string | RegExp) =>
  lowRow(list, list.page(), "Sample Mail").getByRole("button", { name });
/** The windows over the list: Settings is one of its own. */
const windows = (page: Page) =>
  page.locator(
    '[data-slot="dialog-content"]:not(:has([data-connections-page]))',
  );
async function open(list: Locator, label: RegExp, name: string) {
  const page = list.page();
  await pressControl(page, link(list, label));
  const window = page.getByRole("dialog", { name, exact: true });
  await expect(window).toBeVisible();
  await settled(window);
  await expect(window.getByRole("heading")).toBeFocused();
  return window;
}
const button = (inside: Locator, name: string) =>
  inside.getByRole("button", { name, exact: true });

async function expectFits(window: Locator, touch: boolean) {
  await settled(window);
  await expectWholeTitle(window);
  await expectUncoveredFocus(window);
  for (const act of [
    ...(await window.getByRole("button").all()),
    ...(await window.getByRole("switch").all()),
  ]) {
    await act.evaluate((part) => part.scrollIntoView({ block: "center" }));
    await expectPressableTarget(act, touch ? 44 : 36);
  }
  expect(await sideways(window)).toBeLessThanOrEqual(1);
}

for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke the windows about the app fit at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      test.slow();
      await page.setViewportSize({ width, height });
      const say = (en: string, cn: string) => (zh ? cn : en);
      const { list, server } = await company(
        page,
        {
          own_app: true,
          own_connections: 8,
          tested: false,
          private_accounts: { allowed: true, number: 2, by: null, at: null },
        },
        zh,
      );
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      if (width === 320)
        await page.addStyleTag({
          content: "html{font-size:200%!important}",
        });
      await expectLowRow(lowRow(list, page, "Sample Mail"), touch);
      const close = async (name: string) => {
        await windows(page)
          .last()
          .getByRole("button", { name, exact: true })
          .press("Enter");
      };
      const details = link(list, say("Details: Sample Mail", "详情："));
      await details.press("Enter");
      const window = windows(page).first();
      const trouble = window.getByRole("button", {
        name: say("Trouble signing in?", "登录遇到问题？"),
      });
      await trouble.press("Enter");
      await expect(trouble).toHaveAttribute("aria-expanded", "true");
      await expectFits(window, touch);
      // The questions stand over it, one at a time.
      await window.getByRole("switch").press("Space");
      await expect(windows(page)).toHaveCount(2);
      await expectFits(windows(page).last(), touch);
      await close(say("Cancel", "取消"));
      await expect(windows(page)).toHaveCount(1);
      await window
        .getByRole("button", { name: say("Remove the old app", "移除旧应用") })
        .press("Enter");
      await expect(windows(page)).toHaveCount(2);
      await expectFits(windows(page).last(), touch);
      await close(say("Cancel", "取消"));
      await expect(windows(page)).toHaveCount(1);
      await close(say("Done", "完成"));
      await expect(windows(page)).toHaveCount(0);

      const reload = async (changes: Partial<ProviderApp>) => {
        server.become(changes);
        await page.evaluate(() => dispatchEvent(new Event("visibilitychange")));
      };
      await reload({ state: "ended" });
      const row = lowRow(list, page, "Sample Mail");
      await expect(row).toContainText(
        say(
          'Nobody can use it right now. Open "Details".',
          "目前无人可以使用。请打开“详情”。",
        ),
      );
      await expectLowRow(row, touch);
      await details.press("Enter");
      await expectFits(window, touch);
      await close(say("Done", "完成"));
      await expect(windows(page)).toHaveCount(0);

      await reload({ state: "open", in_use: "own" });
      await link(list, say("Change setup", "更改设置")).press("Enter");
      await expect(window).toContainText(
        say("Everyone stays connected.", "所有人保持连接。"),
      );
      await expectFits(window, touch);
    });

for (const zh of [false, true])
  test(`the steps of an own app and a stopped app with the old one kept fit at every size, Chinese ${zh}`, async ({
    page,
  }) => {
    test.slow();
    const say = (en: string, cn: string) => (zh ? cn : en);
    const { list, server } = await company(page, {}, zh);
    const window = windows(page);
    const details = link(list, say("Details: Sample Mail", "详情："));
    const done = button(window, say("Done", "完成"));
    // A window decides as it opens how its title stands, so each size opens it anew.
    await atEverySize(page, async (touch) => {
      await details.press("Enter");
      await button(
        window,
        say(
          "Use your own Sample Suite app instead",
          "改用自己的 Sample Suite 应用",
        ),
      ).press("Enter");
      const back = button(
        window,
        say("Back to the simple way", "返回简单方式"),
      );
      await expect(back).toBeVisible();
      await expectFits(window, touch);
      await back.press("Enter");
      await done.press("Enter");
      await expect(window).toHaveCount(0);
    });

    server.become({ own_app: true, state: "stopped" });
    await page.evaluate(() => dispatchEvent(new Event("visibilitychange")));
    await expect(lowRow(list, page, "Sample Mail")).toContainText(
      say("New sign-ins are stopped for now.", "目前暂停新的登录。"),
    );
    await atEverySize(page, async (touch) => {
      await details.press("Enter");
      await expect(
        button(
          window,
          say(
            "Use your old Sample Suite app again",
            "重新使用旧的 Sample Suite 应用",
          ),
        ),
      ).toBeVisible();
      await expectFits(window, touch);
      await done.press("Enter");
      await expect(window).toHaveCount(0);
    });
  });

test("@workspace-smoke switching is said where it is pressed, and then on the list", async ({
  page,
}) => {
  const { list, server } = await company(page, {
    in_use: "own",
    own_connections: 8,
  });
  const form = await open(list, /^Change setup/, `Set up ${BOTH}`);
  const act = form.getByRole("button", { name: /^Switch/ });
  const before = await act.boundingBox();
  let release!: () => void;
  server.held = new Promise((resolve) => (release = resolve));
  server.next = "refused";
  server.reason = "sign-in-unreachable";
  await pressControl(page, act);
  await expect(act).toHaveText("Switching…");
  await expect(act).toBeFocused();
  await pressControl(page, act);
  release();
  await expect(form.getByRole("alert")).toHaveText(
    /^Signing in to Sample Suite does not work right now, so nothing was changed\./,
  );
  expect(server.calls).toHaveLength(1);
  // The same point presses it again.
  await expect(act).toBeFocused();
  expect(await act.boundingBox()).toEqual(before);
  server.next = "done";
  await pressControl(page, act);
  await expect(windows(page)).toHaveCount(0);
  await expect(list.getByRole("status")).toHaveText(
    "Done. People now just sign in with Sample Suite.",
  );
  await expect(link(list, "Details: Sample Mail")).toBeFocused();
});

test("@workspace-smoke a switch whose answer is lost is done", async ({
  page,
}) => {
  const { list, server } = await company(page, { in_use: "own" });
  const form = await open(list, /^Change setup/, `Set up ${BOTH}`);
  server.next = "lost";
  await pressControl(page, button(form, "Switch"));
  await expect(windows(page)).toHaveCount(0);
  await expect(list.getByRole("status")).toHaveText(
    "Done. People now just sign in with Sample Suite.",
  );
  await expect(link(list, "Details: Sample Mail")).toBeFocused();
});

test("@workspace-smoke the steps of an own app stand in the same window, and Back leaves it once", async ({
  page,
}) => {
  const { list, server } = await company(page, {});
  const window = await open(list, /^Details/, BOTH);
  await pressControl(
    page,
    button(window, "Use your own Sample Suite app instead"),
  );
  const form = page.getByRole("dialog", { name: `Set up ${BOTH}` });
  await expect(form.getByRole("heading")).toBeFocused();
  await expect(windows(page)).toHaveCount(1);
  await pressControl(page, button(form, "Back to the simple way"));
  await expect(window.getByRole("heading")).toBeFocused();
  await pressControl(
    page,
    button(window, "Use your own Sample Suite app instead"),
  );
  await expect(form).toBeVisible();
  await page.goBack();
  await expect(windows(page)).toHaveCount(0);
  await expect(list).toBeVisible();
  await expect(link(list, "Details: Sample Mail")).toBeFocused();
  expect(server.calls).toEqual([]);

  // Finished, the company's own app is the one in use.
  await open(list, /^Details/, BOTH);
  await pressControl(
    page,
    button(window, "Use your own Sample Suite app instead"),
  );
  await form.getByLabel("Client ID").fill("new-id");
  await form.getByLabel("Client secret").fill("test-only");
  await pressControl(page, button(form, "Save"));
  await expect(windows(page)).toHaveCount(0);
  await expect(link(list, "Change setup: Sample Mail")).toBeFocused();
});

test("@workspace-smoke the old app is removed after a question, by keyboard, and one step back leaves the list", async ({
  page,
}) => {
  const { list, server } = await company(page, {
    own_app: true,
    own_connections: 8,
  });
  const details = link(list, "Details: Sample Mail");
  await details.focus();
  await page.keyboard.press("Enter");
  const window = page.getByRole("dialog", { name: BOTH, exact: true });
  await expect(window.getByRole("heading")).toBeFocused();
  const remove = button(window, "Remove the old app");
  await remove.focus();
  await page.keyboard.press("Enter");
  const question = page.getByRole("dialog", {
    name: "Remove your old Sample Suite app?",
  });
  await expect(button(question, "Cancel")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(question).toHaveCount(0);
  await expect(remove).toBeFocused();
  expect(server.calls).toEqual([]);

  await page.keyboard.press("Enter");
  server.next = "refused";
  const confirm = button(question, "Remove");
  await confirm.focus();
  await page.keyboard.press("Enter");
  await expect(question.getByRole("alert")).toHaveText(FAILED);
  await expect(confirm).toBeFocused();
  server.next = "done";
  await page.keyboard.press("Enter");
  await expect(windows(page)).toHaveCount(0);
  await expect(list.getByRole("status")).toHaveText(
    "Your old Sample Suite app is removed.",
  );
  await expect(details).toBeFocused();
  await page.goBack();
  await expect(list).toHaveCount(0);
  await expect(page).toHaveURL(/settings=connections/);
});

for (const [act, question, confirm, reason, said] of [
  [
    "Remove the old app",
    "Remove your old Sample Suite app?",
    "Remove",
    "app-in-use",
    "People sign in with your own Sample Suite app again, so it was not removed.",
  ],
  [
    "Private Sample Suite accounts",
    "Allow only work accounts?",
    "Allow only work accounts",
    undefined,
    FAILED,
  ],
] as const)
  test(`@workspace-smoke the row keeps what was refused when the old app is back in use: ${question}`, async ({
    page,
  }) => {
    const { list, server } = await company(page, {
      own_app: true,
      own_connections: 8,
      private_accounts: { allowed: true, number: 1, by: null, at: null },
    });
    const window = await open(list, /^Details/, BOTH);
    await pressControl(
      page,
      window
        .getByRole("button", { name: act })
        .or(window.getByRole("switch", { name: act })),
    );
    const asked = page.getByRole("dialog", { name: question });
    await expect(asked).toBeVisible();
    await settled(asked);
    server.become({ in_use: "own" });
    server.next = "refused";
    server.reason = reason;
    await pressControl(page, button(asked, confirm));
    await expect(windows(page)).toHaveCount(0);
    const change = link(list, "Change setup: Sample Mail");
    await expect(change).toBeFocused();
    const alert = lowRow(list, page, "Sample Mail").getByRole("alert");
    await expect(alert).toHaveText(said);
    // It stays until something else is done here.
    await page.waitForTimeout(300);
    await expect(alert).toHaveText(said);
    await expect(change).toBeFocused();
  });

test("@workspace-smoke the switch for private accounts keeps its place and the focus", async ({
  page,
}) => {
  const { list, server } = await company(page, {});
  const window = await open(list, /^Details/, BOTH);
  const flip = window.getByRole("switch", {
    name: "Private Sample Suite accounts",
  });
  const before = await flip.boundingBox();
  server.next = "refused";
  await pressControl(page, flip);
  await expect(window.getByRole("alert")).toHaveText(FAILED);
  expect(await flip.boundingBox()).toEqual(before);
  server.next = "done";
  await pressControl(page, flip);
  await expect(flip).toHaveAttribute("aria-checked", "true");
  await expect(
    window.getByRole("paragraph").getByText("Any Sample Suite account"),
  ).toBeVisible();
  await expect(window.getByRole("alert")).toHaveCount(0);
  await expect(flip).toBeFocused();
  expect(await flip.boundingBox()).toEqual(before);
  await expect(windows(page)).toHaveCount(1);

  server.become({
    private_accounts: { allowed: true, number: 1, by: null, at: null },
  });
  await page.evaluate(() =>
    globalThis.dispatchEvent(new Event("visibilitychange")),
  );
  const question = page.getByRole("dialog", {
    name: "Allow only work accounts?",
  });
  await expect(async () => {
    await expect(flip).not.toHaveAttribute("aria-disabled", "true");
    await pressControl(page, flip);
    await expect(question).toBeVisible({ timeout: 1000 });
  }).toPass();
  await expect(question).toContainText(
    "1 private Sample Suite account is connected.",
  );
  await pressControl(page, button(question, "Allow only work accounts"));
  await expect(question).toHaveCount(0);
  await expect(flip).toHaveAttribute("aria-checked", "false");
  await expect(flip).toBeFocused();
});

test("@workspace-smoke while the provider's app is stopped, the old one is back with one press", async ({
  page,
}) => {
  const { list, server } = await company(page, { own_app: true });
  const window = await open(list, /^Details/, BOTH);
  await pressControl(page, button(window, "Remove the old app"));
  await expect(windows(page)).toHaveCount(2);
  // It stops while the question stands: nobody could sign in again.
  server.become({ state: "stopped" });
  await page.evaluate(() => dispatchEvent(new Event("visibilitychange")));
  await expect(windows(page)).toHaveCount(1);
  await expect(window.getByRole("heading")).toBeFocused();
  await expect(button(window, "Remove the old app")).toHaveCount(0);
  await expect(window).toContainText("Ask ");
  await settled(window);
  server.next = "refused";
  const act = button(window, "Use your old Sample Suite app again");
  const before = await act.boundingBox();
  await pressControl(page, act);
  await expect(window.getByRole("alert")).toHaveText(FAILED);
  await expect(act).toBeFocused();
  expect(await act.boundingBox()).toEqual(before);
  server.next = "done";
  await pressControl(page, act);
  await expect(windows(page)).toHaveCount(0);
  await expect(list.getByRole("status")).toHaveText(
    "Done. People sign in with your own Sample Suite app again.",
  );
  await expect(link(list, "Change setup: Sample Mail")).toBeFocused();
});
