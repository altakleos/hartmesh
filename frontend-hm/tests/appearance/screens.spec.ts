import { mkdir, readFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { prepareAttention } from "../e2e/utils/attention";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "../e2e/utils/mock-api";
import { pressControl } from "../e2e/utils/pressable-target";
import {
  AGENT_ID,
  assignment,
  setupAgents,
  storedFile,
} from "../e2e-real-backend/utils/compose-agents";
import {
  exampleService,
  sampleCategories,
} from "../fixtures/connection-catalogue";

import { answers, checkScreens, sample } from "./renderer";
const now = "2026-10-16T08:00:00Z";
const base = "/workspace/chats/new";
const chat = "/workspace/chats/" + MOCK_THREAD_ID;
const note = "/mnt/user-data/outputs/delivery-note.md";
const proposal = {
  objective: "Review the delivery note",
  success_criteria: "Check each item against the order",
};
const table =
  "|Item|Units|\n|---|---|\n|Crates|12|\n|Pallets|3|\n\n```js\nconst units = 12 + 3;\n```";
const messages = {
  files: [
    {
      type: "ai",
      id: "note",
      content: "The delivery note is ready.",
      additional_kwargs: { presented_files: [note] },
    },
  ],
  table: [{ type: "ai", id: "count", content: table }],
  question: [
    {
      type: "ai",
      id: "ask",
      content: "",
      tool_calls: [{ name: "ask_clarification", id: "fields", args: {} }],
    },
    {
      type: "tool",
      id: "options",
      name: "ask_clarification",
      tool_call_id: "fields",
      content: "Choose a document.",
      artifact: {
        human_input: {
          version: 2,
          kind: "human_input_request",
          source: "ask_clarification",
          request_id: "clarification:fields",
          input_mode: "form",
          question: "Which documents should I include?",
          fields: [
            { name: "receipt", label: "Include receipt", type: "checkbox" },
            { name: "summary", label: "Include summary", type: "checkbox" },
          ],
        },
      },
    },
  ],
  proposal: [
    {
      type: "ai",
      id: "ask",
      content: "",
      tool_calls: [
        { name: "propose_assignment", id: "proposal", args: { proposal } },
      ],
    },
    {
      type: "tool",
      id: "result",
      name: "propose_assignment",
      tool_call_id: "proposal",
      content: "",
      artifact: {
        assignment_card: {
          version: 1,
          kind: "assignment_card",
          tool_call_id: "proposal",
          draft: { ...proposal, due_text: "Friday afternoon", due_at: null },
        },
      },
    },
  ],
};
const scenes = [
  "new",
  "files",
  "question",
  "proposal",
  "table",
  "synths",
  "conversations",
  "work",
  "library",
  "settings",
  "my-files",
  "schedule",
  "editor",
  "attention",
  "connections",
  "appearance",
  "chooser",
  "shared",
  "shared-file",
  "dialog",
  "login",
] as const;
type Scene = (typeof scenes)[number];

async function prepare(page: Page, scene: Scene) {
  const user = {
    type: "human",
    id: "first",
    ...(scene === "files"
      ? {
          additional_kwargs: {
            files: [
              {
                filename: "Count.txt",
                path: "/mnt/user-data/uploads/Count.txt",
                size: 130,
                status: "uploaded",
              },
            ],
          },
        }
      : {}),
    content: "Check the delivery for Friday.",
  };
  if (
    [
      "synths",
      "conversations",
      "work",
      "library",
      "settings",
      "proposal",
    ].includes(scene)
  ) {
    const state = await setupAgents(page, {
      role: "user",
      messages: [user, ...messages.proposal],
    });
    state.files.push(storedFile("Receipt.pdf"), storedFile("Crates.txt"));
    state.work.push(assignment());
    if (scene === "proposal") return chat;
    if (scene === "synths") return "/workspace/synths";
    return (
      "/workspace/instances?instance=" +
      AGENT_ID +
      "&tab=" +
      (scene === "library" ? "files&place=library" : scene)
    );
  }
  if (scene === "attention") {
    await prepareAttention(page, 3);
    return "/workspace/attention";
  }
  const files = ["Receipt.pdf", "Pallets.txt"].map((name) => ({
    path: name,
    name,
    size: 4010,
    modified: 1730000000,
    virtual_path: "/mnt/user-data/files/" + name,
    url: "/api/files/" + name,
  }));
  const replies =
    scene in messages ? messages[scene as keyof typeof messages] : [];
  mockLangGraphAPI(page, {
    features: { firstPage: true },
    files,
    threads: replies.length
      ? [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Friday delivery",
            updated_at: now,
            messages: [user, ...replies],
            artifacts: scene === "files" ? [note] : [],
          },
        ]
      : [],
    scheduledTasks: [
      {
        id: "schedule",
        thread_id: MOCK_THREAD_ID,
        title: "Daily summary",
        prompt: "Summarize orders",
        schedule_type: "cron",
        schedule_spec: { cron: "0 9 * * *" },
        timezone: "UTC",
        status: "enabled",
        next_run_at: "2026-10-16T09:00:00Z",
        last_run_at: null,
        last_run_id: null,
        last_error: null,
        run_count: 0,
        created_at: now,
        updated_at: now,
      },
    ],
  });
  if (replies.length) return chat;
  switch (scene) {
    case "login":
      await page.route("**/api/v1/auth/me", (r) =>
        r.fulfill({ status: 401, json: {} }),
      );
      await page.route("**/api/v1/auth/setup-status", (r) =>
        r.fulfill({ json: { needs_setup: false, sign_on_only: false } }),
      );
      return "/login";
    case "connections":
      await page.route("**/api/connections*", (r) =>
        r.fulfill({
          json: {
            administrator: false,
            reason: null,
            sign_in: true,
            return_address: null,
            returned: null,
            services: [
              {
                ...exampleService("sample-mail"),
                picture: null,
                company: { state: "needs-reconnect" },
              },
            ],
            catalogue: "ready",
            categories: sampleCategories,
          },
        }),
      );
      return base + "?settings=tools";
    case "appearance":
    case "chooser":
      return base + "?settings=appearance";
    case "schedule":
    case "editor":
      return "/workspace/scheduled-tasks";
    case "my-files":
      await page.route("**/api/files", (r) =>
        r.fulfill({ json: { files, count: 2, truncated: false } }),
      );
      return "/workspace/files";
    case "shared":
    case "shared-file": {
      const id = "7".repeat(32);
      const path = scene === "shared-file" ? "receipt.txt" : "receipt.pdf";
      const file = {
        path,
        shared_path: "Conversations/Delivery/files/" + path,
        publication_id: "9".repeat(32),
        size: 300,
        sha256: "e".repeat(64),
        available: true,
        also_named: [],
      };
      await page.route("**/api/features", (r) =>
        r.fulfill({
          json: {
            shared_conversations: {
              version: 1,
              operations: ["publish", "read", "continue"],
            },
            agents_api: { enabled: true },
          },
        }),
      );
      await page.route("**/api/shared-conversations/" + id, (r) =>
        r.fulfill({
          json: {
            publication_id: id,
            title: "Friday delivery",
            publisher: "Sam",
            publisher_id: "sam",
            published_at: now,
            with: { kind: "employee", id: "employee", name: "Lee" },
            answerer: { kind: "assistant" },
            messages: [user, { type: "ai", content: "The delivery is ready." }],
            files: [file],
            transcript: {
              ...file,
              path: "transcript.md",
              publication_id: "8".repeat(32),
            },
            can_remove: true,
          },
        }),
      );
      await page.route(
        "**/api/shared-conversations/" + id + "/members/*",
        (r) =>
          r.fulfill({
            contentType: "text/plain",
            body: "Delivery received on Friday.",
          }),
      );
      const query =
        scene === "shared-file" ? "?file=" + file.publication_id : "";
      return "/workspace/files/conversations/" + id + query;
    }
    default:
      return base;
  }
}

const partNames = [
  "page",
  "bar",
  "side",
  "card",
  "chip",
  "composer",
  "plain",
  "main",
  "send",
  "message",
  "answer",
  "sheet",
  "field",
  "tile",
  "title",
];
const selectors = partNames.map((name) => {
  if (name === "message" || name === "answer") return ".theme-" + name;
  const part = '[data-theme-part="' + name + '"]';
  return name === "composer"
    ? part + ", " + part + ' > [data-slot="input-group"]'
    : part;
});
async function highlightParts(page: Page, scene: Scene) {
  if (scene !== "login") {
    await expect(
      page.locator('[data-theme-part="page"]').first(),
    ).toBeAttached();
  }
  if (scene === "new") {
    await expect(page.locator('[data-theme-part="composer"]')).toBeVisible();
    await expect(
      page
        .getByTestId("new-chat-starters")
        .locator('[data-theme-part="card"]')
        .first(),
    ).toBeVisible();
  }
  if (scene === "files") {
    await expect(
      page.locator('[data-theme-part="chip"]').first(),
    ).toBeVisible();
    await expect(page.locator(".theme-answer").first()).toBeVisible();
  }
  if (
    (scene === "attention" || scene === "shared-file") &&
    (page.viewportSize()?.width ?? 0) >= 1024
  ) {
    const detail = page.locator(
      scene === "attention"
        ? "[data-synth-detail-scroll]"
        : 'section[aria-labelledby="workspace-file-name"]',
    );
    await expect(detail).toBeVisible();
    expect(
      await detail.evaluate((node) => {
        const style = getComputedStyle(node);
        return (
          style.backgroundColor ===
            getComputedStyle(document.body).backgroundColor &&
          style.backgroundImage === "none"
        );
      }),
    ).toBe(true);
  }
  const card = '[data-theme-part="card"]';
  await expect(
    page.locator(
      [
        card + " " + card,
        card + ":is(input, select, textarea, table, pre, [role=alert])",
      ].join(","),
    ),
  ).toHaveCount(0);
  const styles = selectors.map((selector, index) => {
    const hue = Math.round((index * 360) / selectors.length);
    return (
      selector +
      " {background-color:hsl(" +
      hue +
      " 85% 78%)!important;box-shadow:inset 0 0 0 2px hsl(" +
      hue +
      " 80% 35%) !important;color:black!important}"
    );
  });
  styles.push(
    '[data-theme-part="page"]{background-image:repeating-linear-gradient(45deg,transparent,transparent 6px,#0003 6px,#0003 9px)!important}',
  );
  await page.addStyleTag({ content: styles.join("\n") });
}

async function settle(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    let last = "",
      frames = 0;
    const start = performance.now();
    while (frames < 15 || performance.now() - start < 450) {
      await new Promise(requestAnimationFrame);
      const key =
        document.body.innerText +
        Array.from(
          document.querySelectorAll("main,header,button,input,textarea,dialog"),
          (el) => JSON.stringify(el.getBoundingClientRect()),
        ).join();
      frames = last === key ? frames + 1 : 0;
      last = key;
    }
  });
}

for (const mode of ["light", "dark"] as const)
  for (const scene of scenes) {
    test(mode + " " + scene, async ({ page, baseURL }, info) => {
      const output = process.env.APPEARANCE_OUTPUT;
      if (!output || !baseURL)
        throw Error("Set APPEARANCE_OUTPUT and PLAYWRIGHT_BASE_URL.");
      if (scene !== "login")
        await page.context().addCookies([
          {
            name: "access_token",
            value: "blocking-screen-session",
            url: baseURL,
          },
        ]);
      await page.clock.setFixedTime(new Date(now));
      await page.emulateMedia({ colorScheme: mode });
      await page.addInitScript(
        (value) => localStorage.setItem("theme", value),
        mode,
      );
      const address = await prepare(page, scene);
      await page.route("**/api/v1/auth/preferences", (r) =>
        r.fulfill({
          json: { theme_id: null, first_reply_completed: scene !== "new" },
        }),
      );
      await page.route("**/api/v1/themes**", (r) => {
        const route = new URL(r.request().url()).pathname;
        const root = "/api/v1/themes";
        if (scene === "chooser") {
          const data =
            answers[
              route === root + "/default" ? root + "/sample-plain" : route
            ];
          if (data) return r.fulfill({ json: data });
        }
        return route === root
          ? r.fulfill({ json: { default: null, categories: [] } })
          : r.fulfill({ status: 404 });
      });
      await page.goto(address, { waitUntil: "load" });
      await page.addStyleTag({
        content:
          "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}",
      });
      if (scene === "chooser" || scene === "editor" || scene === "dialog") {
        const name =
          scene === "editor"
            ? "New task"
            : scene === "chooser"
              ? "Choose a theme"
              : /Options/;
        await pressControl(page, page.getByRole("button", { name }).first());
      }
      // A server shell can stay still while the client is loading. Wait for
      // the actual content before measuring its settled position.
      if (scene === "appearance")
        await expect(
          page.getByRole("combobox", { name: "Language" }),
        ).toBeVisible();
      if (scene === "connections")
        await expect(
          page.getByText("Sample Mail", { exact: true }).first(),
        ).toBeVisible();
      if (scene === "proposal")
        await expect(
          page.getByText(proposal.success_criteria, { exact: false }).first(),
        ).toBeVisible();
      if (scene === "table")
        await expect(page.getByRole("cell", { name: "Pallets" })).toBeVisible();
      if (scene === "shared-file") {
        await expect(page.locator("#workspace-file-name")).toBeVisible();
      }
      await settle(page);
      if (process.env.APPEARANCE_PARTS) {
        await highlightParts(page, scene);
        await settle(page);
      }
      const folder = join(info.project.name, mode);
      const path = join(folder, scene + ".png");
      await mkdir(join(output, folder), { recursive: true });
      const screenshot = await page.screenshot({
        path: join(output, path),
        animations: "disabled",
        caret: "hide",
      });
      if (process.env.APPEARANCE_EXAMPLES)
        expect(await checkScreens(page, mode, scene === "login")).toEqual([]);
      const baseline = process.env.APPEARANCE_BASELINE;
      if (baseline)
        expect(
          screenshot.equals(await readFile(join(baseline, path))),
          path,
        ).toBeTruthy();
    });
  }

for (const mode of ["light", "dark"] as const) {
  test(
    mode + " side panel on the active conversation",
    async ({ page, baseURL }) => {
      if (!baseURL) throw Error("Set PLAYWRIGHT_BASE_URL.");
      await page.context().addCookies([
        {
          name: "access_token",
          value: "blocking-screen-session",
          url: baseURL,
        },
      ]);
      await page.clock.setFixedTime(new Date(now));
      await page.emulateMedia({ colorScheme: mode });
      const address = await prepare(page, "files");
      await page.goto(address);
      await page.addStyleTag({
        content:
          "*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}",
      });
      await settle(page);
      if (page.viewportSize()!.width < 768)
        await pressControl(
          page,
          page.locator('[data-sidebar="trigger"]').first(),
        );
      const side = page.locator('[data-theme-part="side"]');
      const recent = side
        .locator("[data-sidebar=content] a[aria-current=page]")
        .first();
      await expect(recent).toBeVisible();
      await settle(page);
      const point = await recent.evaluate((el) => {
        const box = el.getBoundingClientRect();
        const x = box.left + box.width / 2,
          y = box.top + box.height / 2;
        return {
          x,
          y,
          hit: el.contains(document.elementFromPoint(x, y)),
          target: document.elementFromPoint(x, y)?.outerHTML.slice(0, 140),
        };
      });
      expect(point.hit, JSON.stringify(point)).toBe(true);
      await page.mouse.move(point.x, point.y);
      expect(await checkScreens(page, mode, false)).toEqual([]);
      await page.evaluate(
        ({ sample, mode }) =>
          window.paint(document.documentElement, sample, mode),
        { sample, mode },
      );
      await settle(page);
      const art = side.locator("[data-sidebar=art]");
      const state = await art.evaluate((el) => {
        const box = el.getBoundingClientRect();
        const above = el.previousElementSibling!.getBoundingClientRect();
        const below = document
          .querySelector('[data-sidebar="footer"]')!
          .getBoundingClientRect();
        return {
          visible: getComputedStyle(el, "::after").content !== "none",
          fits: box.top >= above.bottom - 1 && box.bottom <= below.top + 1,
        };
      });
      expect(state).toEqual({ visible: true, fits: true });
      const chooser = await recent.evaluate((el) => {
        const style = getComputedStyle(el);
        const ref = document.createElement("span");
        el.append(ref);
        ref.style.color = "var(--paint-bar-raised)";
        const raised = getComputedStyle(ref).color;
        ref.remove();
        return { bg: style.backgroundColor, raised };
      });
      expect(chooser.bg).toBe(chooser.raised);
      await recent.evaluate((el) => {
        const list = el.parentElement!.parentElement!;
        for (let i = 0; i < 24; i++)
          list.append(el.parentElement!.cloneNode(true));
      });
      await settle(page);
      expect(
        await art.evaluate((el) => getComputedStyle(el, "::after").content),
      ).toBe("none");
    },
  );
}

test("bar colours include alerts, connection actions and glass controls", async ({
  page,
  baseURL,
}) => {
  if (!baseURL) throw Error("Set PLAYWRIGHT_BASE_URL.");
  await page
    .context()
    .addCookies([
      { name: "access_token", value: "blocking-screen-session", url: baseURL },
    ]);
  await page.clock.setFixedTime(new Date(now));
  mockLangGraphAPI(page, {
    features: { telegram: { enabled: true, bots: "ready", reason: null } },
  });
  await page.route("**/api/scheduled-tasks/notices", (r) =>
    r.fulfill({
      json: [
        {
          id: "bbbbb11111aaaaa22222ccccc33333de",
          task_id: "daily",
          title: "Daily summary",
          timezone: "UTC",
          failures: 3,
          last_failure_at: now,
        },
      ],
    }),
  );
  await page.goto("/workspace/chats");
  await page.addStyleTag({
    content:
      "*,*::before,*::after{transition:none!important;animation:none!important}",
  });
  await settle(page);
  const mobile = page.viewportSize()!.width < 768;
  if (mobile)
    await pressControl(page, page.locator('[data-sidebar="trigger"]').first());
  const side = page.locator('[data-theme-part="side"]');
  await expect(
    side.locator('a[href="/workspace/scheduled-tasks"] .text-destructive'),
  ).toHaveText("1");
  await expect(
    side.getByRole("button", { name: "Connect", exact: true }),
  ).toBeVisible();
  await settle(page);
  for (const mode of ["light", "dark"] as const) {
    expect(await checkScreens(page, mode, false)).toEqual([]);
    if (!mobile) {
      const control = page.locator(
        '[data-theme-part="bar"] [data-theme-part="plain"]',
      );
      await expect(control).toBeVisible();
      const matches = await control.evaluate(
        (el, { sample, mode }) => {
          sample.layers.cards = "glass";
          window.paint(document.documentElement, sample, mode);
          const ref = document.createElement("span");
          el.append(ref);
          ref.style.backgroundColor = "var(--paint-bar-raised)";
          const ok =
            getComputedStyle(el).backgroundColor ===
            getComputedStyle(ref).backgroundColor;
          ref.remove();
          window.paint(document.documentElement, null, mode);
          return ok;
        },
        { sample, mode },
      );
      expect(matches).toBe(true);
    }
  }
});
