import { expect as shared, test as base, type Locator } from "@playwright/test";

import { CONNECTIONS } from "../e2e/utils/connections";
import { settled, sideways, SIZES } from "../e2e/utils/low-rows";
import { expectUncoveredFocus } from "../e2e/utils/uncovered-focus";
import { expectWholeTitle } from "../e2e/utils/whole-title";

import {
  Company,
  type Installation,
  type Person,
  type Settings,
} from "./provider-app";

// A page loaded from its address takes up to 5 seconds in WebKit.
const expect = shared.configure({ timeout: 15_000 });

const test = base.extend<{ company: Company }>({
  // Asks for the page so that it is still there when the company leaves.
  company: async ({ page: _page, request, baseURL }, provide) => {
    const company = new Company(request, baseURL!);
    await provide(company);
    await company.leave();
  },
});

test.use({ actionTimeout: 15_000 });

// The development server builds a page when it is first asked for, which can
// take longer than a walk waits: until then the page says "Loading…".
test.beforeAll(async ({ browser, request, baseURL }) => {
  test.setTimeout(180_000);
  const company = new Company(request, baseURL!);
  await company.start();
  const page = await browser.newPage({ baseURL });
  await company.browser(page, "dora");
  const memory = page.waitForResponse("**/api/memory/items*", {
    timeout: 150_000,
  });
  await page.goto(CONNECTIONS);
  await expect(
    page.getByRole("heading", { name: "Connections", exact: true }),
  ).toBeVisible({ timeout: 150_000 });
  await memory;
  await company.leave();
  await page.close();
});

const WORK = { email: "ana@example.test", org: "example.test" };
/** What the list says of a connection that works, and of a service without one. */
const WORKS = WORK.email;
const ABOUT = "Work with Fern Mail.";
const PRIVATE = { email: "kim@home.test" };
const SIMPLE = "People just sign in with Fennel.";
const OPEN = 'Open "Details".';
const LATER =
  "Signing in to Fern Mail does not work right now, so nothing was changed. Try again in a few minutes.";
const NOBODY = [/Set ?up/, /Client ID/, /Client secret/, /Return address/];

/** What the accessibility tree says; it stands in for a screen reader here. */
const DETAILS = `
- dialog "Fern Calendar and Fern Mail":
  - heading "Fern Calendar and Fern Mail" [level=2]
  - form "Fern Calendar and Fern Mail":
    - paragraph: Ready to use. People just sign in with Fennel.
    - paragraph: Private Fennel accounts
    - paragraph: Only work accounts can connect.
    - switch "Private Fennel accounts"
    - button "Trouble signing in?"
    - button "Use your own Fennel app instead"
  - button "Done"
  - button "Close"
`;
const DETAILS_ZH = `
- dialog "Fern Calendar和Fern Mail":
  - heading "Fern Calendar和Fern Mail" [level=2]
  - form "Fern Calendar和Fern Mail":
    - paragraph: 可以使用。大家只需使用 Fennel 登录。
    - paragraph: 私人 Fennel 账号
    - paragraph: 只有工作账号可以连接。
    - switch "私人 Fennel 账号"
    - button "登录遇到问题？"
    - button "改用自己的 Fennel 应用"
  - button "完成"
  - button "关闭"
`;
const OWN = `
- dialog "Fern Mail":
  - heading "Fern Mail" [level=2]
  - paragraph: Fern Mail
  - paragraph: /Connected as ana@example\\.test since .+/
  - paragraph: Work with Fern Mail.
  - paragraph: HartMesh reads mail.
  - button "Check"
  - paragraph: To let a synth use it, switch it on in that synth's settings.
  - button "Disconnect"
  - button "Done"
  - button "Close"
`;
const OWN_ZH = `
- dialog "Fern Mail":
  - heading "Fern Mail" [level=2]
  - paragraph: Fern Mail
  - paragraph: /自 .+ 起以 ana@example\\.test 连接/
  - paragraph: 使用 Fern Mail。
  - paragraph: HartMesh 读取邮件。
  - button "检查"
  - paragraph: 要让 Synth 使用这个连接，请在该 Synth 的设置中开启它。
  - button "断开连接"
  - button "完成"
  - button "关闭"
`;

async function connected(settings: Settings, again = false) {
  await expect(settings.status.filter({ hasText: "Fern Mail" })).toContainText(
    again ? "Fern Mail is connected again." : "Fern Mail is connected",
  );
}
async function connect(settings: Settings) {
  await settings.connect("Connect");
  await connected(settings);
}
async function connectCompany(settings: Settings) {
  await settings.openList("Company connections");
  await settings
    .button("Connect for the company: Fern Mail", settings.row())
    .click();
  await settings.button("Continue to Fern Mail").click();
  await expect(settings.list.getByRole("status")).toContainText(
    "Fern Mail is connected",
  );
}
async function switchApp(settings: Settings) {
  const window = await settings.app("Change setup");
  // Private accounts are nothing to decide with the company's own app.
  await expect(window.getByRole("switch")).toHaveCount(0);
  await settings.button("Switch", window).click();
  await expect(settings.list.getByRole("status")).toHaveText(
    "Done. People now just sign in with Fennel.",
  );
}

test("a new company switches a service on, and people just sign in", async ({
  page,
  browser,
  company,
}) => {
  await company.start({ off: true, cancels: true });
  const dora = await company.browser(page, "dora");
  await dora.openList("Services");
  await dora.row().getByRole("switch").click();
  await expect(dora.row().getByRole("switch")).toBeChecked();
  for (const words of NOBODY) await expect(dora.row()).not.toContainText(words);

  const second = await browser.newContext();
  const ana = await company.browser(await second.newPage(), "ana");
  await connect(ana);
  const { rows } = await company.state();
  expect(rows).toEqual({ ana: { id: rows.ana!.id, app: "provider" } });
  expect(await company.chat("ana")).toBeNull();
  await company.endAccess("ana");
  expect(await company.chat("ana")).toBeNull();
  expect((await company.state()).grants).toEqual([
    "authorization_code",
    "refresh_token",
  ]);

  // The access is refused, so the person signs in again on the same connection.
  await company.become({ answer: { refresh_token: "invalid_grant" } });
  await company.endAccess("ana");
  expect(await company.chat("ana")).toContain("needs reconnecting");
  await company.become({ answer: {} });
  await ana.connect("Reconnect");
  await connected(ana, true);
  expect((await company.state()).rows.ana!.id).toBe(rows.ana!.id);
  expect(await company.chat("ana")).toBeNull();

  const window = await ana.own();
  await ana.button("Disconnect", window).click();
  const question = ana.window("Disconnect Fern Mail?");
  // Nothing is cancelled at the vendor, and nothing else is claimed.
  await expect(question).not.toContainText("also asks");
  await ana.button("Disconnect", question).click();
  await expect(ana.button("Fern Mail")).toContainText(ABOUT);
  const stored = await company.stored();
  expect(stored).toContain('"locale"');
  await second.close();

  const { requests, secret_seen_at, rows: left } = await company.state();
  expect(left).toEqual({});
  expect(secret_seen_at).toEqual(["/fennel/token", "/status"]);
  expect(requests.vendor).toEqual([]);
  const paths = requests["sign-in service"].map((path) => path.split("?")[0]);
  expect(new Set(paths)).toEqual(
    new Set(["/status", "/fennel/authorize", "/fennel/token"]),
  );
  const read = company.seen.join("\n");
  const kept = await company.secrets();
  // The code and nothing else goes through the browser.
  expect(kept.codes).toHaveLength(2);
  expect(kept.secrets.length).toBeGreaterThan(3);
  for (const value of kept.secrets)
    for (const place of [read, stored, kept.log, kept.operator])
      expect(place.includes(value)).toBe(false);
  for (const code of kept.codes) {
    expect(stored + kept.log + kept.operator).not.toContain(code);
    expect(
      company.seen.filter((text) => text.includes(code)),
      "the return address, on both of its ways",
    ).toHaveLength(2);
  }
});

for (const [what, options] of [
  ["no app in the pack", { shared: false }],
  ["an app without its test day", { without: ["verified"] }],
  ["no address", { address: null }],
  ["no ID", { missing: ["HARTMESH_SIGN_IN_SERVICE_ID"] }],
  ["no secret", { missing: ["HARTMESH_SIGN_IN_SERVICE_SECRET"] }],
] satisfies [string, Installation][])
  test(`with ${what} the company sets up an app of its own`, async ({
    page,
    company,
  }) => {
    await company.start(options);
    const dora = await company.browser(page, "dora");
    const window = await dora.app("Set up");
    await expect(window.getByLabel("Client ID")).toBeVisible();
    await expect(window).not.toContainText("simple");
    await expect(window).not.toContainText(SIMPLE);
    expect(company.seen.join("\n")).not.toMatch(/"app":\{|sign_in_state/);
  });

test("an app without its test day can be tried where services are verified", async ({
  page,
  company,
}) => {
  await company.start({ without: ["verified"], verification: true });
  const dora = await company.browser(page, "dora");
  const window = await dora.app();
  await expect(window).toContainText(SIMPLE);
  await expect(window).toContainText("Not tested yet");
});

test("a company with its own app switches, and its people sign in again when it suits them", async ({
  page,
  browser,
  company,
}) => {
  test.slow();
  await company.start({ shared: false, own: true });
  const dora = await company.browser(page, "dora");
  await connectCompany(dora);
  const second = await browser.newContext();
  const ana = await company.browser(await second.newPage(), "ana");
  await connect(ana);
  const third = await browser.newContext();
  await connect(await company.browser(await third.newPage(), "ben"));
  const { rows } = await company.state();

  await company.start({ keep: true });
  expect((await company.state()).rows).toEqual(rows);
  await expect(await ana.own()).not.toContainText("new sign-in");
  await switchApp(dora);
  expect((await company.state()).rows).toEqual(rows);
  for (const holder of ["ana", "ben", "company"] as const) {
    await company.endAccess(holder);
    expect(await company.chat(holder)).toBeNull();
  }
  expect((await company.state()).grants).toEqual([]);

  await ana.open();
  await expect(ana.button("Fern Mail")).toContainText(
    "Works. Sign in again when it suits you",
  );
  await ana.connect("Sign in again");
  await connected(ana, true);
  expect((await company.state()).rows).toEqual({
    ...rows,
    ana: { id: rows.ana!.id, app: "provider" },
  });
  await company.endAccess("ana");
  expect(await company.chat("ana")).toBeNull();
  expect((await company.state()).grants).toEqual([
    "authorization_code",
    "refresh_token",
  ]);

  // The old app goes: two connections end with it, and the third notices nothing.
  const window = await dora.app();
  await expect(window).toContainText(
    "2 connections still use your old Fennel app.",
  );
  await dora.button("Remove the old app", window).click();
  const question = dora.window("Remove your old Fennel app?");
  await expect(question).toContainText("2 connections still use it.");
  await dora.button("Remove", question).click();
  await expect(dora.list.getByRole("status")).toHaveText(
    "Your old Fennel app is removed.",
  );
  await ana.open();
  await expect(ana.button("Fern Mail")).toHaveText(`Fern Mail${WORKS}`);
  await company.endAccess("ben");
  expect(await company.chat("ben")).toContain("needs reconnecting");
  expect(await company.chat("ana")).toBeNull();
  await second.close();
  await third.close();
});

const AGAIN = "Sign in again";

test("a connection whose old app is removed says that it stops, and then that it has stopped", async ({
  page,
  company,
}) => {
  test.slow();
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await connect(dora);
  await connectCompany(dora);
  await switchApp(dora);
  const { rows } = await company.state();
  const entry = dora.button("Fern Mail");
  const companys = async () => {
    await dora.openList("Company connections");
    return dora.row();
  };
  const stops = "Stops soon. Sign in again";

  // The old app is kept: nothing hurries.
  await dora.open();
  await expect(entry).toHaveText(
    "Fern MailWorks. Sign in again when it suits you",
  );

  const window = await dora.app();
  await dora.button("Remove the old app", window).click();
  await dora
    .button("Remove", dora.window("Remove your old Fennel app?"))
    .click();
  await expect(dora.list.getByRole("status")).toHaveText(
    "Your old Fennel app is removed.",
  );
  const asks = "Signing in to Fern Mail isn't available right now. Ask ";
  for (const word of ["open", "stopped"]) {
    await company.become({ word });
    const reads = async (sentence: string) => {
      const shown = dora.windows;
      await expect(shown).toContainText(sentence);
      await expect(
        shown.locator("svg.lucide-triangle-alert").first(),
      ).toBeVisible();
      await expect(shown).not.toContainText("Needs reconnecting");
      await expect(dora.button(AGAIN, shown)).toHaveCount(
        word === "open" ? 1 : 0,
      );
      if (word === "stopped") await expect(shown).toContainText(asks);
      else await expect(shown).not.toContainText(asks);
    };
    await dora.open();
    await expect(entry).toHaveText(`Fern Mail${stops}`);
    await expect(entry.locator("svg.lucide-triangle-alert")).toBeVisible();
    await entry.click();
    await reads(
      "The sign-in of Fern Mail was changed. This connection stops within about an hour. Sign in again; nothing else changes.",
    );
    const row = await companys();
    await expect(row).toContainText(stops);
    await dora.button("Details: Fern Mail", row).click();
    await reads(
      "The sign-in of Fern Mail was changed. This connection stops within about an hour. Sign in again with the company's account; nothing else changes.",
    );
  }
  await company.become({ word: "open" });
  for (const holder of ["dora", "company"] as const)
    expect(await company.chat(holder)).toBeNull();

  // The hour is over, and nobody has used them since.
  for (const holder of ["dora", "company"] as const)
    await company.endAccess(holder);
  await dora.open();
  await expect(entry).toHaveText("Fern MailNeeds reconnecting");
  await expect(await companys()).toContainText("Needs reconnecting");
  await dora.connect("Reconnect");
  await connected(dora, true);
  expect((await company.state()).rows).toEqual({
    ...rows,
    dora: { id: rows.dora!.id, app: "provider" },
  });
});

test("signing in again that comes to nothing leaves a working connection, and says so", async ({
  page,
  company,
}) => {
  test.slow();
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await connect(dora);
  await connectCompany(dora);
  await switchApp(dora);
  const { rows, holds } = await company.state();
  const still = "Nothing was changed. Fern Mail is still connected.";
  for (const [changes, after] of [
    [{ declines: true }, ""],
    [
      { declines: false, person: PRIVATE },
      " kim@home.test is a private Fennel account. Choose a work account. Or allow private accounts: open Details at Fern Mail under Services.",
    ],
    [
      { person: WORK, answer: { authorization_code: "invalid_grant" } },
      " Fern Mail did not finish the sign-in. If it happens again, check the setup of Fern Mail under Services. Fern Mail said: invalid_grant: A made-up reason.",
    ],
  ] as const) {
    await company.become(changes);
    await dora.open();
    await dora.button("Fern Mail").click();
    await dora.button(AGAIN, dora.window()).click();
    await expect(dora.status.filter({ hasText: "Fern Mail" })).toHaveText(
      still + after,
    );
    await expect(dora.button("Fern Mail")).toBeFocused();

    await dora.openList("Company connections");
    const act = dora.button(`${AGAIN}: Fern Mail`, dora.row());
    await act.click();
    await dora.button("Continue to Fern Mail").click();
    await expect(dora.list.getByRole("status")).toHaveText(still + after);
    await expect(act).toBeFocused();
  }
  // Not one token was replaced, and what was there works and renews.
  const after = await company.state();
  expect([after.rows, after.holds]).toEqual([rows, holds]);
  for (const holder of ["dora", "company"] as const) {
    expect(await company.chat(holder)).toBeNull();
    await company.endAccess(holder);
    expect(await company.chat(holder)).toBeNull();
  }
});

test("a new chat during an outage is told which connection it cannot reach, and has it again by itself", async ({
  page,
  browser,
  company,
}) => {
  await company.start();
  const dora = await company.browser(page, "dora");
  await connectCompany(dora);
  const context = await browser.newContext();
  await connect(await company.browser(await context.newPage(), "ana"));
  await company.become({ lost: ["refresh_token"] });
  await company.endAccess("ana");
  const { tools, told } = await company.newChat("ana");
  expect(tools.filter((name) => name.startsWith("my_"))).toEqual([]);
  expect(tools).not.toEqual([]);
  expect(told).toContain("- Fern Mail (the person's own)");
  expect(told).not.toContain("- Fern Mail (the company's)");
  for (const words of [
    "cannot be reached right now",
    "works again by itself",
    "Do not tell them to reconnect it",
    "without saying so",
  ])
    expect(told).toContain(words);
  await company.become({ lost: [] });
  const next = await company.newChat("ana");
  expect(next.told).toBe("");
  expect(next.tools.some((name) => name.startsWith("my_"))).toBe(true);
  await context.close();
});

test("an old app that nobody uses is removed without a word to anybody", async ({
  page,
  company,
}) => {
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await switchApp(dora);
  const window = await dora.app();
  await expect(window).toContainText("Nobody uses your old Fennel app");
  await dora.button("Remove the old app", window).click();
  const question = dora.window("Remove your old Fennel app?");
  await expect(question).toContainText("Nobody uses it any more.");
  await dora.button("Remove", question).click();
  await expect(dora.list.getByRole("status")).toHaveText(
    "Your old Fennel app is removed.",
  );
  await expect(
    dora.button("Use your own Fennel app instead", await dora.app()),
  ).toBeVisible();
});

test("an app of its own takes the company's sign-ins once it is saved, and not before", async ({
  page,
  company,
}) => {
  await company.start();
  const dora = await company.browser(page, "dora");
  const instead = async () => {
    await dora
      .button("Use your own Fennel app instead", await dora.app())
      .click();
    return dora.window(/^Set up /);
  };
  const steps = await instead();
  await steps.getByLabel("Client ID").fill("fennel-app");
  await dora.button("Back to the simple way", steps).click();
  await connect(dora);
  expect((await company.state()).rows.dora!.app).toBe("provider");

  const form = await instead();
  await form.getByLabel("Client ID").fill("fennel-app");
  await form.getByLabel("Client secret").fill("fennel-app-secret");
  await dora.button("Save", form).click();
  await expect(dora.button("Change setup: Fern Mail")).toBeVisible();
  // Whoever is connected goes on, and the next sign-in uses the new app.
  await company.endAccess("dora");
  expect(await company.chat("dora")).toBeNull();
  await dora.connect("Sign in again");
  await connected(dora, true);
  expect((await company.state()).rows.dora!.app).toBe("own");
});

test("a switch that is refused changes nothing, a slow one is waited for, and a lost answer is read again", async ({
  page,
  company,
}) => {
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await company.become({ lost: ["status"] });
  const window = await dora.app("Change setup");
  const act = window.getByRole("button", { name: /^Switch/ });
  await act.click();
  await expect(window.getByRole("alert")).toContainText(
    "does not work right now, so nothing was changed.",
  );
  await company.become({ lost: [], state: "stopped" });
  await act.click();
  await expect(window.getByRole("alert")).toContainText(
    "isn't available right now",
  );
  await company.become({ state: "open", slow: { status: 2 } });
  // On a busy machine the click itself may return after the wait is over.
  await Promise.all([expect(act).toHaveText("Switching…"), act.click()]);
  await expect(dora.list.getByRole("status")).toHaveText(
    "Done. People now just sign in with Fennel.",
  );

  await company.start({ own: true });
  company.losesAnswerOf = "/api/connections/clients/fennel/app";
  await switchApp(dora);
  expect(company.losesAnswerOf).toBeNull();
});

for (const [what, changes, text, forAdmin] of [
  ["answers 503", { answer: { authorization_code: "503" } }, LATER],
  [
    "does not know the installation",
    { answer: { authorization_code: "401" } },
    LATER,
  ],
  ["says nothing", { lost: ["authorization_code"] }, LATER],
  [
    "refuses the person",
    { answer: { authorization_code: "invalid_grant" } },
    "Fern Mail did not finish the sign-in, so nothing was connected. Press Connect again.",
    "Fern Mail was not connected. Fern Mail did not finish the sign-in, so nothing was connected. If it happens again, check the setup of Fern Mail under Services. Fern Mail said: invalid_grant: A made-up reason.",
  ],
  [
    "says that the person declined",
    { declines: true },
    "You did not allow HartMesh to use Fern Mail, so nothing was connected.",
    "Fern Mail was not connected. You did not allow HartMesh to use Fern Mail, so nothing was connected. Press Connect again if you want to.",
  ],
] satisfies [string, object, string, string?][])
  test(`signing in while the service ${what}`, async ({ browser, company }) => {
    await company.start();
    await company.become(changes);
    for (const person of ["ana", "dora"] as const) {
      const context = await browser.newContext();
      const settings = await company.browser(await context.newPage(), person);
      await settings.connect("Connect");
      const said = settings.page
        .getByRole("alert")
        .or(settings.status)
        .filter({ hasText: "Fern Mail" });
      if (person === "dora" && forAdmin)
        await expect(said).toHaveText(forAdmin);
      else await expect(said).toContainText(text);
      expect((await said.textContent())!.includes("tell your")).toBe(
        person === "dora" && text === LATER,
      );
      await context.close();
    }
    expect((await company.state()).rows).toEqual({});
  });

test("renewing while the service has a fault keeps the connection, unless the person is refused", async ({
  page,
  company,
}) => {
  await company.start();
  const ana = await company.browser(page, "ana");
  await connect(ana);
  await company.endAccess("ana");
  for (const changes of [
    { answer: { refresh_token: "503" } },
    { answer: { refresh_token: "401" } },
    { answer: {}, lost: ["refresh_token"] },
  ]) {
    await company.become(changes);
    const refused = await company.chat("ana");
    expect(refused).toContain("cannot be reached right now");
    expect(refused).toContain("do not tell the person to reconnect it");
    await ana.open();
    await expect(ana.button("Fern Mail")).toHaveText(`Fern Mail${WORKS}`);
  }
  await company.become({ lost: [] });
  expect(await company.chat("ana")).toBeNull();
  await company.become({ answer: { refresh_token: "invalid_grant" } });
  await company.endAccess("ana");
  expect(await company.chat("ana")).toContain("needs reconnecting");
  await ana.open();
  await expect(ana.button("Fern Mail")).toContainText("Needs reconnecting");
});

test("one administrator switches while the other saves the company's own app", async ({
  page,
  browser,
  company,
}) => {
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await connect(dora);
  const context = await browser.newContext();
  const erin = await company.browser(await context.newPage(), "erin");
  const [mine, hers] = [
    await dora.app("Change setup"),
    await erin.app("Change setup"),
  ];
  await hers.getByLabel("Client secret").fill("fennel-app-secret");
  await company.become({ slow: { status: 1 } });
  await Promise.all([
    dora.button("Switch", mine).click(),
    erin.button("Save", hers).click(),
  ]);
  await expect(hers).toHaveCount(0);
  await expect(mine).toHaveCount(0);
  await Promise.all([dora.openList("Services"), erin.openList("Services")]);
  const holds = dora.button(/^(Details|Change setup): Fern Mail$/);
  const name = await holds.getAttribute("aria-label");
  await expect(erin.button(name ?? (await holds.innerText()))).toBeVisible();
  // Whichever holds, the connection still has its app.
  await company.endAccess("dora");
  expect(await company.chat("dora")).toBeNull();
  await context.close();
});

test("after the service's address changed, nothing made at the old one is sent to the new one", async ({
  page,
  company,
}) => {
  await company.start();
  const ana = await company.browser(page, "ana");
  await connect(ana);
  const { rows } = await company.state();
  await company.endAccess("ana");
  await company.start({ keep: true, address: "https://moved.example.test" });
  expect(await company.chat("ana")).toContain("needs reconnecting");
  expect((await company.state()).grants).toEqual([]);
  await expect(await ana.own()).toContainText("changed where it is reached");
  await ana.connect("Reconnect");
  await connected(ana, true);
  expect((await company.state()).rows).toEqual(rows);
  expect((await company.state()).grants).toEqual(["authorization_code"]);
});

test("while the provider's app is stopped or ended everybody reads so, and nobody is asked to reconnect", async ({
  page,
  browser,
  company,
}) => {
  test.slow();
  await company.start();
  const people: Partial<Record<Person, Settings>> = {
    dora: await company.browser(page, "dora"),
  };
  await connectCompany(people.dora!);
  for (const person of ["ana", "ben"] as const)
    people[person] = await company.browser(
      await (await browser.newContext()).newPage(),
      person,
    );
  const { dora, ana, ben } = people as Record<Person, Settings>;
  await connect(ana);
  const calm = (settings: Settings) =>
    expect(settings.page.locator("body")).not.toContainText(
      /Needs reconnecting/i,
    );
  const line = async (settings: Settings, words: string) => {
    await settings.open();
    await expect(settings.button("Fern Mail")).toContainText(words);
    await calm(settings);
  };
  /** The administrator's three pages: the company's connections, Services and Details. */
  const pages = async (connection: string, service: string, app: string) => {
    await dora.openList("Company connections");
    await expect(dora.row()).toContainText(connection);
    await calm(dora);
    await dora.openList("Services");
    await expect(dora.row()).toContainText(`${service} ${OPEN}`);
    await calm(dora);
    await dora.button("Details: Fern Mail", dora.row()).click();
    await expect(dora.windows).toContainText(app);
    await calm(dora);
  };

  await company.become({ word: "stopped" });
  expect(await company.chat("ana")).toBeNull();
  await line(ana, WORKS);
  await line(ben, "Not available right now");
  await pages(
    WORKS,
    "New sign-ins are stopped for now.",
    "Whoever is connected stays connected.",
  );

  await company.become({ word: "ended" });
  for (const holder of ["ana", "company"] as const)
    expect(await company.chat(holder)).toContain("isn't available right now");
  await line(ana, "Not available right now");
  await line(ben, "Not available right now");
  await expect(await ana.own()).toContainText("It is kept.");
  await pages(
    "Not available right now",
    "Nobody can use it right now.",
    "Every connection is kept.",
  );

  // Open again, and nobody signs in anew. A service that says nothing is no news.
  await company.become({ word: "open", lost: ["status"] });
  await ben.connect("Connect");
  await expect(ben.window().getByRole("alert")).toHaveText(LATER);
  for (const holder of ["ana", "company"] as const)
    expect(await company.chat(holder)).toBeNull();
  await line(ana, WORKS);
  await company.become({ lost: [] });
  await connect(ben);
  for (const settings of [ana, ben]) await settings.page.context().close();
});

test("a company that kept its old app is not touched when the provider's one ends", async ({
  page,
  company,
}) => {
  await company.start({ own: true });
  const dora = await company.browser(page, "dora");
  await connect(dora);
  await switchApp(dora);
  await company.become({ word: "ended" });
  await company.endAccess("dora");
  expect(await company.chat("dora")).toBeNull();
  const window = await dora.app();
  await dora.button("Use your old Fennel app again", window).click();
  await expect(dora.list.getByRole("status")).toHaveText(
    "Done. People sign in with your own Fennel app again.",
  );
});

test("private accounts connect only while an administrator allows them", async ({
  page,
  browser,
  company,
}) => {
  test.slow();
  await company.start();
  const dora = await company.browser(page, "dora");
  const context = await browser.newContext();
  const ben = await company.browser(await context.newPage(), "ben");
  const refusal = ben.page
    .getByRole("alert")
    .or(ben.status)
    .filter({ hasText: "private" });
  const toggle = async (allowed: boolean) => {
    const window = await dora.app();
    await window.getByRole("switch").click();
    if (!allowed) {
      const question = dora.window("Allow only work accounts?");
      await expect(question).toContainText("1 private Fennel account");
      await dora.button("Allow only work accounts", question).click();
      await expect(question).toHaveCount(0);
    }
    await expect(window.getByRole("switch")).toBeChecked({ checked: allowed });
  };

  await company.become({ person: PRIVATE });
  await ben.connect("Connect");
  await expect(refusal).toContainText(
    "kim@home.test is a private Fennel account.",
  );
  expect((await company.state()).rows).toEqual({});

  await toggle(true);
  // Nobody uses one yet, so switching it off is done without a question.
  const flip = dora.windows.getByRole("switch");
  for (const allowed of [false, true]) {
    await flip.click();
    await expect(flip).toBeChecked({ checked: allowed });
    await expect(flip).not.toHaveAttribute("aria-disabled", "true");
    await expect(dora.windows).toHaveCount(1);
  }
  await connect(ben);
  expect(await company.chat("ben")).toBeNull();
  await toggle(false);
  expect(await company.chat("ben")).toContain("private");
  await ben.open();
  await expect(ben.button("Fern Mail")).toContainText(
    "Private accounts are not allowed",
  );
  await ben.connect("Use a work account");
  await expect(refusal).toBeVisible();
  // Allowed again, it works without another sign-in.
  await toggle(true);
  expect(await company.chat("ben")).toBeNull();
  await toggle(false);

  await company.become({ person: WORK });
  await ben.connect("Use a work account");
  await connected(ben, true);
  expect(await company.chat("ben")).toBeNull();
  await context.close();
});

for (const zh of [false, true])
  test(`everything is read and done by keyboard at every size, Chinese ${zh}`, async ({
    page,
    company,
  }) => {
    test.slow();
    const say = (en: string, cn: string) => (zh ? cn : en);
    const dora = await company.browser(page, "dora", zh);
    const enter = async (control: Locator) => {
      await expect(control).toBeEnabled();
      await control.focus();
      await page.keyboard.press("Enter");
    };
    const window = dora.windows.last();
    const fits = async () => {
      await settled(window);
      await expectWholeTitle(window);
      await expectUncoveredFocus(window);
      expect(await sideways(window)).toBeLessThanOrEqual(1);
    };
    for (const [width, height] of SIZES) {
      await company.start({ off: true });
      await page.setViewportSize({ width, height });
      await page.goto(CONNECTIONS);
      await enter(dora.button(say("Services", "服务")));
      const flip = dora.row().getByRole("switch");
      await flip.focus();
      await page.keyboard.press("Space");
      await expect(flip).toBeChecked();
      const details = dora.button(
        say("Details: Fern Mail", "详情：Fern Mail"),
        dora.row(),
      );
      await enter(details);
      await expect(window).toMatchAriaSnapshot(zh ? DETAILS_ZH : DETAILS);
      await fits();
      await page.keyboard.press("Escape");
      await expect(window).toHaveCount(0);
      const large = await page.addStyleTag({
        content: "html{font-size:200%!important}",
      });
      await enter(details);
      await fits();
      await page.keyboard.press("Escape");
      await expect(window).toHaveCount(0);
      await expect(details).toBeFocused();
      expect(await sideways(dora.list)).toBeLessThanOrEqual(1);
      await large.evaluate((style) => (style as HTMLElement).remove());

      // The administrator's own account, without leaving the keyboard.
      await page.goto(CONNECTIONS);
      await enter(dora.button("Fern Mail"));
      await enter(dora.button(say("Connect", "连接"), dora.window()));
      await expect(dora.status.filter({ hasText: "Fern Mail" })).toContainText(
        say("Fern Mail is connected as", "Fern Mail 已"),
      );
      await enter(dora.button("Fern Mail"));
      await expect(window).toMatchAriaSnapshot(zh ? OWN_ZH : OWN);
      await fits();
    }
  });

test("a pack that names no claim has no switch for private accounts", async ({
  page,
  company,
}) => {
  await company.start({ without: ["work_account_claim"] });
  await company.become({ person: PRIVATE });
  const dora = await company.browser(page, "dora");
  await expect((await dora.app()).getByRole("switch")).toHaveCount(0);
  await connect(dora);
});
