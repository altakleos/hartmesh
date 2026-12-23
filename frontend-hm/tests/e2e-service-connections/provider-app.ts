import {
  type APIRequestContext,
  expect as shared,
  type Page,
  type Route,
} from "@playwright/test";

import { CONNECTIONS, listPage } from "../e2e/utils/connections";
import { settled } from "../e2e/utils/low-rows";
import { mockLangGraphAPI } from "../e2e/utils/mock-api";

// A page loaded from its address takes up to 5 seconds in WebKit.
const expect = shared.configure({ timeout: 15_000 });

const URL_OF_FIXTURE = `http://127.0.0.1:${process.env.PROVIDER_APP_FIXTURE_PORT ?? "3915"}`;

/** Who works here. Dora and Erin administer, Ana and Ben do not. */
export type Person = "dora" | "erin" | "ana" | "ben";
type Holder = Person | "company";

export interface Installation {
  /** The next start of the same company, instead of a new one. */
  keep?: boolean;
  /** Nobody switched a service on yet. */
  off?: boolean;
  /** The company has an app of its own. */
  own?: boolean;
  /** Whether the pack has the provider's app, and what it does not say of it. */
  shared?: boolean;
  without?: ("verified" | "work_account_claim")[];
  address?: string | null;
  /** The settings that nobody made. */
  missing?: string[];
  verification?: boolean;
  /** The maker has an address that takes access back. */
  cancels?: boolean;
}

interface State {
  rows: Partial<Record<Holder, { id: string; app: "own" | "provider" }>>;
  /** Another value for each set of tokens. */
  holds: Partial<Record<Holder, string>>;
  requests: { "sign-in service": string[]; vendor: string[] };
  grants: string[];
  secret_seen_at: string[];
}

/**
 * A page that goes to an address. WebKit cannot be answered with a redirect,
 * and the browser goes the same way with this.
 */
const onward = (route: Route, address: string) =>
  route.fulfill({
    contentType: "text/html",
    body: `<script>location.replace(${JSON.stringify(address)})</script>`,
  });

/** One made-up company, whose connections the product's own routes serve. */
export class Company {
  /** Every address, body and answer that reached a browser. */
  readonly seen: string[] = [];
  /** What the pages wrote on the console of their browser. */
  private readonly console: string[] = [];
  /** The next request to this path is done, and its answer never arrives. */
  losesAnswerOf: string | null = null;
  private hosts: Record<string, number> = {};
  private readonly pages: Page[] = [];

  constructor(
    private readonly request: APIRequestContext,
    private readonly baseURL: string,
  ) {}

  private async post<Answer>(path: string, data: object = {}) {
    const reply = await this.request.post(`${URL_OF_FIXTURE}/fixture/${path}`, {
      data,
    });
    expect(reply.ok(), `${path}: ${reply.status()}`).toBe(true);
    return (await reply.json()) as Answer;
  }
  private async get<Answer>(path: string) {
    const reply = await this.request.get(`${URL_OF_FIXTURE}/fixture/${path}`);
    expect(reply.ok()).toBe(true);
    return (await reply.json()) as Answer;
  }

  async start(options: Installation = {}) {
    const { hosts } = await this.post<{ hosts: Record<string, number> }>(
      "company",
      options,
    );
    this.hosts = { ...this.hosts, ...hosts };
  }
  /** What the sign-in service, the maker behind it and the person there do from now on. */
  become(changes: object) {
    return this.post<null>("sign-in-service", changes);
  }
  endAccess(holder: Holder) {
    return this.post<null>(`end-access/${holder}`);
  }
  /** What a chat gets that uses the connection: null where the tool answers. */
  async chat(holder: Holder) {
    return (await this.post<{ refused: string | null }>(`chat/${holder}`))
      .refused;
  }
  /** A new chat, where nothing of the tools is remembered. */
  newChat(person: Person) {
    return this.post<{ tools: string[]; told: string }>(`new-chat/${person}`);
  }
  state() {
    return this.get<State>("state");
  }
  secrets() {
    return this.get<{
      codes: string[];
      secrets: string[];
      log: string;
      operator: string;
    }>("secrets");
  }

  /** What the browsers of these people keep, and what their consoles said. */
  async stored() {
    const kept = await Promise.all(
      this.pages.map(async (page) => [
        await page.context().storageState({ indexedDB: true }),
        await page.evaluate(() => ({ ...sessionStorage })),
      ]),
    );
    return JSON.stringify([kept, this.console]);
  }

  /**
   * A page asks again on its own, also at the moment a test ends or closes it.
   * Its answer has nowhere to go then, which would fail a test that has passed.
   */
  async leave() {
    for (const page of this.pages)
      await page
        .unrouteAll({ behavior: "ignoreErrors" })
        .catch((error: unknown) => {
          if (!page.isClosed()) throw error;
        });
  }

  /** This person's browser. */
  async browser(page: Page, person: Person, zh = false) {
    this.pages.push(page);
    page.on("console", (line) => this.console.push(line.text()));
    page.on("pageerror", (error) => this.console.push(String(error)));
    mockLangGraphAPI(page, { threads: [] });
    await page.addInitScript(
      (value) => {
        document.cookie = `locale=${value}; path=/`;
      },
      zh ? "zh-CN" : "en-US",
    );
    await page.route("**/api/mcp/**", (route) =>
      route.fulfill({ json: { mcp_servers: {} } }),
    );
    await page.route(/\/api\/connections(?:\/|\?|$)/, async (route) => {
      const asked = route.request();
      const { pathname, search } = new URL(asked.url());
      const sent = asked.postData();
      const reply = await this.request.fetch(
        URL_OF_FIXTURE + pathname + search,
        {
          method: asked.method(),
          headers: {
            "x-person": person,
            ...(sent && { "content-type": "application/json" }),
          },
          data: sent ?? undefined,
          maxRedirects: 0,
        },
      );
      const body = await reply.text();
      this.seen.push(
        asked.url(),
        sent ?? "",
        body,
        reply.headers().location ?? "",
        // The browser is not given it here, so its storage cannot show it.
        reply.headers()["set-cookie"] ?? "",
      );
      if (pathname === this.losesAnswerOf) {
        this.losesAnswerOf = null;
        await route.abort();
      } else if (pathname.endsWith("/callback"))
        await onward(route, this.baseURL + reply.headers().location!);
      else
        await route.fulfill({
          status: reply.status(),
          ...(body && { contentType: "application/json", body }),
        });
    });
    await page.route("https://*.example.test/**", async (route) => {
      const target = new URL(route.request().url());
      const port = this.hosts[target.hostname];
      expect(port, target.hostname).toBeDefined();
      const reply = await this.request.get(
        `http://127.0.0.1:${port}${target.pathname}${target.search}`,
        { maxRedirects: 0 },
      );
      this.seen.push(target.href, reply.headers().location ?? "");
      expect(reply.status()).toBe(302);
      const back = new URL(reply.headers().location!);
      expect(back.origin + back.pathname).toBe(
        "https://app.example.test/api/connections/callback",
      );
      await onward(route, this.baseURL + back.pathname + back.search);
    });
    return new Settings(page);
  }
}

/** Settings > Connections, as a person uses it. */
export class Settings {
  constructor(readonly page: Page) {}

  button(name: string | RegExp, inside = this.page.locator("body")) {
    return inside.getByRole("button", { name, exact: true });
  }
  get list() {
    return listPage(this.page);
  }
  get status() {
    return this.page.getByRole("status");
  }
  /** One service in the list that is open. */
  row(name = "Fern Mail") {
    return this.list.getByRole("listitem").filter({
      has: this.page.locator("bdi").getByText(name, { exact: true }),
    });
  }
  window(name: string | RegExp = "Fern Mail") {
    return this.page.getByRole("dialog", { name, exact: true });
  }
  /** The windows over Settings, which is one of its own. */
  get windows() {
    return this.page.locator(
      '[data-slot="dialog-content"]:not(:has([data-connections-page], nav))',
    );
  }
  async open() {
    await this.page.goto(CONNECTIONS);
    await expect(
      this.page.getByRole("heading", { name: /^(Connections|连接)$/ }),
    ).toBeVisible();
  }
  async openList(name: "Services" | "Company connections") {
    await this.open();
    await this.button(name).click();
    await expect(this.row()).toBeVisible();
    await settled(this.list);
  }
  /** One's own connection. */
  async own() {
    await this.open();
    await this.button("Fern Mail").click();
    await expect(this.window()).toBeVisible();
    return this.window();
  }
  async connect(
    act: "Connect" | "Sign in again" | "Reconnect" | "Use a work account",
  ) {
    const window = await this.own();
    await this.button(act, window).click();
  }
  /** The window about the app people sign in with. */
  async app(act: "Details" | "Change setup" | "Set up" = "Details") {
    await this.openList("Services");
    await this.button(`${act}: Fern Mail`, this.row()).click();
    const window = this.windows;
    await expect(window).toBeVisible();
    await settled(window);
    return window;
  }
}
