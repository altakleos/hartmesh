import {
  type APIRequestContext,
  type Browser,
  type BrowserContext,
  expect as shared,
  type Locator,
  type Page,
  type Route,
} from "@playwright/test";

import { pressConfirm } from "../e2e/utils/pressable-target";

/** Every Gateway here is a real one, on a machine that also builds the pages. */
export const expect = shared.configure({ timeout: 20_000 });

const FIXTURE = `http://127.0.0.1:${process.env.SLACK_APP_FIXTURE_PORT ?? "3917"}/fixture`;
const LIST = "/workspace/chats/new?settings=channels&chat_app=company";
const MINE = "/workspace/chats/new?settings=channels";

/** Who works here, and as whom in Slack. Dora administers. */
const PEOPLE = { dora: "U1", ana: "U2", ben: "U3", cleo: "U4" } as const;
export type Person = keyof typeof PEOPLE;
export type App = "own" | "provider";

/** The operator's pack and settings. */
export interface Pack {
  shared?: { verified: string | null } | "absent";
  /** The test day of the company's own app; null where it is not offered. */
  verified?: string | null;
  missing?: string[];
  verification?: boolean;
}
/** What the sign-in service, Slack and the person there do from now on. */
export interface Outside {
  word?: "open" | "stopped" | "ended";
  declines?: boolean;
  awaits_approval?: boolean;
  workspace?: { id: string; name: string } | null;
  own_team?: string;
  /** This workspace belongs to another installation. */
  taken?: string;
  /** An owner of this workspace takes the app out there. */
  removed?: string;
  answer?: Partial<Record<string, "503" | "401" | "workspace taken">>;
  lost?: string[];
  slow?: Record<string, number>;
  line_away?: boolean;
  own_line_away?: boolean;
  /** Slack puts off the next message that is posted for a second. */
  busy?: boolean;
  /** Where the line breaks at the next message. */
  cut?: "before" | "during" | "after";
}
interface State {
  posts: { app: App; team: string; channel: string; text: string }[];
  tries: Record<string, number | null>;
  workspaces: Record<string, string>;
  left: string[];
  asked: string[];
  own_line_up: boolean;
}

export const workspace = (team: string, name = `Workspace ${team}`) => ({
  id: team,
  name,
});

/** One made-up company with a Gateway of its own. */
export class Company {
  /** Every address, body and answer of the product that a browser saw. */
  readonly seen: string[] = [];
  /** The next request to this path is done, and its answer never arrives. */
  losesAnswerOf: string | null = null;
  private signer = 0;
  private keys: Record<string, string> = {};
  private readonly contexts: BrowserContext[] = [];

  constructor(
    private readonly outside: APIRequestContext,
    private readonly browser: Browser,
    private readonly baseURL: string,
  ) {}

  private async post<Answer>(path: string, data: object = {}) {
    const reply = await this.outside.post(`${FIXTURE}/${path}`, {
      data,
      timeout: 90_000,
    });
    expect(reply.ok(), `${path}: ${await reply.text()}`).toBe(true);
    return (await reply.json()) as Answer;
  }

  /** A new company, or with `keep` its next start with another pack. */
  async start(pack: Pack & { keep?: boolean } = {}) {
    const here = await this.post<{
      signer: number;
      keys: Record<string, string>;
    }>("company", pack);
    this.signer = here.signer;
    this.keys = here.keys;
  }
  gateway(act: "stop" | "kill" | "start" | "restart") {
    return this.post(`gateway/${act}`);
  }
  become(changes: Outside) {
    return this.post("outside", changes);
  }
  async state() {
    return (await (await this.outside.get(`${FIXTURE}/state`)).json()) as State;
  }
  async secrets() {
    return (await (await this.outside.get(`${FIXTURE}/secrets`)).json()) as {
      codes: string[];
      secrets: string[];
      log: string;
    };
  }
  /** What the Gateway wrote, for the report of a failure; it never adds one of its own. */
  async gatewayLog() {
    try {
      return (await this.secrets()).log;
    } catch (reason) {
      return `The Gateway's log could not be read: ${String(reason)}`;
    }
  }

  /** Writes in Slack: which of Slack's tries was taken in, null for none. */
  async write(
    person: Person,
    text: string,
    options: {
      app?: App;
      team?: string;
      channel?: string;
      again?: boolean;
      /** How long Slack's minutes last, in minutes. */
      pace?: number;
      wait?: boolean;
    } = {},
  ) {
    const user = PEOPLE[person];
    const { taken } = await this.post<{ taken: number | null }>("write", {
      user,
      channel: user.replace("U", "D"),
      text,
      ...options,
    });
    return taken;
  }
  /** Whose bot answered, once for each answer. */
  async answers(text: string) {
    return (
      (await this.state()).posts
        // The first answer also says how to go on.
        .filter((post) => post.text.split("\n")[0] === `You asked: ${text}`)
        .map((post) => post.app)
    );
  }
  /** Once, by the provider's app. If not, it says which tries were taken in, and what the Gateway wrote. */
  async answered(text: string) {
    try {
      await expect.poll(() => this.answers(text)).toEqual(["provider"]);
    } catch (reason) {
      const { tries } = await this.state();
      const { log } = await this.secrets();
      throw new Error(
        `${String(reason)}\n\nSlack's tries: ${JSON.stringify(tries)}\n\nThe Gateway:\n${log.slice(-20_000)}`,
      );
    }
  }
  /** Somebody asks and is answered once, by this app. */
  async talk(person: Person, text: string, app: App = "provider", team = "T1") {
    // A new app begins some moments after the page says that it is on.
    await expect
      .poll(() => this.write(person, text, { app, team, again: false }))
      .not.toBeNull();
    await expect.poll(() => this.answers(text)).toEqual([app]);
  }

  /** This person's browser, signed in. */
  async person(name: Person, zh = false, viewport?: Page["viewportSize"]) {
    const context = await this.browser.newContext({
      baseURL: this.baseURL,
      ...(viewport && { viewport: viewport() }),
    });
    this.contexts.push(context);
    const data = {
      email: `${name}@example.com`,
      password: "made-up-password-1234",
    };
    const auth = "/api/v1/auth/";
    const reply = await context.request.post(
      auth + (name === "dora" ? "initialize" : "register"),
      { data },
    );
    if (!reply.ok()) {
      await context.clearCookies();
      const again = await context.request.post(`${auth}login/local`, {
        form: { username: data.email, password: data.password },
      });
      expect(again.ok(), await again.text()).toBe(true);
    }
    await context.addCookies([
      { name: "locale", value: zh ? "zh-CN" : "en-US", url: this.baseURL },
    ]);
    const page = await context.newPage();
    // Slack's own page answers at once with what the person does there.
    await page.route("https://sign-in.example.test/**", async (route) => {
      const { pathname, search } = new URL(route.request().url());
      const reply = await this.outside.get(
        `http://127.0.0.1:${this.signer}${pathname}${search}`,
        { maxRedirects: 0 },
      );
      expect(reply.status()).toBe(302);
      const back = new URL(reply.headers().location!);
      expect(back.origin).toBe("https://app.example.test");
      this.seen.push(route.request().url(), back.href);
      await this.onward(route, this.baseURL + back.pathname + back.search);
    });
    await page.route("**/api/channels/**", async (route) => {
      const { pathname } = new URL(route.request().url());
      if (pathname !== this.losesAnswerOf) return route.fallback();
      this.losesAnswerOf = null;
      await route.fetch();
      await route.abort();
    });
    page.on("response", (answer) => {
      const asked = answer.request();
      if (!new URL(asked.url()).pathname.startsWith("/api/")) return;
      this.seen.push(asked.url(), asked.postData() ?? "");
      void answer.text().then(
        (text) => this.seen.push(text),
        () => undefined, // A redirect has none, nor has a page that is left.
      );
    });
    return new Browsing(page, this, name, zh);
  }
  private onward(route: Route, address: string) {
    return route.fulfill({
      contentType: "text/html",
      body: `<script>location.replace(${JSON.stringify(address)})</script>`,
    });
  }

  /** The company sets up its own app, as with the release before. */
  async ownApp(dora: Browsing) {
    await dora.call("POST", "/api/channels/slack/runtime-config", {
      values: this.keys,
    });
    await expect.poll(async () => (await this.state()).own_line_up).toBe(true);
  }
  get ownKeys() {
    return this.keys;
  }
  async close() {
    for (const context of this.contexts) await context.close();
  }
}

/** Settings > Channels, as a person uses it. */
export class Browsing {
  constructor(
    readonly page: Page,
    private readonly company: Company,
    private readonly name: Person,
    private readonly zh: boolean,
  ) {}

  say(en: string, cn: string) {
    return this.zh ? cn : en;
  }
  button(name: string, inside: Page | Locator = this.page) {
    return inside.getByRole("button", { name, exact: true });
  }
  text(text: string | RegExp) {
    return this.page.getByText(text).filter({ visible: true });
  }
  question(name: string) {
    return this.page.getByRole("dialog", { name, exact: true });
  }
  confirm(name: string, question: Locator) {
    return pressConfirm(this.page, this.button(name, question));
  }
  get row() {
    return this.page
      .getByRole("listitem")
      .filter({ has: this.page.locator("bdi").getByText("Slack") });
  }
  async list() {
    await this.page.goto(LIST);
    await expect(this.row).toBeVisible();
  }
  /** Slack's page for administrators, by its link in the list. */
  async open(link = this.say("Details", "详情")) {
    await this.list();
    await this.button(`${link}${this.say(": ", "：")}Slack`).click();
  }
  /** One's own accounts. */
  mine() {
    return this.page.goto(MINE);
  }
  /** A request with this person's session, where the screen is not the point. */
  async call(method: string, path: string, data?: object) {
    const { request } = this.page.context();
    const csrf = (await this.page.context().cookies()).find(
      (cookie) => cookie.name === "csrf_token",
    );
    const reply = await request.fetch(path, {
      method,
      data,
      headers: { "X-CSRF-Token": csrf?.value ?? "" },
    });
    expect(reply.ok(), `${path}: ${await reply.text()}`).toBe(true);
    return (await reply.json()) as Record<string, unknown>;
  }
  /** Connects this person's account by a code sent to the bot. */
  async connect(app: App = "provider", team = "T1") {
    const { code } = await this.call("POST", "/api/channels/slack/connect");
    await expect
      .poll(() =>
        this.company.write(this.name, `connect ${String(code)}`, {
          app,
          team,
        }),
      )
      .not.toBeNull();
    await expect.poll(() => this.accounts()).toEqual([team]);
  }
  /** The workspaces of this person's Slack accounts. */
  async accounts() {
    const { connections } = (await this.call(
      "GET",
      "/api/channels/connections",
    )) as {
      connections: { status: string; workspace_id: string }[];
    };
    return connections
      .filter(({ status }) => status === "connected")
      .map((row) => row.workspace_id);
  }
}
