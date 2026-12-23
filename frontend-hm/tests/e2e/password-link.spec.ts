import { createServer } from "node:http";
import { type AddressInfo } from "node:net";

import { expect, test, type Page, type Request } from "@playwright/test";

const KEY = "Aa1Bb2Cc3Dd4Ee5Ff6Gg7H";
const SECOND = "Second1Key2Of3Dora4567";
const PASSWORD = "a-long-enough-one";
const auth = "**/api/v1/auth/";

type Person = { name: string | null; address: string } | null;
type Reply = { status?: number; json?: unknown } | "lost";
const works = (
  more: { signed_in?: Person; kind?: string; address?: string } = {},
): Reply => ({
  json: { kind: "first", address: "ana@example.com", signed_in: null, ...more },
});
const refused = (status: number, code: string): Reply => ({
  status,
  json: { detail: { code, message: "INTERNAL" } },
});
const dead = refused(410, "link_dead");

/** Answer one of the server's addresses; ``reply`` may change from call to call. */
async function answer(page: Page, path: string, reply: () => Reply) {
  await page.route(auth + path, async (route) => {
    const next = reply();
    if (next === "lost") await route.abort("connectionreset");
    else await route.fulfill(next);
  });
}

/** Everything that leaves the browser, and everything the page says about itself. */
async function listen(page: Page) {
  const requests: Request[] = [];
  const said: string[] = [];
  const context = page.context();
  context.on("request", (request) => requests.push(request));
  page.on("console", (message) => said.push(message.text()));
  page.on("pageerror", (error) => said.push(String(error.stack)));
  return {
    requests,
    posts: () =>
      requests
        .filter((request) => request.method() === "POST")
        .map((request) => new URL(request.url()).pathname),
    async keysLeft(...secrets: string[]) {
      const headers = await Promise.all(
        requests.map(async (request) => [
          request.url(),
          await request.allHeaders().catch(() => request.headers()),
        ]),
      );
      const kept = await page.evaluate(() => [
        location.href,
        document.referrer,
        history.state,
        { ...localStorage },
        { ...sessionStorage },
        document.cookie,
        document.documentElement.outerHTML,
        window.name,
      ]);
      const all = JSON.stringify([headers, said, kept]);
      return secrets.filter((secret) => all.includes(secret));
    },
  };
}

const heading = (page: Page, name: string) =>
  expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
const field = (page: Page) => page.getByLabel("Choose a password");

test.beforeEach(async ({ context }) => {
  // An answer nobody prepared must not come from anywhere else.
  await context.route("**/api/**", (route) => route.fulfill({ status: 503 }));
});

test(
  "the key is gone before the first request and is left nowhere",
  { tag: "@phone" },
  async ({ page, baseURL }) => {
    const heard = await listen(page);
    // Whoever asks for something while the key stands in the address says so.
    await page.addInitScript(() => {
      const send = window.fetch.bind(window);
      window.fetch = (...request) => {
        if (location.hash) console.error(`early ${location.hash}`);
        return send(...request);
      };
    });
    await answer(page, "links/check", () => works());
    let choosing: Request | undefined;
    await page.route(auth + "links/choose", async (route) => {
      choosing = route.request();
      await route.abort("connectionreset");
    });
    await answer(page, "login/local", () => "lost");

    const response = await page.goto(`/start#${KEY}`);
    expect(response?.headers()).toMatchObject({
      "referrer-policy": "no-referrer",
      "x-robots-tag": "noindex, nofollow",
    });
    expect(response?.headers()["cache-control"]).toContain("no-store");
    await heading(page, "Set up your account");
    expect(page.url()).toBe(`${baseURL}/start`);
    expect(new Set(heard.posts())).toEqual(
      new Set(["/api/v1/auth/links/check"]),
    );
    const checking = heard.requests.find((request) =>
      request.url().endsWith("/links/check"),
    );
    expect(checking?.postDataJSON()).toEqual({ key: KEY });

    await field(page).fill(PASSWORD);
    await page.getByRole("button", { name: "Save and sign in" }).click();
    await heading(page, "HartMesh cannot reach its server.");
    expect(choosing?.postDataJSON()).toEqual({
      key: KEY,
      password: PASSWORD,
      remember_me: true,
    });
    // The server refuses whoever does not say where the page is from.
    for (const request of [checking!, choosing!]) {
      const headers = await request.allHeaders();
      expect(headers.origin).toBe(baseURL);
      expect(headers.referer).toBeUndefined();
    }
    expect(await heard.keysLeft(KEY, PASSWORD)).toEqual([]);
    const elsewhere = heard.requests
      .map((request) => new URL(request.url()))
      .filter(({ protocol }) => protocol.startsWith("http"))
      .filter(({ origin }) => origin !== baseURL);
    expect(elsewhere).toEqual([]);
  },
);

test(
  "the document takes the key before the framework can start",
  { tag: "@phone" },
  async ({ request }) => {
    const html = await (await request.get("/start")).text();
    const taken = html.indexOf("<script>(function");
    expect(html.slice(taken, taken + 80)).toContain("/start");
    // Its files may run earlier, yet it reads the address only once it has
    // what the document brings here.
    expect(html.indexOf("self.__next_f")).toBeGreaterThan(taken);
    expect(html.indexOf("<body")).toBeGreaterThan(taken);
  },
);

test(
  "no other site can put the page into one of its own",
  { tag: "@phone" },
  async ({ page, baseURL }) => {
    const heard = await listen(page);
    await answer(page, "links/check", () => works());
    // It could cover the address and leave only the field to be seen.
    const site = createServer((_, response) => {
      response.setHeader("Content-Type", "text/html");
      response.end(`<iframe src="${baseURL}/start#${KEY}"></iframe>`);
    });
    await new Promise<void>((resolve) =>
      site.listen(0, "127.0.0.1", () => resolve()),
    );
    try {
      const asked = page.waitForResponse(`${baseURL}/start`);
      const { port } = site.address() as AddressInfo;
      await page.goto(`http://127.0.0.1:${port}/`);
      const headers = (await asked).headers();
      expect(headers["content-security-policy"]).toBe("frame-ancestors 'none'");
      expect(headers["x-frame-options"]).toBe("DENY");
      // Time enough for the page to start, had it been let in.
      await page.waitForTimeout(1500);
      expect(heard.posts()).toEqual([]);
      await expect(
        page.frameLocator("iframe").locator("input, h1, h2"),
      ).toHaveCount(0);
    } finally {
      site.closeAllConnections();
      site.close();
    }
  },
);

test(
  "back, forward and loading again bring no key back",
  { tag: "@phone" },
  async ({ page, baseURL }) => {
    const heard = await listen(page);
    await answer(page, "links/check", () => works());
    await page.goto("/login-that-is-not-there");
    await page.goto(`/start#${KEY}`);
    await heading(page, "Set up your account");

    await page.goBack();
    await heading(page, "This address does not open a page.");
    expect(page.url()).not.toContain(KEY);
    await page.evaluate(() => history.forward());
    await expect(page).toHaveURL(`${baseURL}/start`);
    // Kept as it was by the browser, or loaded anew and without its key.
    await expect(
      page.getByRole("heading", {
        name: /Set up your account|Open the link in your message again\./,
      }),
    ).toBeVisible();
    await page.reload();
    await heading(page, "Open the link in your message again.");
    expect(page.url()).toBe(`${baseURL}/start`);
    expect(await heard.keysLeft(KEY)).toEqual([]);
  },
);

test(
  "a second link in the same tab takes the place of the first",
  { tag: "@phone" },
  async ({ page, baseURL }) => {
    const heard = await listen(page);
    await page.route(auth + "links/check", (route) =>
      route.fulfill({
        json: {
          kind: "first",
          address:
            route.request().postDataJSON().key === KEY
              ? "ana@example.com"
              : "dora@example.com",
          signed_in: null,
        },
      }),
    );
    await page.goto(`/start#${KEY}`);
    await expect(page.getByText("ana@example.com")).toBeVisible();
    await field(page).fill("typed for ana");
    await page.evaluate((key) => (location.href = `/start#${key}`), SECOND);
    await expect(page.getByText("dora@example.com")).toBeVisible();
    await expect(field(page)).toHaveValue("");
    expect(page.url()).toBe(`${baseURL}/start`);

    await page.goBack();
    expect(page.url()).toBe(`${baseURL}/start`);
    await page.goForward();
    expect(page.url()).toBe(`${baseURL}/start`);
    await expect(page.getByText("dora@example.com")).toBeVisible();
    expect(await heard.keysLeft(KEY, SECOND)).toEqual([]);
  },
);

test(
  "somebody else signs out here and the same link goes on",
  { tag: "@phone" },
  async ({ page, baseURL }) => {
    const heard = await listen(page);
    let person: Person = { name: "Ben Berg", address: "ben@example.com" };
    await answer(page, "links/check", () => works({ signed_in: person }));
    await answer(page, "logout", () => {
      person = null;
      return { json: { message: "ok" } };
    });
    await page.goto(`/start#${KEY}`);
    await heading(page, "This link is for somebody else");
    await expect(
      page.getByText(
        "It is for ana@example.com. In this browser you are signed in as Ben Berg.",
      ),
    ).toBeVisible();
    await expect(page.locator("input")).toHaveCount(0);
    expect(new Set(heard.posts())).toEqual(
      new Set(["/api/v1/auth/links/check"]),
    );
    await page.getByRole("button", { name: "Sign out" }).click();
    await heading(page, "Set up your account");
    expect(page.url()).toBe(`${baseURL}/start`);
    await expect(page.getByRole("main")).toBeFocused();
  },
);

test(
  "chooses with the keyboard alone and is let in",
  { tag: "@phone" },
  async ({ page }) => {
    await answer(page, "links/check", () => works());
    let sent = 0;
    await answer(page, "links/choose", () => {
      sent += 1;
      return sent === 1
        ? refused(422, "password_too_common")
        : { json: { expires_in: 1, needs_setup: false } };
    });
    await page.route("**/workspace/chats/new", (route) =>
      route.fulfill({ contentType: "text/html", body: "<h1>In</h1>" }),
    );
    await page.goto(`/start#${KEY}`);
    await heading(page, "Set up your account");
    await field(page).focus();
    await page.keyboard.type("password");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/too common/)).toBeVisible();
    await expect(field(page)).toBeFocused();
    await expect(field(page)).toHaveValue("password");
    await expect(field(page)).toHaveAttribute("aria-invalid", "true");
    await expect(field(page)).toHaveAttribute("autocomplete", "new-password");
    await expect(page.locator("input[autocomplete=username]")).toHaveValue(
      "ana@example.com",
    );
    await page.keyboard.type("-and-more");
    await page.keyboard.press("Enter");
    await heading(page, "In");
    await page.goBack();
    expect(page.url()).not.toContain("/start");
  },
);

test(
  "a link that no longer works leads on",
  { tag: "@phone" },
  async ({ page }) => {
    await answer(page, "links/check", () => dead);
    await page.goto(`/start#${KEY}`);
    await heading(page, "This link no longer works");
    // This installation signs everybody in by itself.
    await expect(
      page.getByRole("link", { name: "Open HartMesh" }),
    ).toHaveJSProperty("pathname", "/workspace");
  },
);

for (const address of [`/start#${KEY}`, "/start"]) {
  test(
    `is an address like any wrong one while there are no links (${address.length})`,
    { tag: "@phone" },
    async ({ page }) => {
      await answer(page, "links/check", () => ({
        status: 404,
        json: { detail: "Not Found" },
      }));
      await page.goto(address);
      await heading(page, "This address does not open a page.");
      await expect(
        page.getByRole("link", { name: "Go to the start" }),
      ).toBeVisible();
      await expect(page.getByText(/link|password/i)).toHaveCount(0);
    },
  );
}

const longest = {
  name: "Maximiliane-Theodora von Hohenstein-Wittgenstein",
  address: "maximiliane.theodora.von-hohenstein-wittgenstein@example.com",
};
for (const kind of ["first", "new"]) {
  test(
    `shows the whole address above the button, however long it is (${kind})`,
    { tag: "@phone" },
    async ({ page }) => {
      await page.setViewportSize({ width: 320, height: 720 });
      await answer(page, "links/check", () =>
        works({ kind, address: longest.address }),
      );
      let release!: () => void;
      const waiting = new Promise<void>((resolve) => (release = resolve));
      await page.route(auth + "links/choose", async (route) => {
        await waiting;
        await route.fulfill(refused(422, "password_too_common") as object);
      });
      await page.goto(`/start#${KEY}`);
      await page.addStyleTag({ content: "html { font-size: 200% }" });
      const address = page.getByText(longest.address, { exact: true });
      const save = page.locator("button[type=submit]");
      const whole = async () => {
        await expect(address).toBeVisible();
        await expect(save).toHaveAccessibleDescription(
          `You sign in as ${longest.address}.`,
        );
        // Every line of it lies on the screen, inside all that is around it.
        const { lines, cut } = await address.evaluate((element) => {
          let cut = false;
          for (
            let around: Element | null = element;
            around;
            around = around.parentElement
          ) {
            const style = getComputedStyle(around);
            cut ||=
              style.textOverflow === "ellipsis" ||
              style.webkitLineClamp !== "none" ||
              (style.overflowX !== "visible" &&
                around.scrollWidth > around.clientWidth);
          }
          return {
            cut,
            lines: [...element.getClientRects()].map(
              ({ left, right, bottom }) => ({ left, right, bottom }),
            ),
          };
        });
        expect(cut).toBe(false);
        expect(lines.length).toBeGreaterThan(1);
        const button = (await save.boundingBox())!;
        for (const { left, right, bottom } of lines) {
          expect(left).toBeGreaterThanOrEqual(0);
          expect(right).toBeLessThanOrEqual(320);
          expect(bottom).toBeLessThanOrEqual(button.y);
        }
      };
      await whole();
      await field(page).fill("password");
      await save.click();
      await expect(save).toHaveText("Signing in…");
      await whole();
      release();
      await expect(page.getByText(/too common/)).toBeVisible();
      await whole();
    },
  );
}

const states: Record<string, () => Reply> = {
  "36-set-up": () => works(),
  "43-choose-new": () => works({ kind: "new" }),
  "37-somebody-else-signed-in": () => works({ signed_in: longest }),
  "38-dead-link": () => dead,
  "no-answer": () => "lost",
  "too-many-tries": () => refused(429, "too_many_tries"),
  "no-key": () => refused(422, "not_understood"),
};

for (const [name, reply] of Object.entries(states)) {
  for (const locale of ["en-US", "zh-CN"]) {
    test(
      `${name} fits a narrow screen with large letters (${locale})`,
      { tag: "@phone" },
      async ({ page, context, baseURL }, testInfo) => {
        await context.addCookies([
          { name: "locale", value: locale, url: baseURL! },
        ]);
        await answer(page, "links/check", reply);
        const pictures = process.env.PASSWORD_LINK_PICTURES;
        for (const [look, width, zoom, theme] of [
          ["narrow-200", 320, 2, "light"],
          ["phone", 360, 1, "light"],
          ["phone-dark", 360, 1, "dark"],
          ["tablet", 744, 1, "light"],
          ["desk", 1280, 1, "light"],
        ] as const) {
          await page.setViewportSize({
            width,
            height: width < 700 ? 720 : 900,
          });
          await page.addInitScript(
            (value) => localStorage.setItem("theme", value),
            theme,
          );
          await page.goto("/login-that-is-not-there");
          await page.goto(name === "no-key" ? "/start" : `/start#${KEY}`);
          await page.addStyleTag({
            content: `html { font-size: ${zoom * 100}% }`,
          });
          await expect(page.getByRole("status")).toHaveCount(0);
          const main = page.getByRole("main");
          await expect(main).not.toHaveText("");
          expect(
            await page.evaluate(
              () => document.documentElement.scrollWidth - innerWidth,
            ),
          ).toBeLessThanOrEqual(0);
          for (const button of await main.locator("button, a").all()) {
            const box = (await button.boundingBox())!;
            expect(box.height).toBeGreaterThanOrEqual(36);
            expect(box.x + box.width).toBeLessThanOrEqual(width);
          }
          for (const typed of await main.locator("#new-password").all()) {
            // Wide enough to see at least the password somebody types.
            const box = (await typed.boundingBox())!;
            expect(box.width).toBeGreaterThanOrEqual(150);
          }
          if (pictures)
            await page.screenshot({
              path: `${pictures}/${name}-${look}-${locale}-${testInfo.project.name}.png`,
            });
        }
      },
    );
  }
}
