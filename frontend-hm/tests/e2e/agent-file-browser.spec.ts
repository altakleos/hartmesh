import { expect, test } from "@playwright/test";

import {
  agent,
  AGENT_ID,
  HOME_ID,
  refreshAccount,
  setupAgents,
  SHARED,
} from "../e2e-real-backend/utils/compose-agents";

test("an agent Files URL offers other locations when feature discovery fails", async ({
  page,
}) => {
  await setupAgents(page);
  await page.route("**/api/features", (route) =>
    route.fulfill({ status: 503, json: { detail: "Unavailable" } }),
  );
  await page.goto(`/workspace/instances?instance=${AGENT_ID}&tab=files`, {
    timeout: 90_000,
  });
  await expect(
    page.getByRole("paragraph").filter({
      hasText: "Synths are not available right now.",
    }),
  ).toBeVisible({ timeout: 15_000 });
  await page
    .getByRole("button", { name: "Locations" })
    .click({ timeout: 3000 });
  const locations = page.getByRole("dialog", { name: "Locations" });
  await expect(
    locations.getByRole("link", { name: "My files" }),
  ).toHaveAttribute("href", "/workspace/files");
  await expect(
    locations.getByRole("link", { name: "Company shared" }),
  ).toHaveAttribute("href", "/workspace/files?tab=shared");
  await expect(page.getByRole("button", { name: "Upload" })).toHaveCount(0);
});

test("discovery pages past synths whose files do not open and the selected one uses versioned reads", async ({
  page,
}) => {
  const network: string[] = [];
  const state = await setupAgents(page);
  state.feature.file_browser = {
    versions: [1],
    storage_mode: "spaces",
    operations: {
      personal: ["select"],
      shared: ["select"],
      agent: ["select", "folder", "content", "text"],
    },
  };
  state.instance = agent(SHARED);
  const entries = Array.from({ length: 100 }, (_, i) =>
    agent({
      id: String(i).padStart(32, "0"),
      name: "Inventory " + i,
      status: "provisioning",
      home_id: null,
    }),
  );
  await page.route("**/api/agent-instances?**", (route) => {
    const url = new URL(route.request().url());
    return route.fulfill({
      json: {
        instances:
          url.searchParams.get("offset") === "100" ? [agent(SHARED)] : entries,
        unfinished: [],
      },
    });
  });
  await page.route("**/api/files", (route) =>
    route.fulfill({ json: { files: [], count: 0, truncated: false } }),
  );
  await page.route("**/api/file-browser/v1/agents/**", (route) => {
    const u = new URL(route.request().url());
    network.push(u.pathname + "?" + u.searchParams.get("path"));
    if (u.pathname.endsWith("/folder")) {
      const folder = u.searchParams.get("path");
      const row =
        folder === "outputs"
          ? { name: "nested", path: "outputs/nested", kind: "directory" }
          : folder === "outputs/nested"
            ? {
                name: "answer.txt",
                path: "outputs/nested/answer.txt",
                kind: "file",
              }
            : { name: "outputs", path: "outputs", kind: "directory" };
      return route.fulfill({
        json: {
          files: [{ ...row, size: 4, modified: 1730000000, accessible: true }],
          truncated: false,
        },
      });
    }
    if (u.pathname.endsWith("/text"))
      return route.fulfill({
        json: {
          text: "reader-safe",
          sha256: "a".repeat(64),
          concurrency: "exclusive-host-window",
        },
      });
    if (u.pathname.endsWith("/content"))
      return route.fulfill({ contentType: "text/plain", body: "reader-safe" });
    return route.fulfill({ status: 404 });
  });
  await page.goto("/workspace/files");
  await expect(page.getByRole("searchbox")).toBeVisible();
  const synths = page.getByRole("tab", { name: "Synths", exact: true });
  await synths.click();
  await expect(synths).toHaveAttribute("aria-selected", "true");
  const nextPage = page.getByRole("button", { name: "Show 100 more" });
  await expect(nextPage).toBeVisible();
  await expect(page.getByRole("link", { name: /^Inventory / })).toHaveCount(0);
  await nextPage.click();
  const researcher = page.getByRole("link", { name: /^Researcher\b/ });
  await expect(researcher).toHaveAttribute(
    "href",
    "/workspace/instances?instance=" + AGENT_ID + "&tab=files&place=library",
  );
  await researcher.click();
  await expect(page).toHaveURL(new RegExp("instance=" + AGENT_ID));
  await page.getByRole("link", { name: "outputs", exact: true }).click();
  await page.getByRole("link", { name: "nested", exact: true }).click();
  await expect(page).toHaveURL(/folder=outputs%2Fnested/);
  await page.getByRole("link", { name: "answer.txt", exact: true }).click();
  await expect(page.getByText("reader-safe")).toBeVisible();
  expect(network).toContain(
    "/api/file-browser/v1/agents/" +
      AGENT_ID +
      "/content?outputs/nested/answer.txt",
  );
  await page.locator("[data-file-more]").click();
  await expect(page.getByRole("button", { name: /Rename|Delete/ })).toHaveCount(
    0,
  );
  await page.keyboard.press("Escape");
  const request = page.waitForRequest((r) =>
    r
      .url()
      .includes("/content?path=outputs%2Fnested%2Fanswer.txt&download=true"),
  );
  const saving = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download", exact: true }).click();
  await request;
  expect((await saving).suggestedFilename()).toBe("answer.txt");
  await expect(page.getByRole("button", { name: /Rename|Delete/ })).toHaveCount(
    0,
  );
});

test("a worker refusing a versioned request never triggers a path-only retry", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.feature.file_browser = {
    versions: [1],
    storage_mode: "spaces",
    operations: { agent: ["folder", "content", "text"] },
  };
  const legacy: string[] = [];
  await page.route("**/api/file-browser/v1/agents/**", (route) =>
    route.fulfill({ status: 404, json: { detail: "Unavailable" } }),
  );
  await page.route("**/api/spaces/*/files?**", (route) => {
    legacy.push(route.request().url());
    return route.fulfill({ json: { files: [], truncated: false } });
  });
  await page.goto(
    "/workspace/instances?instance=" +
      AGENT_ID +
      "&tab=files&folder=private%2Fnested&view=browser",
  );
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "This folder is no longer available." }),
  ).toBeVisible();
  expect(
    legacy.filter((url) => url.includes("/" + HOME_ID + "/files")),
  ).toEqual([]);
});

for (const scenario of ["denied", "offline", "retired account"] as const) {
  test(`agent download leaves no late file on ${scenario}`, async ({
    page,
  }) => {
    const state = await setupAgents(page);
    state.feature.file_browser = {
      versions: [1],
      storage_mode: "spaces",
      operations: { agent: ["folder", "text", "content"] },
    };
    let release!: () => void;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const downloads: string[] = [];
    page.on("download", (d) => downloads.push(d.suggestedFilename()));
    const reads: string[] = [];
    await page.route("**/api/file-browser/v1/agents/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith("/folder"))
        return route.fulfill({
          json: {
            files: [
              {
                name: "report.txt",
                path: "report.txt",
                kind: "file",
                size: 4,
                modified: 1730000000,
                accessible: true,
              },
            ],
            truncated: false,
          },
        });
      if (url.pathname.endsWith("/content")) {
        if (!url.searchParams.has("download"))
          return route.fulfill({ body: "preview", contentType: "text/plain" });
        reads.push(url.searchParams.get("path")!);
        if (scenario === "retired account") {
          await held;
          return route
            .fulfill({
              contentType: "text/plain",
              body: "former account bytes",
            })
            .catch(() => undefined);
        }
        return route.fulfill({
          status: scenario === "denied" ? 403 : 503,
          json: { detail: "private diagnostic" },
        });
      }
      return route.fulfill({ status: 404 });
    });
    await page.goto(
      "/workspace/instances?instance=" + AGENT_ID + "&tab=files&view=browser",
    );
    await page.getByRole("link", { name: "report.txt" }).click();
    const menu = page.getByRole("region", { name: "report.txt" });
    await menu.getByRole("button", { name: "Download", exact: true }).click();
    await expect.poll(() => reads).toEqual(["report.txt"]);
    if (scenario === "retired account") {
      state.user.id = "another-account";
      state.withdrawn = true;
      await refreshAccount(page);
      await expect(menu).toHaveCount(0);
      release();
      await expect(page.getByRole("link", { name: "report.txt" })).toHaveCount(
        0,
      );
    } else {
      await expect(menu.getByRole("alert")).toHaveText(
        scenario === "denied"
          ? "You no longer have access to report.txt."
          : "Could not download report.txt. Try again.",
      );
    }
    expect(downloads).toEqual([]);
  });
}

test("agent navigation retains the same collision-safe upload receipt", async ({
  page,
}) => {
  const state = await setupAgents(page);
  state.feature.file_browser = {
    versions: [1],
    storage_mode: "spaces",
    operations: { agent: ["folder", "content", "text"] },
  };
  const filename = "report (2).txt";
  const path = "uploads/" + filename;
  let writes = 0;
  await page.route("**/api/file-browser/v1/agents/*/folder?**", (route) =>
    route.fulfill({ json: { files: state.files, truncated: false } }),
  );
  await page.route("**/home/operations/content?**", (route) => {
    writes++;
    state.files.push({
      name: filename,
      path,
      kind: "file",
      size: 4,
      modified: 1730000000,
      accessible: true,
    });
    return route.fulfill({
      status: 200,
      json: { path, size: 4, sha256: "f".repeat(64), deduplicated: false },
    });
  });
  await page.goto(
    "/workspace/instances?instance=" +
      AGENT_ID +
      "&tab=files&folder=uploads&view=browser",
  );
  await expect(
    page.getByRole("button", { name: "Add", exact: true }),
  ).toBeVisible();
  await page.locator('input[type="file"]').setInputFiles({
    name: "report.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("note"),
  });
  const row = page
    .getByRole("listitem")
    .filter({ has: page.getByRole("link", { name: filename, exact: true }) });
  await expect(row.getByRole("status")).toContainText(filename);
  await page.getByRole("link", { name: "Files", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace\/files$/);
  await page.goBack();
  await expect(page).toHaveURL(/folder=uploads/);
  await expect(row.getByRole("status")).toContainText(filename);
  expect(writes).toBe(1);
});
