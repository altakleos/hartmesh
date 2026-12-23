import {
  expect as shared,
  test,
  type Locator,
  type Page,
} from "@playwright/test";

import type {
  Connections,
  ServiceView,
} from "../../src/core/connections/types";
import {
  adminService,
  connection,
  memberService,
  withdrawn,
} from "../fixtures/connection-rows";

import { connections, CONNECTIONS, listPage } from "./utils/connections";
import {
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
// The longest walks take 25 seconds in WebKit on two processors.
test.describe.configure({ timeout: 60_000 });
// The page loaded again after a sign-in can take longer than 5 seconds there.
const expect = shared.configure({ timeout: 15_000 });

const SERVICE = "https://accounts.example.com/authorize";
const LONG = "Invoices of the workshop, the warehouse and the office together";
const ACCOUNT = `${Array(3).fill("office-of-the-workshop").join(".")}@example.test`;

const working = (id: string, changes: Partial<ServiceView> = {}) =>
  adminService(id, 1, { company: connection(), ...changes });

/** Enough services that a low window has to be scrolled to the next one. */
const others = () =>
  [
    "sample-board",
    "sample-calendar",
    "sample-crm",
    "sample-desk",
    "sample-notes",
    "sample-pay",
  ].map((id) => adminService(id, 0));

async function open(page: Page, zh = false) {
  await page.goto(CONNECTIONS);
  const name = zh ? "公司连接" : "Company connections";
  const entry = page.getByRole("button", { name, exact: true });
  await entry.scrollIntoViewIfNeeded();
  await pressControl(page, entry);
  const list = listPage(page);
  await expect(list.getByRole("listitem").first()).toBeVisible();
  await settled(list);
  return list;
}

/** The button in the title, at a desk and on a phone. */
const back = (page: Page) =>
  page.getByRole("button", { name: "Back to Settings", exact: true });

const act = (within: Locator, name: string) =>
  within.getByRole("button", { name, exact: true });

for (const [width, height] of SIZES)
  for (const zh of [false, true])
    test(`@workspace-smoke the company's connections stand in low rows at ${width} px, Chinese ${zh}`, async ({
      page,
      isMobile,
    }) => {
      test.skip(isMobile !== width < 768, "The other kind of screen");
      await page.setViewportSize({ width, height });
      const gone = withdrawn("sample-board", 1, {
        company: connection({ state: "no-longer-offered" }),
      });
      await connections(
        page,
        [
          working("sample-mail", {
            name: LONG,
            company: connection({
              state: "needs-reconnect",
              state_reason: "token-refused",
            }),
          }),
          working("sample-calendar", {
            company: connection({ account_label: ACCOUNT }),
          }),
          adminService("sample-crm", 0),
          adminService("sample-pay", 0),
          working("sample-notes", {
            status: "off",
            company: connection({ state: "switched-off" }),
          }),
          gone,
        ],
        { zh },
      );
      const list = await open(page, zh);
      const account = list.getByText(ACCOUNT, { exact: true });
      const touch = await page.evaluate(
        () => innerWidth < 768 || matchMedia("(pointer: coarse)").matches,
      );
      for (const large of [false, true]) {
        if (large)
          await page.addStyleTag({
            content: "html{font-size:200%!important}",
          });
        for (const name of [
          LONG,
          "Sample Calendar",
          "Sample CRM",
          "Sample Pay",
          "Sample Notes",
          "sample-board",
        ])
          await expectLowRow(lowRow(list, page, name), touch);
        expect(await sideways(list)).toBeLessThanOrEqual(1);
        // A long account wraps instead of being cut.
        expect(
          await account.evaluate((element) => {
            const style = getComputedStyle(element);
            return [
              element.scrollWidth - element.clientWidth <= 1 ||
                style.display === "inline",
              style.textOverflow,
              style.whiteSpace,
            ];
          }),
        ).toEqual([true, "clip", "normal"]);
      }
    });

for (const [width, height] of [
  [320, 568],
  [1280, 800],
] as const)
  test(`@workspace-smoke Details fits large text and the keyboard at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height });
    await connections(page, [
      working("sample-mail", {
        company: connection({ account_label: ACCOUNT, agent_count: 2 }),
      }),
    ]);
    const list = await open(page);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const details = act(list, "Details: Sample Mail");
    await details.press("Enter");
    const window = page.getByRole("dialog", {
      name: "Sample Mail",
      exact: true,
    });
    await expect(window).toContainText("Connected by you on Dec 3, 2026.");
    await expect(window).toContainText(`Company account: ${ACCOUNT}`);
    for (const name of ["Check", "Done", "Disconnect"])
      await expectPressableTarget(act(window, name), width < 768 ? 44 : 36);
    expect(await sideways(window)).toBeLessThanOrEqual(1);
    await page.keyboard.press("Escape");
    await expect(window).toHaveCount(0);
    await expect(details).toBeFocused();
  });

for (const [width, height] of [
  [320, 568],
  [1280, 800],
] as const)
  test(`@workspace-smoke a long name covers no control of a window at ${width} px`, async ({
    page,
    isMobile,
  }) => {
    test.skip(isMobile !== width < 768, "The other kind of screen");
    await page.setViewportSize({ width, height });
    await connections(page, [
      adminService("sample-calendar", 0, { name: LONG }),
      working("sample-mail", { name: `${LONG} 2` }),
      adminService("sample-reach", 0, { name: `${LONG} 3` }),
    ]);
    const list = await open(page);
    await page.addStyleTag({ content: "html{font-size:200%!important}" });
    const window = async (from: Locator, link: string, name: string) => {
      await act(from, link).press("Enter");
      const opened = page.getByRole("dialog", { name, exact: true });
      await expect(opened).toBeVisible();
      await settled(opened);
      await expectUncoveredFocus(opened);
      expect(await sideways(opened)).toBeLessThanOrEqual(1);
      await expectWholeTitle(opened);
      return opened;
    };
    await window(
      list,
      `Connect for the company: ${LONG}`,
      `Connect ${LONG} for the company?`,
    );
    await page.keyboard.press("Escape");
    await window(
      list,
      `Enter key: ${LONG} 3`,
      `Connect ${LONG} 3 for the company with a key`,
    );
    await page.keyboard.press("Escape");
    const details = await window(list, `Details: ${LONG} 2`, `${LONG} 2`);
    await window(details, "Disconnect", `Disconnect ${LONG} 2?`);
  });

for (const before of ["nothing", "a reload", "Back and Forward"])
  test(`@workspace-smoke after disconnecting, the notice is seen and the row has the focus, after ${before}`, async ({
    page,
  }) => {
    const reach = working("sample-reach", {
      name: "Sample Zone",
      disconnect_note: undefined,
      company: connection({ method: "key" }),
    });
    const state = await connections(page, [...others(), reach]);
    state.onChange = async (route) => {
      reach.company = null;
      await route.fulfill({ json: { revoked: null } });
      return true;
    };
    await page.setViewportSize({
      width: page.viewportSize()!.width,
      height: 480,
    });
    const list = await open(page);
    // Each shows the page again, from the address and from history.
    if (before !== "nothing") {
      if (before === "a reload") await page.reload();
      else {
        await page.goBack();
        await expect(list).toHaveCount(0);
        await page.goForward();
      }
      await expect(list.getByRole("listitem").first()).toBeVisible();
      await settled(list);
    }
    const details = act(list, "Details: Sample Zone");
    await details.scrollIntoViewIfNeeded();
    await pressControl(page, details);
    const window = page.getByRole("dialog", {
      name: "Sample Zone",
      exact: true,
    });
    // One window over the page, not a window over a window.
    await expect(page.locator('[data-slot="dialog-content"]')).toHaveCount(2);
    await act(window, "Disconnect").scrollIntoViewIfNeeded();
    await pressControl(page, act(window, "Disconnect"));
    const question = page.getByRole("dialog", {
      name: "Disconnect Sample Zone?",
    });
    const note =
      "The key itself goes on working at Sample Zone. If nothing else uses it, delete it in your company's Sample Zone account.";
    await expect(question).toContainText(note);
    await pressControl(page, act(question, "Disconnect"));
    await expect(question).toHaveCount(0);
    await expect(window).toHaveCount(0);
    const notice = list.getByRole("status").filter({ hasText: note });
    await expect(notice).toBeInViewport({ ratio: 1 });
    await expect(act(list, "Enter key: Sample Zone")).toBeFocused();
    expect(state.calls.map(({ path, method }) => [path, method])).toEqual([
      ["/api/connections/sample-reach", "DELETE"],
    ]);
  });

/** The service's own page, and the way back from it with what came of it. */
async function signIn(
  page: Page,
  state: Awaited<ReturnType<typeof connections>>,
  finish: () => Connections["returned"],
) {
  state.onChange = async (route) => {
    await route.fulfill({ json: { authorize_url: SERVICE } });
    return true;
  };
  const origin = new URL(page.url()).origin;
  await page.route(SERVICE, (route) =>
    route.fulfill({
      contentType: "text/html",
      body: '<title>Sample sign-in</title><a href="/finish">Finish</a>',
    }),
  );
  await page.route("https://accounts.example.com/finish", async (route) => {
    state.view.returned = finish();
    const { return_to } = state.calls.at(-1)!.body as { return_to: string };
    const back = new URL(return_to, origin);
    back.searchParams.set("connection_return", "1");
    await route.fulfill({
      contentType: "text/html",
      body: `<script>location.replace(${JSON.stringify(back.href)})</script>`,
    });
  });
}

const mailOutcome = (outcome: string): Connections["returned"] => ({
  service_id: "sample-mail",
  scope: "company",
  outcome,
  detail: null,
});

for (const [outcome, notice, link, leave] of [
  ["connected", "Sample Zone is connected.", "Details: Sample Zone", "Back"],
  [
    "declined",
    "Sample Zone was not connected.",
    "Connect for the company: Sample Zone",
    "Close",
  ],
] as const)
  for (const before of ["nothing", "a reload"])
    test(`@workspace-smoke the list shows a company sign-in that ended ${outcome}, and ${leave} works after it, after ${before}`, async ({
      page,
      isMobile,
    }) => {
      // The service stands last in a list that has to be scrolled.
      const mail = adminService("sample-mail", 0, { name: "Sample Zone" });
      const state = await connections(page, [...others(), mail]);
      await page.setViewportSize({
        width: page.viewportSize()!.width,
        height: 480,
      });
      const list = await open(page);
      if (before === "a reload") {
        await page.reload();
        await expect(list.getByRole("listitem").first()).toBeVisible();
        await settled(list);
      }
      await signIn(page, state, () => {
        if (outcome === "connected") mail.company = connection();
        return mailOutcome(outcome);
      });
      const connect = act(list, "Connect for the company: Sample Zone");
      await connect.scrollIntoViewIfNeeded();
      await pressControl(page, connect);
      const question = page.getByRole("dialog", {
        name: "Connect Sample Zone for the company?",
      });
      await act(question, "Continue to Sample Zone").press("Enter");
      await expect(page).toHaveURL(SERVICE);
      await page.getByRole("link", { name: "Finish" }).click();

      await expect(
        list.getByRole("status").filter({ hasText: notice }),
      ).toBeInViewport({ ratio: 1 });
      await expect(act(list, link)).toBeFocused();
      await expect(page).toHaveURL(
        /settings=connections&connections_page=company$/,
      );
      const asked = state.calls.length;

      if (leave === "Back") await page.goBack();
      else await back(page).press("Enter");
      await expect(list).toHaveCount(0);
      await expect(
        page.getByRole("heading", { name: "For the company" }),
      ).toBeVisible();
      await expect(page.getByText(notice)).toHaveCount(0);
      const settings = page.getByRole("dialog");
      await page.goBack();
      if (isMobile) {
        // A phone has the list of the sections in between.
        await expect(
          page.getByRole("heading", { name: "For the company" }),
        ).toHaveCount(0);
        await expect(settings).toBeVisible();
        await page.goBack();
      }
      await expect(settings).toHaveCount(0);
      expect(new URL(page.url()).pathname).toBe("/workspace/chats/new");
      expect(state.calls).toHaveLength(asked);
    });

test("@workspace-smoke a late outcome leaves an open set-up alone and stands on the page", async ({
  page,
}) => {
  const state = await connections(page, [
    adminService("sample-mail", 1, { company: connection() }),
  ]);
  state.view.returned = mailOutcome("connected");
  let tell!: () => void;
  const told = new Promise<void>((resolve) => (tell = resolve));
  await page.route("**/api/connections?returned=1", async (route) => {
    await told;
    await route.fallback();
  });
  await page.goto(CONNECTIONS + "&connection_return=1");
  const services = page.getByRole("button", { name: "Services", exact: true });
  await services.scrollIntoViewIfNeeded();
  await pressControl(page, services);
  const list = listPage(page);
  await expect(list.getByRole("switch").first()).toBeVisible();
  await settled(list);
  await pressControl(page, act(list, "Change setup: Sample Mail"));
  const setup = page.getByRole("dialog", { name: /^Set up/ });
  const secret = setup.getByLabel("Client secret");
  await secret.fill("test-only");
  tell();
  await expect(page).toHaveURL(
    /settings=connections&connections_page=services$/,
  );
  await expect(secret).toHaveValue("test-only");
  await act(setup, "Cancel").press("Enter");
  await expect(setup).toHaveCount(0);
  await back(page).press("Enter");
  await expect(list).toHaveCount(0);
  await expect(
    page.getByRole("status").filter({ hasText: "Sample Mail is connected." }),
  ).toBeVisible();
  await act(page.getByRole("dialog"), "Close").press("Enter");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  // The entry under the page may still bear the sign-in's mark, which the
  // product takes off in its own time.
  await expect(page).toHaveURL(
    /\/workspace\/chats\/new(\?connection_return=1)?$/,
  );
});

test("@workspace-smoke a page loaded again after the return tells nothing twice", async ({
  page,
}) => {
  const mail = adminService("sample-mail", 0);
  const state = await connections(page, [mail]);
  const list = await open(page);
  await signIn(page, state, () => {
    mail.company = connection();
    return mailOutcome("connected");
  });
  await act(list, "Connect for the company: Sample Mail").press("Enter");
  await act(
    page.getByRole("dialog", { name: "Connect Sample Mail for the company?" }),
    "Continue to Sample Mail",
  ).press("Enter");
  await expect(page).toHaveURL(SERVICE);
  await page.getByRole("link", { name: "Finish" }).click();
  await expect(act(list, "Details: Sample Mail")).toBeFocused();
  await page.reload();
  // The page is shown again, without what was told before.
  await expect(act(list, "Details: Sample Mail")).toBeVisible();
  await expect(page.getByText("Sample Mail is connected.")).toHaveCount(0);
  // Back leads to Connections, not to the service's site.
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "For the company" }),
  ).toBeVisible();
  await expect(list).toHaveCount(0);
  await act(page.getByRole("dialog"), "Close").press("Enter");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
  expect(state.calls).toHaveLength(1);
});

test("@workspace-smoke whoever lost the role meanwhile reads the refusal and sees no company list", async ({
  page,
}) => {
  const state = await connections(page, [adminService("sample-mail", 0)]);
  const list = await open(page);
  await signIn(page, state, () => {
    state.view.administrator = false;
    state.view.services = [memberService("sample-mail")];
    return mailOutcome("not-administrator");
  });
  await act(list, "Connect for the company: Sample Mail").press("Enter");
  await act(
    page.getByRole("dialog", { name: "Connect Sample Mail for the company?" }),
    "Continue to Sample Mail",
  ).press("Enter");
  await expect(page).toHaveURL(SERVICE);
  await page.getByRole("link", { name: "Finish" }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: "Sample Mail was not connected." }),
  ).toBeVisible();
  await expect(list).toHaveCount(0);
  await expect(
    page.getByRole("heading", { name: "For the company" }),
  ).toHaveCount(0);
});

test("@workspace-smoke Reconnect in Details asks above it, and Back closes one window at a time, also after a reload", async ({
  page,
}) => {
  await connections(page, [
    working("sample-mail", {
      company: connection({
        state: "needs-reconnect",
        state_reason: "token-refused",
      }),
    }),
  ]);
  const details = page.getByRole("dialog", {
    name: "Sample Mail",
    exact: true,
  });
  const question = page.getByRole("dialog", {
    name: "Connect Sample Mail for the company?",
  });
  const ask = async () => {
    const list = await open(page);
    await act(list, "Details: Sample Mail").press("Enter");
    const main = act(details, "Reconnect");
    await expectPressableTarget(main, 36);
    await main.press("Enter");
    await expect(question).toBeVisible();
    return { list, main };
  };
  await ask();
  await page.reload();
  await expect(question).toHaveCount(0);
  const { list, main } = await ask();
  await page.goBack();
  await expect(question).toHaveCount(0);
  await expect(details).toBeVisible();
  await expect(main).toBeFocused();
  await page.goBack();
  await expect(details).toHaveCount(0);
  await expect(list).toBeVisible();
  await expect(act(list, "Details: Sample Mail")).toBeFocused();
  await page.goBack();
  await expect(list).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Company connections", exact: true }),
  ).toBeVisible();
});
