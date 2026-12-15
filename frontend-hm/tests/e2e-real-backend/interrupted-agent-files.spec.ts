import { spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";

import {
  expect,
  test,
  type APIRequestContext,
  type Page,
  type Route,
} from "@playwright/test";

import {
  observeLibraryWrites,
  libraryBody,
  multipartWrite,
} from "../e2e/utils/library-body";

import { agent, MOCK_THREAD_ID, setupAgents } from "./utils/compose-agents";

let child: ChildProcess;
let directory: string;
let gateway: { origin: string; instance: string; home: string };
const cookie = { cookie: "access_token=fixture" };
const op = () => randomUUID().replaceAll("-", "");

async function startGateway() {
  const backend = path.resolve("../backend");
  child = spawn(
    path.join(backend, ".venv/bin/python"),
    ["tests/agent_file_browser_gateway.py", MOCK_THREAD_ID, directory],
    {
      cwd: backend,
      env: {
        ...process.env,
        PYTHONPATH: backend,
        DEER_FLOW_HOME: directory,
        AUTH_JWT_SECRET: "",
      },
      stdio: ["ignore", "pipe", "inherit"],
    },
  );
  const lines = createInterface({ input: child.stdout! });
  let started = false;
  try {
    for await (const line of lines) {
      if (line.startsWith("{")) {
        gateway = JSON.parse(line) as typeof gateway;
        started = true;
        break;
      }
    }
    expect(started).toBeTruthy();
    expect(gateway.origin).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
  } finally {
    lines.close();
  }
}
async function stopGateway() {
  if (child?.exitCode == null && child?.signalCode == null) {
    const stopped = once(child, "exit");
    child.kill("SIGTERM");
    await stopped;
  }
}
test.beforeAll(async () => {
  directory = await mkdtemp(path.join(tmpdir(), "agent-file-browser-"));
  await startGateway();
});
test.afterAll(async () => {
  await stopGateway();
  if (directory) await rm(directory, { recursive: true, force: true });
});
test.afterEach(async ({ page }) => {
  // A completed file action invalidates the listing in the background. Once
  // the test page retires, Playwright may already have cancelled that read.
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

function homeURL() {
  return `${gateway.origin}/api/agent-instances/${gateway.instance}/home`;
}
async function seed(
  request: APIRequestContext,
  name: string,
  data: string,
  expected?: string,
) {
  const response = await request.put(`${homeURL()}/content`, {
    headers: cookie,
    data,
    params: {
      path: name,
      operation_id: op(),
      ...(expected ? { expected_sha256: expected } : {}),
    },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return ((await response.json()) as { sha256: string }).sha256;
}
async function stored(request: APIRequestContext, name: string) {
  const response = await request.get(
    `${gateway.origin}/api/file-browser/v1/agents/${gateway.instance}/text`,
    { headers: cookie, params: { path: name } },
  );
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json() as Promise<{ text: string; sha256: string }>;
}
// A conversation's files are in its own folder, apart from the library.
function conversationFilesURL() {
  return `${gateway.origin}/api/agent-instances/${gateway.instance}/conversations/${MOCK_THREAD_ID}/files`;
}
async function seedInConversation(
  request: APIRequestContext,
  name: string,
  data: string,
) {
  const response = await request.post(conversationFilesURL(), {
    headers: cookie,
    params: { operation_id: op() },
    multipart: {
      file: { name, mimeType: "text/plain", buffer: Buffer.from(data) },
    },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
}
async function storedInConversation(request: APIRequestContext, path: string) {
  const response = await request.get(`${conversationFilesURL()}/content`, {
    headers: cookie,
    params: { path },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.text();
}
async function wire(
  page: Page,
  intercept: (route: Route, url: string) => Promise<void>,
) {
  await observeLibraryWrites(page);
  // Only page chrome and chat history use the shared fixture. Every tested
  // file read, write and status response uses the gateway's real SQL and Home.
  const state = await setupAgents(page, {
    instance: agent({ id: gateway.instance, home_id: gateway.home }),
  });
  state.feature.file_browser = {
    versions: [1],
    storage_mode: "spaces",
    operations: {
      personal: [],
      shared: [],
      agent: ["folder", "content", "text"],
    },
  };
  page.setDefaultNavigationTimeout(30_000);
  await page.route("**/api/file-browser/**", async (route) => {
    const url = new URL(route.request().url());
    await route.fulfill({
      response: await route.fetch({
        url: gateway.origin + url.pathname + url.search,
        headers: { ...route.request().headers(), ...cookie },
      }),
    });
  });
  await page.route("**/api/agent-instances/**", async (route) => {
    const url = new URL(route.request().url());
    if (
      !/\/(home\/operations(?:\/[^/]+)?|conversations\/[^/]+\/files\/operations(?:\/[^/]+)?)$/.test(
        url.pathname,
      )
    )
      return route.fallback();
    await intercept(route, gateway.origin + url.pathname + url.search);
  });
}
async function files(page: Page) {
  await page.goto(
    `/workspace/instances?instance=${gateway.instance}&tab=files`,
    { waitUntil: "domcontentloaded" },
  );
  await expect(
    page.getByRole("button", { name: "Add", exact: true }),
  ).toBeVisible({
    timeout: 30_000,
  });
}

test("checking an unanswered folder creation leaves current files in place", async ({
  page,
  request,
}) => {
  let revision = await seed(request, "current.txt", "original");
  let interrupted = "",
    writes = 0;
  const reads: string[] = [];
  await wire(page, async (route, url) => {
    const sent = route.request();
    if (sent.method() === "POST") {
      const body = sent.postDataJSON() as {
        action: string;
        operation_id: string;
      };
      interrupted = body.operation_id;
      writes++;
      revision = await seed(
        request,
        "current.txt",
        `replacement-${writes}`,
        revision,
      );
      expect(body.action).toBe("mkdir");
      if (writes === 1) await route.abort("connectionreset");
      else await route.fulfill({ status: 502, body: "unavailable" });
    } else {
      expect(sent.method()).toBe("GET");
      expect(sent.postData()).toBeNull();
      expect(url).toContain(`/home/operations/${interrupted}`);
      reads.push(url);
      await route.fulfill({
        response: await route.fetch({
          url,
          headers: { ...sent.headers(), ...cookie },
        }),
      });
    }
  });
  await files(page);
  await page.getByRole("link", { name: "current.txt" }).click();
  await page.locator("[data-file-more]").click();
  const row = page.getByRole("dialog");
  await expect(row).toBeVisible();
  // The owner renames and deletes the files of the library.
  await expect(row.getByRole("button", { name: "Rename" })).toBeVisible();
  await expect(row.getByRole("button", { name: "Delete" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Close this file" }).click();
  for (const [index, folder] of ["first-folder", "second-folder"].entries()) {
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await page.getByRole("button", { name: "New folder", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox").fill(folder);
    await dialog.getByRole("button", { name: "Create", exact: true }).click();
    await expect(page.getByText("No result is recorded yet.")).toBeVisible();
    const before = reads.length;
    await page.getByRole("button", { name: "Check again" }).click();
    await expect.poll(() => reads.length).toBeGreaterThan(before);
    expect(writes).toBe(index + 1);
    expect((await stored(request, "current.txt")).text).toBe(
      `replacement-${writes}`,
    );
    await page
      .getByRole("article")
      .filter({ hasText: folder })
      .getByRole("button", { name: "Close" })
      .click();
  }
});

test("checks completed chat and Files uploads, folder creation and edits through their original receipts", async ({
  page,
  request,
}) => {
  const changes: string[] = [],
    checks: string[] = [];
  await wire(page, async (route, url) => {
    const sent = route.request();
    const response = await route.fetch({
      url,
      ...(sent.method() === "PUT"
        ? { postData: await libraryBody(page, sent) }
        : {}),
      headers: { ...sent.headers(), ...cookie },
    });
    expect(response.ok(), await response.text()).toBeTruthy();
    if (sent.method() === "GET") {
      expect(sent.postData()).toBeNull();
      checks.push(new URL(url).pathname.split("/").at(-1)!);
      await route.fulfill({ response });
    } else {
      changes.push(
        new URL(url).searchParams.get("operation_id") ??
          (sent.postDataJSON() as { operation_id: string }).operation_id,
      );
      await route.fulfill({ status: 502, body: "unavailable" });
    }
  });
  const upload = {
    name: "browser.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("observed"),
  };
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  await page.locator('input[type="file"]').first().setInputFiles(upload);
  await expect(
    page.getByText("Saved in this conversation").first(),
  ).toBeVisible();
  await files(page);
  await page.locator('input[type="file"]').first().setInputFiles(upload);
  await expect.poll(() => checks.length).toBe(2);
  expect((await stored(request, "browser.txt")).text).toBe("observed");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("button", { name: "New folder" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("textbox").fill("browser-folder");
  await dialog.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText("The change was completed.")).toBeVisible();
  await page.getByRole("link", { name: "browser.txt", exact: true }).click();
  await page.locator("[data-file-more]").click();
  await page.getByRole("button", { name: "Edit", exact: true }).click();
  await dialog.getByRole("textbox").fill("edited");
  await dialog.getByRole("button", { name: "Save", exact: true }).click();
  await expect(dialog).toBeHidden();
  expect((await stored(request, "browser.txt")).text).toBe("edited");
  expect(changes).toHaveLength(4);
  expect(checks).toEqual(changes);
});

test("a check can see no record while the first upload is committing, then recover the same result", async ({
  page,
  request,
}) => {
  let mutation: ReturnType<APIRequestContext["put"]> | undefined;
  let writes = 0;
  const checks: string[] = [];
  await wire(page, async (route, url) => {
    const sent = route.request();
    if (sent.method() === "PUT") {
      writes++;
      mutation = request.put(url, {
        headers: cookie,
        data: await libraryBody(page, sent),
      });
      const waiting = await request.get(gateway.origin + "/test/intent", {
        headers: cookie,
      });
      expect((await waiting.json()) as object).toEqual({ entered: true });
      await route.abort("connectionreset");
    } else {
      expect(sent.method()).toBe("GET");
      expect(sent.postData()).toBeNull();
      const result = await route.fetch({
        url,
        headers: { ...sent.headers(), ...cookie },
      });
      checks.push(((await result.json()) as { status: string }).status);
      await route.fulfill({ response: result });
    }
  });
  await files(page);
  // Keep the automatic follow-up from racing the manual retry under load.
  const now = Date.now();
  await page.clock.install({ time: now });
  await page.clock.pauseAt(now + 1_000);
  await page
    .locator('input[type="file"]')
    .first()
    .setInputFiles({
      name: "deferred.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("committed once"),
    });
  await expect
    .poll(async () => {
      await page.clock.runFor(50);
      return checks.at(-1);
    })
    .toBe("unknown");
  await expect(page.getByText("No result is recorded yet.")).toBeVisible();
  expect(checks).toEqual(["unknown"]);
  await request.post(gateway.origin + "/test/commit", { headers: cookie });
  expect((await mutation!)?.ok()).toBeTruthy();
  const checkAgain = page.getByRole("button", { name: "Check again" });
  await checkAgain.focus();
  await expect(checkAgain).toBeFocused();
  await page.keyboard.press("Enter");
  await expect
    .poll(async () => {
      await page.clock.runFor(50);
      return checks.at(-1);
    })
    .toBe("complete");
  await expect(page.getByText("Saved in Researcher's files")).toBeVisible();
  expect(writes).toBe(1);
  expect(checks.at(-1)).toBe("complete");
  expect((await stored(request, "deferred.txt")).text).toBe("committed once");
});

test("legacy in-flight rename and remove leave the replacement untouched across receipt checks", async ({
  request,
}) => {
  await seed(request, "concurrent.txt", "previous");
  const observe = async () =>
    (await (
      await request.get(gateway.origin + "/test/observed", { headers: cookie })
    ).json()) as { receipts: number; current: string; destination: boolean };
  const initial = await observe();
  for (const action of ["rename", "remove"] as const) {
    const operation_id = op();
    const data = {
      operation_id,
      action,
      path: "concurrent.txt",
      ...(action === "rename" ? { destination: "moved-concurrent.txt" } : {}),
    };
    const pending = request.post(homeURL() + "/operations", {
      headers: cookie,
      data,
    });
    const held = await request.get(gateway.origin + "/test/intent", {
      headers: cookie,
      params: { action },
    });
    expect(await held.json()).toEqual({ entered: true });
    const expected = {
      receipts: initial.receipts,
      current: "replacement-" + action,
      destination: false,
    };
    try {
      for (let attempt = 0; attempt < 2; attempt++) {
        const receipt = await request.get(
          homeURL() + "/operations/" + operation_id,
          { headers: cookie },
        );
        expect(receipt.status()).toBe(200);
        expect(await receipt.json()).toEqual({ status: "unknown" });
        expect(await observe()).toEqual(expected);
      }
    } finally {
      await request.post(gateway.origin + "/test/commit", {
        headers: cookie,
        params: { action },
      });
    }
    expect((await pending).status()).toBe(503);
    expect(await observe()).toEqual(expected);
  }
});

test("a Home upload survives leaving Files and a Gateway process restart", async ({
  page,
  request,
}) => {
  const before = gateway;
  let writes = 0;
  let down = false;
  await wire(page, async (route, url) => {
    const sent = route.request();
    if (sent.method() === "PUT") {
      const committed = await route.fetch({
        postData: await libraryBody(page, sent),
        url,
        headers: { ...sent.headers(), ...cookie },
      });
      expect(committed.ok()).toBeTruthy();
      writes++;
      await stopGateway();
      down = true;
      await route.fulfill({ status: 502, body: "Gateway stopped" });
    } else {
      expect(sent.method()).toBe("GET");
      expect(sent.postData()).toBeNull();
      if (down) return route.fulfill({ status: 502, body: "Gateway stopped" });
      await route.fulfill({
        response: await route.fetch({
          url,
          headers: { ...sent.headers(), ...cookie },
        }),
      });
    }
  });
  await files(page);
  await page
    .locator('input[type="file"]')
    .first()
    .setInputFiles({
      name: "restart.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("persisted"),
    });
  await expect(
    page.getByText("The result is currently unavailable."),
  ).toBeVisible();
  // Use the actual workspace link so the route unmounts while the account remains signed in.
  await page.locator('a[href="/workspace/files"]').first().click();
  await expect(page).toHaveURL(/\/workspace\/files/);
  await startGateway();
  down = false;
  expect(gateway.home).toBe(before.home);
  expect(gateway.instance).toBe(before.instance);
  await page.goBack();
  await expect(page).toHaveURL(/tab=files/);
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByText("Saved in Researcher's files")).toBeVisible();
  expect(writes).toBe(1);
  expect((await stored(request, "restart.txt")).text).toBe("persisted");
});

test("a clean chat refusal supports a deliberate fresh upload; an unconfirmed numbered attachment only offers removal", async ({
  page,
  request,
}) => {
  const contract = JSON.parse(
    readFileSync("../contracts/agent-file-outcome-v1.json", "utf8"),
  ) as { field: string; clean: string };
  await seedInConversation(request, "collision.txt", "first");
  const writes: string[] = [];
  const reads: string[] = [];
  await wire(page, async (route, url) => {
    const sent = route.request();
    const multipart = await multipartWrite(page, sent);
    const response = await route.fetch({
      url,
      ...multipart,
      headers: { ...sent.headers(), ...multipart.headers, ...cookie },
    });
    if (sent.method() === "POST") {
      writes.push(new URL(url).searchParams.get("operation_id")!);
      if (writes.length === 1)
        expect(
          ((await response.json()) as Record<string, unknown>)[contract.field],
        ).toBe(contract.clean);
      if (writes.length === 3)
        expect(((await response.json()) as { reason: string }).reason).toBe(
          "storage-busy",
        );
    } else {
      expect(sent.method()).toBe("GET");
      expect(sent.postData()).toBeNull();
      reads.push(((await response.json()) as { status: string }).status);
    }
    await route.fulfill({ response });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
  const choose = (name: string) =>
    page
      .locator('input[type="file"]')
      .first()
      .setInputFiles({
        name,
        mimeType: "text/plain",
        buffer: Buffer.from("next"),
      });
  await choose("clean-chat.txt");
  const clean = page.getByRole("article").filter({ hasText: "clean-chat.txt" });
  await expect(
    clean.getByText("clean-chat.txt could not be saved. Try again."),
  ).toBeVisible();
  await clean.getByRole("button", { name: "Try again" }).click();
  await expect(clean.getByText("Saved in this conversation")).toBeVisible();
  expect(new Set(writes).size).toBe(2);
  await clean.getByRole("button", { name: "Remove" }).click();
  await expect(clean).toHaveCount(0);
  await choose("collision.txt");
  await expect(
    page.getByText("This change is still being checked."),
  ).toBeVisible();
  expect(
    await (
      await request.post(gateway.origin + "/test/settle", { headers: cookie })
    ).json(),
  ).toEqual({ settled: 1 });
  await page.getByRole("button", { name: "Check again" }).click();
  const chip = page.getByRole("article").filter({ hasText: "collision.txt" });
  await expect(
    chip.getByText(/could not confirm whether collision.txt was saved/),
  ).toBeVisible();
  await expect(chip.getByRole("button")).toHaveCount(1);
  await expect(chip.getByRole("button", { name: "Remove" })).toBeVisible();
  expect(await storedInConversation(request, "uploads/collision (2).txt")).toBe(
    "next",
  );
  expect(writes).toHaveLength(3);
  expect(reads).toContain("pending");
  expect(reads.at(-1)).toBe("unconfirmed");
});

test("a chat losing its file permission stops checking and reveals no saved reference", async ({
  page,
  request,
}) => {
  let writes = 0;
  let reads = 0;
  await wire(page, async (route, url) => {
    const sent = route.request();
    const response = await route.fetch({
      url,
      headers: { ...sent.headers(), ...cookie },
    });
    if (sent.method() === "POST") {
      expect(response.ok()).toBeTruthy();
      writes++;
      expect(
        (
          await request.post(gateway.origin + "/test/revoke-use", {
            headers: cookie,
          })
        ).ok(),
      ).toBeTruthy();
      await route.fulfill({ status: 502, body: "unavailable" });
      return;
    }
    expect(sent.method()).toBe("GET");
    expect(sent.postData()).toBeNull();
    expect(response.status()).toBe(404);
    expect(await response.text()).not.toContain("uploads/");
    reads++;
    await route.fulfill({ response });
  });
  await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`, {
    waitUntil: "domcontentloaded",
  });
  await page
    .locator('input[type="file"]')
    .first()
    .setInputFiles({
      name: "denied.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("private"),
    });
  await expect(
    page.getByText("You no longer have access to check this change."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Check again" })).toHaveCount(
    0,
  );
  await expect(page.getByText("Saved in this conversation")).toHaveCount(0);
  expect(reads).toBe(1);
  expect(writes).toBe(1);
});
