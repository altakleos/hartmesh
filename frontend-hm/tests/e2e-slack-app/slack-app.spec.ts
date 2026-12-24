import { test as base, type Page } from "@playwright/test";

import {
  type Browsing,
  Company,
  expect,
  type Pack,
  workspace,
} from "./company";

const test = base.extend<{ company: Company }>({
  company: async ({ browser, request, baseURL }, provide, test) => {
    const company = new Company(request, browser, baseURL!);
    await provide(company);
    if (test.status !== test.expectedStatus) {
      // Also while a request to the fixture still waits for the Gateway's end.
      const body = await company.gatewayLog();
      await test.attach("gateway.log", { body, contentType: "text/plain" });
    }
    await company.close();
  },
});

const PROVIDER = "Test Provider";
const HERE = "HartMesh is in your company's Slack.";
const STOPPED = "HartMesh can't be added to Slack right now.";
const ENDED = "HartMesh can't be used in Slack right now.";
const REMOVED = "HartMesh was removed in Slack, so nothing is answered.";
const DOWN = "Slack's messages do not arrive right now.";

const phone = { width: 360, height: 740 };

/** The page that says that Slack is on. */
async function isOn(dora: Browsing) {
  await expect(
    dora.text(dora.say("Slack is on.", "Slack 已开启。")),
  ).toBeVisible();
}
async function add(dora: Browsing) {
  await dora.button(dora.say("Add to Slack", "添加到 Slack")).click();
}
/** The row in the list says this, for whoever opens it by then. */
const tells = (dora: Browsing, text: string) =>
  expect
    .poll(async () => {
      await dora.list();
      return dora.row.innerText();
    })
    .toContain(text);
/** Everything a page of the settings says. */
const words = (page: Page) =>
  page.getByRole("dialog").filter({ visible: true }).last().innerText();

/** Somebody who is no administrator: not whose app it is, nor what to do about it. */
async function toldNothing(ana: Browsing) {
  const answer = ana.page.waitForResponse("**/api/channels/providers");
  await ana.mine();
  const told = await (await answer).text();
  await expect(ana.page.getByRole("dialog")).toContainText("Channels");
  const page = await words(ana.page);
  for (const text of [PROVIDER, "shared_app", "app-removed", "app-ended"])
    expect(told + page).not.toContain(text);
  expect(page).not.toMatch(
    /Details|Set up|Change setup|Add to Slack|Switch|Disconnect Slack|own Slack app/,
  );
}

/** What nobody may read: neither in a browser nor in the operator's log. */
async function nothingLeaked(company: Company, messages: string[]) {
  const { secrets, codes, log } = await company.secrets();
  const seen = company.seen.join("\n");
  expect(secrets.length).toBeGreaterThan(3);
  expect(log.length).toBeGreaterThan(1000);
  for (const secret of secrets) {
    expect(log.includes(secret), "a secret in the log").toBe(false);
    // The company's own keys are typed in one's own browser.
    if (!Object.values(company.ownKeys).includes(secret))
      expect(seen.includes(secret), "a secret in a browser").toBe(false);
  }
  for (const text of [...codes, ...messages])
    expect(log.includes(text), `${text} in the log`).toBe(false);
}

test("a new company adds the app with one button, and people write to it", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await dora.list();
  await expect(dora.row).toContainText("Not set up");
  await dora.row.getByRole("switch").click();
  await expect(
    dora.text("Slack opens. Press Allow, and that's it."),
  ).toBeVisible();
  // No key is asked for.
  await expect(dora.page.getByRole("dialog").getByRole("textbox")).toHaveCount(
    0,
  );
  await add(dora);
  await isOn(dora);
  await dora.page.reload();
  await isOn(dora);

  // What the page says to send is sent as it stands there, at once.
  await dora.button("Connect my account").click();
  const message = dora.text(/^connect [\w-]{22}$/).first();
  expect(await company.write("dora", await message.innerText())).toBe(1);
  await expect(dora.text("Connected: somebody.").first()).toBeVisible();

  const ana = await company.person("ana");
  await ana.connect();
  await company.become({ busy: true });
  await company.talk("dora", "Which jobs are on today?");
  await toldNothing(ana);
  await ana.page.goto("/workspace/chats/new");
  expect(
    await company.write("ana", "Who drives to the mill?", { channel: "C1" }),
  ).toBe(1);
  await expect
    .poll(() => company.answers("Who drives to the mill?"))
    .toEqual(["provider"]);

  // Slack sends it again, and somebody else's workspace is not ours.
  expect(
    await company.write("ana", "Who drives to the mill?", {
      channel: "C1",
      again: true,
    }),
  ).toBe(1);
  await company.write("ana", "A message from elsewhere", { team: "T9" });
  await company.talk("ana", "Is the saw back?");
  expect(await company.answers("Who drives to the mill?")).toHaveLength(1);
  expect(await company.answers("A message from elsewhere")).toEqual([]);

  // A restart: the same people, and nothing to do for anybody.
  await company.gateway("restart");
  await company.talk("dora", "Is the lathe free?");
  const { asked } = await company.state();
  expect(new Set(asked)).toEqual(
    new Set([
      "GET /status",
      "GET /slack/authorize",
      "POST /slack/token",
      "POST /slack/connections",
    ]),
  );
  await nothingLeaked(company, [
    "Which jobs are on today",
    "Who drives to the mill",
    "A message from elsewhere",
    "Is the saw back",
  ]);
});

test("without a tested app in the pack Slack is as in the release before", async ({
  company,
}) => {
  const looks: string[] = [];
  let dora: Browsing | undefined;
  const slack = async (pack: Pack) => {
    await company.start({ ...pack, keep: !!dora });
    dora ??= await company.person("dora");
    await dora.list();
    await dora.button("Set up: Slack").click();
    const field = dora.page.getByRole("textbox").first();
    const simple = dora.button("Add to Slack");
    await expect(field.or(simple)).toBeVisible();
    return words(dora.page);
  };
  looks.push(await slack({ shared: "absent" }));
  looks.push(await slack({ shared: { verified: null } }));
  // Tested, but something that adding it needs is missing here.
  looks.push(await slack({ missing: ["HARTMESH_SIGN_IN_SERVICE_SECRET"] }));
  expect(looks[1]).toBe(looks[0]);
  expect(looks[2]).toBe(looks[0]);
  expect(looks[0]).not.toContain("Add to Slack");
  await expect(dora!.page.getByRole("textbox").first()).toBeVisible();

  const tried = await slack({ shared: { verified: null }, verification: true });
  expect(tried).toContain("Add to Slack");
  expect(tried).toContain("Not tested yet");
  const tested = await slack({});
  expect(tested).toContain("Add to Slack");
  expect(tested).not.toContain("Not tested yet");
  expect(tested).toContain("Use your own Slack app instead");
  // Where the company's own app is not offered, nothing leads there.
  expect(await slack({ verified: null })).not.toContain("your own Slack app");
});

test("a company changes from its own app and back, and nobody is lost", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await company.ownApp(dora);
  const people = [dora];
  for (const name of ["ana", "ben", "cleo"] as const)
    people.push(await company.person(name));
  for (const one of people) await one.connect("own");
  await company.talk("ana", "What is left in the shed?", "own");

  // Asked, and cancelled at Slack: the old app went on all the time.
  await dora.open("Change setup");
  await expect(dora.text("Everyone stays connected")).toBeVisible();
  await dora.button("Switch").click();
  const question = dora.question("Switch to the simpler way?");
  await expect(question).toContainText(
    "Everyone stays connected. In each channel, type /invite @HartMesh once more.",
  );
  await dora.button("Cancel", question).click();
  await expect(question).toHaveCount(0);
  await company.become({ declines: true });
  await dora.button("Switch").click();
  await dora.confirm("Go on to Slack", question);
  await expect(
    dora.text("Slack was not added. You pressed Cancel there."),
  ).toBeVisible();
  await company.talk("ben", "Which door is open?", "own");

  // Allowed: the new app answers, and all four are still connected.
  await company.become({ declines: false });
  await dora.button("Switch").click();
  await dora.confirm("Go on to Slack", question);
  await isOn(dora);
  await expect
    .poll(async () => (await company.state()).own_line_up)
    .toBe(false);
  for (const one of people) expect(await one.accounts()).toEqual(["T1"]);
  await company.talk("ana", "Is the paint dry?");
  await company.talk("cleo", "When does the train leave?");

  // Back to the old app and once more over: its keys are gone for good.
  await dora.open();
  await expect(dora.text(HERE)).toBeVisible();
  await expect(dora.text("Workspace T1")).toBeVisible();
  await expect(dora.row).toHaveCount(0);
  await dora.button("Switch back").click();
  const back = dora.question("Switch back to your old Slack app?");
  await expect(back).toContainText("Everyone stays connected.");
  await dora.confirm("Switch back", back);
  await expect(dora.text(/Slack uses your own app again\./)).toBeVisible();
  await expect(dora.row).toContainText("4 accounts connected");
  await company.talk("ben", "Who has the ladder?", "own");
  await expect.poll(async () => (await company.state()).left).toEqual(["T1"]);

  await dora.open("Change setup");
  await dora.button("Switch").click();
  await dora.confirm("Go on to Slack", question);
  await isOn(dora);
  await dora.open();
  await dora.button("Remove its keys").click();
  await expect(dora.text("The keys of the old app are removed.")).toBeVisible();
  await dora.page.reload();
  await expect(dora.button("Use your own Slack app instead")).toBeVisible();
  await expect(dora.button("Switch back")).toHaveCount(0);
  await company.talk("dora", "Where is the van?");
  await nothingLeaked(company, ["Is the paint dry", "Who has the ladder"]);
});

test("another workspace is asked about before anything changes", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await company.ownApp(dora);
  const ana = await company.person("ana");
  await dora.connect("own");
  await ana.connect("own");
  await company.become({ workspace: workspace("T2", "Oak Works") });
  const question = dora.question("Use another Slack?");
  const go = async () => {
    await dora.open("Change setup");
    await dora.button("Switch").click();
    await dora.confirm(
      "Go on to Slack",
      dora.question("Switch to the simpler way?"),
    );
    await expect(question).toContainText(
      "Oak Works is not the Slack you used before. Everyone connects again.",
    );
  };

  await go();
  await company.talk("ana", "Is it raining?", "own");
  await dora.button("Cancel", question).click();
  await expect(question).toHaveCount(0);
  // The new app does not stay in a Slack that nobody uses it in.
  await expect.poll(async () => (await company.state()).left).toEqual(["T2"]);
  await company.talk("ana", "Is it still raining?", "own");
  expect(await ana.accounts()).toEqual(["T1"]);

  await go();
  await dora.confirm("Use Oak Works", question);
  await isOn(dora);
  expect(await ana.accounts()).toEqual([]);
  expect(await dora.accounts()).toEqual([]);
  await company.write("ana", "Does anybody hear me?", { team: "T2" });
  await ana.connect("provider", "T2");
  await company.talk("ana", "Now it works", "provider", "T2");
  expect(await company.answers("Does anybody hear me?")).toEqual([]);
});

test("what goes wrong on the way is said, and the next press goes on", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await dora.open("Set up");
  const exchanges = async () =>
    (await company.state()).asked.filter((path) => path === "POST /slack/token")
      .length;
  const says = async (text: string | RegExp, exchanged = 1) => {
    const before = await exchanges();
    // The same sentence can still stand there from the time before.
    const back = dora.page.waitForResponse("**/slack/app/return");
    await add(dora);
    await back;
    await expect(dora.text(text)).toBeVisible();
    expect(await exchanges()).toBe(before + exchanged);
    expect((await company.state()).posts).toEqual([]);
  };
  await company.become({ declines: true });
  await says("Slack was not added. You pressed Cancel there.", 0);
  await company.become({ declines: false, awaits_approval: true });
  await says("An owner of your Slack was asked.", 0);
  await company.become({ awaits_approval: false, workspace: null });
  await says("HartMesh can't be added to a whole Slack organisation.");
  await company.become({ workspace: workspace("T7"), taken: "T7" });
  await says("This Slack is already connected elsewhere.");
  await company.become({
    workspace: workspace("T1"),
    answer: { authorization_code: "503" },
  });
  await says(/Slack cannot be added right now, so nothing was changed\./);
  await expect(dora.text(new RegExp(`tell ${PROVIDER}`))).toBeVisible();
  // Slack said yes, and nobody heard it, though everybody waited.
  await company.become({
    answer: {},
    lost: ["authorization_code"],
    slow: { authorization_code: 2 },
  });
  await says(/Slack cannot be added right now, so nothing was changed\./);
  await company.become({ lost: [], slow: { authorization_code: 3 } });
  await add(dora);
  await isOn(dora);
  await company.become({ slow: {} });
  await dora.connect();
  await company.talk("dora", "Is anybody there?");
});

test("an app that is taken out in Slack is told and can be added again", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await dora.open("Set up");
  await add(dora);
  await isOn(dora);
  const ana = await company.person("ana");
  await ana.connect();
  await company.become({ removed: "T1" });
  await tells(dora, `${REMOVED} Open “Details” and add it again.`);
  await toldNothing(ana);

  await dora.open();
  await expect(
    dora.text(
      "HartMesh was removed in Slack. Add it again, and everything works as before.",
    ),
  ).toBeVisible();
  await add(dora);
  await isOn(dora);
  expect(await ana.accounts()).toEqual(["T1"]);
  await company.talk("ana", "Are we back?");

  // Once more while nothing arrives: Slack's word about it is lost.
  await company.become({ line_away: true, removed: "T1" });
  await tells(dora, DOWN);
  await toldNothing(ana);
  await company.become({ line_away: false });
  await tells(dora, REMOVED);
  await dora.open();
  await add(dora);
  await isOn(dora);
  await company.talk("ana", "Are we back again?");
});

test("a broken line answers every message once, or never", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await dora.open("Set up");
  await add(dora);
  await isOn(dora);
  await dora.connect();
  await company.talk("dora", "The first");

  // Broken at the worst moments, one after another.
  for (const [cut, text] of [
    ["before", "Cut before it was taken in"],
    ["during", "Cut while it was taken in"],
    ["after", "Cut after it was taken in"],
  ] as const) {
    await company.become({ cut });
    await company.talk("dora", text);
  }

  // Short: Slack's next try finds the line again.
  await company.become({ line_away: true });
  await company.write("dora", "During the short break", { wait: false });
  await new Promise((done) => setTimeout(done, 500));
  await company.become({ line_away: false });
  await company.answered("During the short break");

  // Long: the row says so, and what Slack gave up on is not answered later.
  await company.become({ line_away: true });
  expect(await company.write("dora", "During the long break")).toBeNull();
  await tells(dora, `${DOWN} Nothing needs to be done here`);
  await dora.open();
  await expect(dora.text(DOWN)).toBeVisible();
  await company.become({ line_away: false });
  await company.talk("dora", "After the long break");
  await dora.list();
  await expect(dora.row).not.toContainText(DOWN);

  // A Gateway that ends without a word, and one that takes over.
  await company.gateway("kill");
  // Slack's last try has to come after the start.
  await company.write("dora", "While nobody was there", {
    wait: false,
    pace: 0.08,
  });
  await company.gateway("start");
  await expect
    .poll(() => company.answers("While nobody was there"), { timeout: 40_000 })
    .toEqual(["provider"]);
  for (const text of ["The first", "After the long break"])
    expect(await company.answers(text)).toHaveLength(1);
  expect(await company.answers("During the long break")).toEqual([]);
  // The welcome, and for each of seven messages one note and one answer.
  expect((await company.state()).posts).toHaveLength(15);
  await nothingLeaked(company, ["During the long break", "The first"]);
});

test("disconnecting leaves Slack first, and changes nothing where that fails", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  await company.ownApp(dora);
  await dora.open("Change setup");
  await dora.button("Switch").click();
  await dora.confirm(
    "Go on to Slack",
    dora.question("Switch to the simpler way?"),
  );
  await isOn(dora);
  const ana = await company.person("ana");
  await ana.connect();

  await company.become({ answer: { leave: "503" } });
  await dora.open();
  await dora.button("Disconnect Slack").click();
  const question = dora.question("Disconnect Slack?");
  await expect(question).toContainText(
    "HartMesh leaves your company's Slack, and the connected account is disconnected.",
  );
  await expect(question).toContainText("The old app's keys are removed too.");
  await dora.confirm("Disconnect Slack", question);
  await expect(question.getByRole("alert")).toContainText(
    "Slack could not be disconnected right now, so nothing was changed.",
  );
  await company.talk("ana", "Still here?");
  expect(await ana.accounts()).toEqual(["T1"]);

  // Its answer is lost on the way back, and the page finds out what is true.
  await company.become({ answer: {} });
  company.losesAnswerOf = "/api/channels/slack/app";
  await dora.confirm("Disconnect Slack", question);
  await expect(question).toHaveCount(0);
  await expect(dora.row).toContainText("Not set up");
  await expect(dora.text("Slack is disconnected")).toBeVisible();
  expect(await ana.accounts()).toEqual([]);
  expect((await company.state()).left).toEqual(["T1"]);
  expect(await company.write("ana", "Is it gone?")).toBeNull();
});

test("a stopped app goes on for who has it, and an ended one for nobody", async ({
  company,
}) => {
  await company.start();
  const dora = await company.person("dora");
  const ana = await company.person("ana");

  // Without Slack: the company can still make an app of its own.
  await company.become({ word: "stopped" });
  await expect
    .poll(async () => {
      await dora.open("Set up");
      return words(dora.page);
    })
    .toContain("Bot token");
  await expect(dora.button("Add to Slack")).toHaveCount(0);

  // With a kept old app.
  await company.become({ word: "open" });
  await toldNothing(ana);
  await company.ownApp(dora);
  await toldNothing(ana);
  await dora.open("Change setup");
  await dora.button("Switch").click();
  await dora.confirm(
    "Go on to Slack",
    dora.question("Switch to the simpler way?"),
  );
  await isOn(dora);
  await ana.connect();
  await company.become({ word: "stopped" });
  await company.talk("ana", "Does it go on?");
  await toldNothing(ana);
  await dora.open();
  await expect(dora.text(HERE)).toBeVisible();

  await company.become({ word: "ended" });
  await tells(dora, `${ENDED} Every account is kept.`);
  await dora.open();
  await expect(dora.text(ENDED)).toBeVisible();
  await expect(dora.button("Switch back to your old app")).toBeVisible();
  expect(await company.write("ana", "Does it still go on?")).toBeNull();
  await toldNothing(ana);

  await company.become({ word: "open" });
  await company.talk("ana", "Is it back?");
  await dora.list();
  await expect(dora.row).toContainText("1 account connected");
  expect(await company.answers("Does it still go on?")).toEqual([]);

  // Who disconnects while it is stopped cannot add it for now.
  await company.become({ word: "stopped" });
  await dora.open();
  await dora.button("Disconnect Slack").click();
  await dora.confirm("Disconnect Slack", dora.question("Disconnect Slack?"));
  await expect(dora.row).toContainText("Not set up");
  await toldNothing(ana);
  await dora.open("Set up");
  await expect(dora.text(STOPPED)).toBeVisible();
  await expect(dora.text(`Ask ${PROVIDER} when it comes back.`)).toBeVisible();
  await expect(dora.button("Add to Slack")).toHaveCount(0);
});

test("the whole way in Chinese on a phone", async ({ company }) => {
  await company.start();
  const dora = await company.person("dora", true, () => phone);
  await dora.open("设置");
  await company.become({ awaits_approval: true });
  await add(dora);
  await expect(dora.text("已向贵公司 Slack 的所有者发出请求。")).toBeVisible();
  await company.become({ awaits_approval: false });
  await add(dora);
  await isOn(dora);
  await dora.connect();
  await company.talk("dora", "今天有哪些工作？");
  await dora.open();
  await expect(dora.text("HartMesh 已在贵公司的 Slack 中。")).toBeVisible();
  await dora.button("断开 Slack").click();
  const question = dora.question("断开 Slack？");
  await expect(question).toContainText(
    "HartMesh 将离开贵公司的 Slack，已连接的 1 个账号将断开连接。",
  );
  await dora.confirm("断开 Slack", question);
  await expect(dora.row).toContainText("未设置");
  expect(await dora.accounts()).toEqual([]);
});
