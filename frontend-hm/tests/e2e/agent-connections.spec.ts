import { expect, test } from "@playwright/test";

import { enUS } from "../../src/core/i18n/locales/en-US";
import {
  agent as synth,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";
import { exampleService } from "../fixtures/connection-catalogue";

import { openConversationMenu } from "./utils/conversation-menu";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";

const copy = enUS.agentInstances.connections;

test("a shared reader grants and withdraws a personal connection across reloads", async ({
  page,
}) => {
  const state = await setupAgents(page, {
    instance: synth({ ...SHARED, sharing: "shared" }),
    role: "user",
  });
  state.feature.agent_instances!.connections = true;
  const base = "/api/agent-instances/" + state.instance.id;
  const writes: string[] = [];
  let granted = false;
  await page.route("**" + base + "/connections", (route) =>
    route.fulfill({ json: { connections: [] } }),
  );
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (
      path.startsWith(base) &&
      ["DELETE", "PUT", "POST", "PATCH"].includes(request.method())
    )
      writes.push(request.method() + " " + path.slice(base.length));
  });
  await page.route("**" + base + "/my-connections", (route) =>
    route.fulfill({
      json: {
        connections: [
          {
            service_id: "sample-mail",
            name: "Sample Mail",
            account_label: "reader@example.test",
            state: "connected",
            granted,
            granted_at: granted ? "2026-01-15T10:00:00Z" : null,
            limited: true,
            glyph: exampleService("sample-mail").glyph,
            limit_note: exampleService("sample-mail").limit_notes?.shared_synth,
          },
          {
            service_id: "sample-notes",
            name: "Sample Notes",
            account_label: null,
            state: "connected",
            granted: false,
            granted_at: null,
            limited: false,
          },
        ],
      },
    }),
  );
  await page.route("**" + base + "/my-connections/sample-mail", (route) => {
    granted = route.request().method() === "PUT";
    return route.fulfill({ status: 204 });
  });
  await page.goto(
    "/workspace/instances?instance=" +
      state.instance.id +
      "&tab=settings&section=my-connections",
  );
  const section = page.getByRole("region", { name: "Your connections" });
  const sampleMail = section.getByRole("switch", {
    name: "Let Researcher use your Sample Mail",
  });
  const sampleNotes = section.getByRole("switch", {
    name: "Let Researcher use your Sample Notes",
  });
  await expect(section).toContainText(
    "The other people in the conversation, now or later",
  );
  await expect(section).toContainText(
    "In Researcher, your Sample Mail connection can only read.",
  );
  await expect(section.locator(".lucide-mail")).toBeVisible();
  await expect(section).toContainText("reader@example.test");
  await expect(sampleMail).not.toBeChecked();
  await expect(sampleNotes).not.toBeChecked();
  await sampleMail.click();
  await expect(sampleMail).toBeChecked();
  await page.reload();
  await expect(sampleMail).toBeChecked();
  await expect(sampleNotes).not.toBeChecked();
  await sampleMail.click();
  await expect(sampleMail).not.toBeChecked();
  expect(writes).toEqual([
    "PUT /my-connections/sample-mail",
    "DELETE /my-connections/sample-mail",
  ]);
});

test("the owner reviews who can use a company connection, switches it on and off", async ({
  page,
}, testInfo) => {
  const state = await setupAgents(page, {
    instance: synth({ shared_count: 2 }),
  });
  state.feature.agent_instances!.connections = true;
  const base = "/api/agent-instances/" + state.instance.id;
  let given = false;
  const writes: string[] = [];
  await page.route("**" + base + "/connections", (route) =>
    route.fulfill({
      json: {
        connections: [
          {
            id: "notes",
            name: "Notes",
            host: "notes.example.test",
            description: "Weekly schedules",
            given,
            given_at: given ? "2026-01-15T10:00:00Z" : null,
            given_by: null,
            reason: null,
            can_give: true,
          },
        ],
      },
    }),
  );
  await page.route("**" + base + "/connections/notes", (route) => {
    const method = route.request().method();
    writes.push(method);
    given = method === "PUT";
    return route.fulfill({ status: 204 });
  });
  await page.goto("/workspace/synths");
  await page
    .getByRole("main")
    .getByRole("link", { name: "Researcher", exact: true })
    .click();
  await page.getByRole("tab", { name: "Settings", exact: true }).click();
  await page.getByRole("link", { name: /^Company connections/ }).click();
  const control = page.getByRole("switch", { name: "Notes", exact: true });
  await expect(control).toBeVisible();
  await control.click();
  const dialog = page.getByRole("dialog", {
    name: copy.giveTitle("Researcher", "Notes"),
  });
  await expect(dialog).toContainText(copy.members(3, "Researcher"));
  await expect(dialog).toContainText(copy.giveData("Researcher"));
  expect(writes).toEqual([]);
  const photo = testInfo.outputPath("give-connection.png");
  await page.screenshot({ path: photo, animations: "disabled" });
  await testInfo.attach("Review connection access", {
    path: photo,
    contentType: "image/png",
  });
  await dialog.getByRole("button", { name: copy.give, exact: true }).click();
  await expect(control).toBeChecked();
  await control.click();
  await expect(control).not.toBeChecked();
  expect(writes).toEqual(["PUT", "DELETE"]);
});

test("a person it is shared with sees the connections in use, also when the owner changes them meanwhile", async ({
  page,
}, testInfo) => {
  const state = await setupAgents(page, {
    instance: synth(SHARED),
    role: "user",
    messages: [
      { id: "note-1", type: "human", content: "Show the weekly notes." },
    ],
  });
  state.feature.agent_instances!.connections = true;
  let names = ["Weekly notes"],
    reads = 0;
  await page.route(
    "**/api/agent-instances/" + state.instance.id + "/connections",
    (route) => {
      reads++;
      return route.fulfill({
        json: {
          connections: names.map((name) => ({
            name,
            host: "notes.example.test",
          })),
        },
      });
    },
  );
  await page.goto(
    "/workspace/instances?instance=" +
      state.instance.id +
      "&tab=settings&section=connections",
  );
  await expect(
    page.getByText(
      enUS.synths.connections.companyReadOnly(
        "Researcher",
        "Alex Rivera",
        "Weekly notes",
      ),
    ),
  ).toBeVisible();
  await expect(page.getByRole("switch")).toHaveCount(0);
  await page.clock.install();
  await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
  await openConversationMenu(page);
  const active = page.getByRole("button", { name: /Researcher can use:/ });
  await expect(active).toContainText("Weekly notes");
  const photo = testInfo.outputPath("chat-connections.png");
  await page.screenshot({ path: photo });
  await testInfo.attach("The conversation shows current connections", {
    path: photo,
    contentType: "image/png",
  });
  // Keep this tab open while the owner changes the connections.
  names = ["Team calendar"];
  await page.clock.fastForward(31_000);
  await expect(active).toContainText("Team calendar");
  names = [];
  await page.clock.fastForward(31_000);
  await expect(active).toHaveCount(0);
  state.feature.agent_instances!.connections = false;
  names = ["Hidden connection"];
  const before = reads;
  await page.reload();
  await expect(
    page.getByText("Show the weekly notes.", { exact: true }),
  ).toBeVisible();
  await openConversationMenu(page);
  await expect(active).toHaveCount(0);
  expect(reads).toBe(before);
});

for (const [scenario, failures, cached] of [
  ["first attempt interrupted", 1, false],
  ["both attempts interrupted", 2, false],
  ["cached binding could not be refreshed", 2, true],
] as const) {
  test(`the bound conversation recovers before editing when ${scenario}`, async ({
    page,
  }) => {
    const agent = synth(SHARED);
    mockLangGraphAPI(page, {
      features: { agentInstancesEnabled: true },
      threads: [
        {
          thread_id: MOCK_THREAD_ID,
          title: "Read recovery",
          messages: [],
          agent_instance: {
            id: agent.id,
            name: agent.name,
            status: agent.status,
            requester_id: "default",
          },
        },
      ],
    });
    await page.route(
      (url) => url.pathname === "/api/agent-instances/" + agent.id,
      (route) => route.fulfill({ json: agent }),
    );
    const path = "/api/langgraph/threads/" + MOCK_THREAD_ID;
    let interrupt = !cached;
    const reads = { metadata: 0, history: 0 };
    const writes: string[] = [];
    page.on("request", (request) => {
      if (
        new URL(request.url()).pathname.startsWith(path + "/runs") &&
        request.method() === "POST"
      ) {
        writes.push(request.method());
      }
    });
    for (const kind of ["metadata", "history"] as const) {
      await page.route(
        (url) =>
          url.pathname === (kind === "metadata" ? path : path + "/history"),
        async (route) => {
          if (interrupt && ++reads[kind] <= failures)
            return route.abort("connectionreset");
          return route.fallback();
        },
      );
    }
    await page.goto("/workspace/chats/" + MOCK_THREAD_ID);
    const editor = page.locator("textarea").first();
    if (cached) {
      await expect(editor).toBeEditable();
      await page.getByRole("link", { name: "Chats", exact: true }).click();
      await expect(page).toHaveURL(/\/workspace\/chats$/);
      interrupt = true;
      await page.goBack();
    }
    if (failures === 2) {
      const reload = page.getByRole("button", { name: "Reload conversation" });
      await expect(reload).toBeVisible();
      await expect(editor).toHaveCount(0);
      await expect.poll(() => reads.history).toBe(2);
      await reload.click();
    }
    await expect(editor).toBeEditable();
    await expect.poll(() => reads.history).toBe(failures + 1);
    expect(reads.metadata).toBe(failures + 1);
    expect(writes).toEqual([]);
  });
}
