import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

const artifact =
  "Synthetic acceptance artifact.\nUploaded text: UPLOAD-ACCEPTANCE-726\n";

async function openSharedFiles(page: Page) {
  // Both tabs contain acceptance.txt. Wait for Shared's own fresh response
  // and list, rather than matching the previous tab during URL navigation.
  const listing = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === "/api/file-browser/v1/shared/folder" &&
      url.searchParams.get("path") === "" &&
      response.request().method() === "GET"
    );
  });
  const personal = page.getByRole("region", { name: "My files", exact: true });
  await expect(personal).toBeVisible();
  const rail = personal.getByRole("link", {
    name: "Company shared",
    exact: true,
  });
  if (await rail.isVisible()) {
    await rail.click();
  } else {
    await personal
      .getByRole("button", { name: "Locations", exact: true })
      .click();
    await page
      .getByRole("dialog")
      .getByRole("link", { name: "Company shared", exact: true })
      .click();
  }
  const response = await listing;
  expect(response.status()).toBe(200);
  await expect(page).toHaveURL(/\/workspace\/files\?tab=shared$/);

  // Verify the data under the browser session's credentials. Chromium can discard
  // a response body from the earlier document before Playwright reads it.
  const folder = await page.request.get(response.url());
  expect(folder.status(), await folder.text()).toBe(200);
  expect(await folder.json()).toMatchObject({
    files: expect.arrayContaining([
      expect.objectContaining({
        kind: "file",
        path: "acceptance.txt",
        url: "/api/shared/acceptance.txt",
      }),
    ]),
    truncated: false,
  });
  const shared = page.getByRole("region", {
    name: "Company shared",
    exact: true,
  });
  const file = shared.getByRole("link", {
    name: "acceptance.txt",
    exact: true,
  });
  await expect(file).toBeVisible();
  await expect(file).toHaveAttribute("href", "/api/shared/acceptance.txt");
  await shared
    .getByRole("button", { name: "More actions for acceptance.txt" })
    .click();
  const details = page.getByRole("dialog", { name: "acceptance.txt" });
  await expect(details).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(details).toBeHidden();
}

async function importFromLinkedConversation(page: Page, sourceUrl: string) {
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await expect(input).toBeVisible();
  // The branded title appears once the page has read feature discovery.
  await expect(page).toHaveTitle(/^New chat - .+$/);
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {
    origin: new URL(sourceUrl).origin,
  });
  await page.evaluate((url) => navigator.clipboard.writeText(url), sourceUrl);
  await input.focus();
  await input.press("Control+v");
  await expect(
    page.getByRole("button", { name: /^Remove conversation reference:/ }),
  ).toBeVisible();
  await input.fill(
    "acceptance:linked-report — bring the report here and read it.",
  );
  const admitted = page.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      new URL(r.url()).pathname.endsWith("/runs/stream"),
  );
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const stream = await admitted;
  expect(stream.status()).toBe(200);
  const source = new URL(sourceUrl).pathname.split("/").at(-1)!;
  const body = stream.request().postDataJSON() as {
    context: { conversation_references: string[] };
  };
  expect(body.context.conversation_references).toEqual([source]);
  await expect(
    page.getByText("I imported and read the linked report.", { exact: true }),
  ).toBeVisible({ timeout: 60_000 });
  await expect(page).toHaveURL(/\/workspace\/chats\/[a-f0-9-]+$/);
  const target = new URL(page.url()).pathname.split("/").at(-1)!;
  expect(target).not.toBe(source);
  await page.reload();
  const receipt = page.getByTestId("conversation-file-import-receipt");
  await expect(receipt).toContainText("acceptance.txt");
  await page.screenshot({
    path: test.info().outputPath("linked-conversation-import.png"),
  });
  const file = await page.request.get(
    `/api/threads/${target}/artifacts/mnt/user-data/uploads/acceptance.txt`,
  );
  expect(file.ok(), await file.text()).toBe(true);
  expect(await file.text()).toBe(artifact);
  const presented = await page.request.get(
    `/api/threads/${target}/presented-files`,
  );
  expect(presented.ok()).toBe(true);
  expect(await presented.json()).toMatchObject({ files: [], has_more: false });
  return target;
}

async function attachFromFirstConversation(page: Page, sourceThread: string) {
  await page.goto("/workspace/chats/new");
  await page.getByTestId("add-attachments-button").click();
  const fromConversation = page.getByRole("button", {
    name: "From a conversation",
  });
  await expect(fromConversation).toBeVisible();
  await page.screenshot({
    path: test.info().outputPath("attach-menu.png"),
    animations: "disabled",
  });
  await fromConversation.click();
  const picker = page.getByRole("dialog", { name: "From a conversation" });
  // This isolated account has exactly one conversation when the picker opens.
  const sources = picker.getByRole("listitem");
  await expect(sources).toHaveCount(1);
  const presented = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname ===
      `/api/threads/${sourceThread}/presented-files`,
  );
  await sources.getByRole("button").click();
  expect((await presented).status()).toBe(200);
  const file = picker.getByRole("button", { name: /^acceptance\.txt/ });
  await expect(file).toBeEnabled();
  await page.screenshot({
    path: test.info().outputPath("conversation-file-picker.png"),
  });
  const imported = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/uploads/from-conversation"),
  );
  await file.click();
  const receipt = await imported;
  expect(receipt.ok(), await receipt.text()).toBe(true);
  expect(await receipt.json()).toMatchObject({
    filename: "acceptance.txt",
    size: Buffer.byteLength(artifact),
    sha256: createHash("sha256").update(artifact).digest("hex"),
    virtual_path: "/mnt/user-data/uploads/acceptance.txt",
  });
  await expect(picker).toBeHidden();
  await expect(
    page.getByRole("button", { name: "Remove acceptance.txt", exact: true }),
  ).toBeVisible();
  await page.getByLabel("Upload files").setInputFiles({
    name: "local.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Local attachment.\n"),
  });
  const input = page.getByPlaceholder("Type your message");
  await input.fill("acceptance:attachments — read both attachments.");
  const sent = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      new URL(request.url()).pathname.endsWith("/runs/stream"),
  );
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const request = await sent;
  const messages = (
    request.postDataJSON() as {
      input: {
        messages: {
          additional_kwargs?: { files?: { filename: string; path: string }[] };
        }[];
      };
    }
  ).input.messages;
  expect(
    messages
      .at(-1)
      ?.additional_kwargs?.files?.map(({ filename, path }) => [filename, path])
      .sort(),
  ).toEqual([
    ["acceptance.txt", "/mnt/user-data/uploads/acceptance.txt"],
    ["local.txt", "/mnt/user-data/uploads/local.txt"],
  ]);
  await expect(
    page.getByText("Both attachments were read.", { exact: true }),
  ).toBeVisible({ timeout: 60_000 });
  await expect(page).toHaveURL(/\/workspace\/chats\/[a-f0-9-]+$/);
  const target = new URL(page.url()).pathname.split("/").at(-1)!;
  expect(target).not.toBe(sourceThread);
  await page.reload();
  await expect(
    page.getByText("Both attachments were read.", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByTitle("acceptance.txt", { exact: true }),
  ).toBeVisible();
  await expect(page.getByTitle("local.txt", { exact: true })).toBeVisible();
  return target;
}

test("production Docker login, upload, streamed tools, files, history and confirmed deletion", async ({
  page,
  context,
}) => {
  test.setTimeout(180_000);
  const email = "acceptance@example.com";
  const password = "synthetic-acceptance-password-123";
  const initialized = await context.request.post("/api/v1/auth/initialize", {
    data: { email: "admin@example.com", password },
  });
  expect([201, 409]).toContain(initialized.status());
  if (initialized.status() === 409) {
    expect(
      ((await initialized.json()) as { detail: { code: string } }).detail.code,
    ).toBe("system_already_initialized");
  }
  await context.clearCookies();
  const registered = await context.request.post("/api/v1/auth/register", {
    data: { email, password },
  });
  expect(registered.status(), await registered.text()).toBe(201);
  await context.clearCookies();
  const rejectedLogin = await context.request.post("/api/v1/auth/login/local", {
    form: { username: email, password: "incorrect-synthetic-password" },
  });
  expect(rejectedLogin.status()).toBe(401);

  await page.goto("/workspace/chats/new");
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  await page.getByLabel("Email address", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  const input = page.getByPlaceholder("Type your message");
  await expect(input).toBeVisible();
  const cookies = await context.cookies();
  expect(
    cookies.find((cookie) => cookie.name === "access_token")?.httpOnly,
  ).toBe(true);
  const csrf = cookies.find((cookie) => cookie.name === "csrf_token")!.value;
  expect(
    (
      await context.request.post("/api/langgraph/threads", {
        data: { metadata: {} },
      })
    ).status(),
  ).toBe(403);

  await page.getByLabel("Upload files").setInputFiles({
    name: "input.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("UPLOAD-ACCEPTANCE-726\n"),
  });
  const streamed = page.waitForResponse(
    (response) =>
      response.url().includes("/runs/stream") &&
      response.request().method() === "POST",
  );
  await input.fill(
    "acceptance:file — read my upload and create the synthetic artifact.",
  );
  // The textbox can appear before model discovery enables submission.
  await expect(
    page.getByRole("button", { name: "Send", exact: true }),
  ).toBeEnabled();
  await input.press("Enter");
  const stream = await streamed;
  expect(stream.status()).toBe(200);
  expect(stream.headers()["content-type"]).toContain("text/event-stream");
  await expect(
    page.getByText("Acceptance complete. Your synthetic artifact is ready.", {
      exact: true,
    }),
  ).toBeVisible({ timeout: 60_000 });
  expect(await stream.finished()).toBeNull();
  await expect(page).toHaveURL(/\/workspace\/chats\/[a-f0-9-]+$/);
  const chatUrl = page.url();
  const thread = new URL(chatUrl).pathname.split("/").at(-1)!;
  const artifactUrl = `/api/threads/${thread}/artifacts/mnt/user-data/outputs/acceptance.txt`;
  const downloaded = await context.request.get(artifactUrl);
  expect(downloaded.ok(), await downloaded.text()).toBe(true);
  expect(await downloaded.text()).toBe(artifact);
  const range = await context.request.get(artifactUrl, {
    headers: { Range: "bytes=0-8" },
  });
  expect(range.status()).toBe(206);
  expect(await range.text()).toBe("Synthetic");

  // The actions use real authenticated endpoints; their resulting lists render in the UI.
  const headers = { "X-CSRF-Token": csrf };
  const kept = await context.request.post(`/api/threads/${thread}/files`, {
    headers,
    data: { path: "/mnt/user-data/outputs/acceptance.txt" },
  });
  expect(kept.ok(), await kept.text()).toBe(true);
  const shared = await context.request.post("/api/shared/publish", {
    headers,
    data: { thread_id: thread, path: "/mnt/user-data/outputs/acceptance.txt" },
  });
  expect(shared.status(), await shared.text()).toBe(201);
  await page.goto("/workspace/files");
  await expect(
    page.getByRole("link", { name: "acceptance.txt", exact: true }),
  ).toBeVisible();
  await openSharedFiles(page);
  await page.screenshot({
    path: `${test.info().outputDir}/files.png`,
    fullPage: true,
  });

  await page.goto(chatUrl);
  await expect(
    page.getByText("Acceptance complete. Your synthetic artifact is ready.", {
      exact: true,
    }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByText("Acceptance complete. Your synthetic artifact is ready.", {
      exact: true,
    }),
  ).toBeVisible();
  await page.screenshot({
    path: `${test.info().outputDir}/chat.png`,
    fullPage: true,
  });

  const destination = await attachFromFirstConversation(page, thread);
  const linkedDestination = await importFromLinkedConversation(page, chatUrl);
  expect(linkedDestination).not.toBe(destination);
  await page.goto(chatUrl);

  const exportStarted = await context.request.post("/api/account/export", {
    headers,
  });
  expect(exportStarted.status(), await exportStarted.text()).toBe(202);
  await expect
    .poll(async () => {
      const status = await context.request.get("/api/account/export");
      expect(status.ok(), await status.text()).toBe(true);
      return ((await status.json()) as { state: string }).state;
    })
    .toBe("ready");
  const exported = await context.request.get("/api/account/export/parts/1");
  expect(exported.ok(), await exported.text()).toBe(true);
  expect(exported.headers()["content-type"]).toContain("application/zip");
  const archive = await exported.body();
  const python = process.env.HARTMESH_ACCEPTANCE_PYTHON;
  if (!python) throw new Error("Run through scripts/docker_acceptance.py");
  // Use an independent ZIP reader, including CRC and actual member contents.
  const exportCheck = execFileSync(
    python,
    [
      "-c",
      `import io, json, sys, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as archive:
    assert archive.testzip() is None
    prefix = "conversations/" + sys.argv[1]
    assert archive.read(prefix + "/files/outputs/acceptance.txt").decode() == sys.argv[2]
    assert archive.read(prefix + "/files/uploads/input.txt") == b"UPLOAD-ACCEPTANCE-726\\n"
    destination = "conversations/" + sys.argv[3]
    assert archive.read(destination + "/files/uploads/acceptance.txt").decode() == sys.argv[2]
    assert archive.read(destination + "/files/uploads/local.txt") == b"Local attachment.\\n"
    assert destination + "/files/outputs/acceptance.txt" not in archive.namelist()
    transcript = json.loads(archive.read(prefix + "/transcript.json"))
    assert "Acceptance complete. Your synthetic artifact is ready." in json.dumps(transcript)
print("export verified")`,
      thread,
      artifact,
      destination,
    ],
    { input: archive, encoding: "utf8", timeout: 10_000 },
  );
  expect(exportCheck.trim()).toBe("export verified");
  expect(
    (await context.request.delete("/api/account/export", { headers })).status(),
  ).toBe(204);
  expect(
    (await context.request.get("/api/account/export/parts/1")).status(),
  ).toBe(404);

  const errorThreadResponse = await context.request.post(
    "/api/langgraph/threads",
    {
      headers,
      data: { metadata: {} },
    },
  );
  expect(errorThreadResponse.ok()).toBe(true);
  const errorThread = (await errorThreadResponse.json()) as {
    thread_id: string;
  };
  await context.request.post(
    `/api/langgraph/threads/${errorThread.thread_id}/runs/wait`,
    {
      headers,
      data: {
        assistant_id: "lead_agent",
        input: { messages: [{ role: "user", content: "acceptance:error" }] },
      },
    },
  );
  const failedRuns = await context.request.get(
    `/api/langgraph/threads/${errorThread.thread_id}/runs`,
  );
  expect(failedRuns.ok()).toBe(true);
  expect(((await failedRuns.json()) as { status: string }[])[0]?.status).toBe(
    "error",
  );
  expect((await context.request.get("/health/ready")).status()).toBe(200);

  const deletionRequests: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "DELETE") deletionRequests.push(request.url());
  });
  // The artifact panel may have collapsed the sidebar at this viewport.
  const sidebar = page.locator('[data-slot="sidebar"][data-state]');
  if ((await sidebar.getAttribute("data-state")) === "collapsed") {
    await page
      .getByRole("button", { name: "Open the menu", exact: true })
      .click();
  }
  await expect(sidebar).toHaveAttribute("data-state", "expanded");
  const row = page
    .locator("[data-sidebar='menu-item']")
    .filter({ has: page.locator(`a[href='/workspace/chats/${thread}']`) });
  await row.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("menuitem", { name: "Delete", exact: true }).click();
  const confirmation = page.getByRole("alertdialog");
  await expect(confirmation).toBeVisible();
  await page.screenshot({
    path: `${test.info().outputDir}/delete-confirmation.png`,
    fullPage: true,
    animations: "disabled",
  });
  await confirmation
    .getByRole("button", { name: "Cancel", exact: true })
    .click();
  await expect(confirmation).not.toBeVisible();
  expect(deletionRequests).toEqual([]);
  expect((await context.request.get(artifactUrl)).status()).toBe(200);

  await row.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("menuitem", { name: "Delete", exact: true }).click();
  const removed = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/api/langgraph/threads/${thread}` &&
      response.request().method() === "DELETE",
  );
  await confirmation
    .getByRole("button", { name: "Delete", exact: true })
    .click();
  expect((await removed).ok()).toBe(true);
  await expect(confirmation).not.toBeVisible();
  await expect(page).toHaveURL(/\/workspace\/chats\/new$/);
  expect((await context.request.get(artifactUrl)).status()).toBe(404);
  await expect(row).toHaveCount(0);
  for (const peer of [destination, linkedDestination]) {
    const importedDownload = await context.request.get(
      `/api/threads/${peer}/artifacts/mnt/user-data/uploads/acceptance.txt`,
    );
    expect(importedDownload.status()).toBe(200);
    expect(await importedDownload.text()).toBe(artifact);
  }

  // Kept and published copies survive removal of their source conversation.
  await page.goto("/workspace/files");
  await expect(
    page.getByRole("link", { name: "acceptance.txt", exact: true }),
  ).toBeVisible();
  await openSharedFiles(page);
  const logout = await context.request.post("/api/v1/auth/logout", { headers });
  expect(logout.ok()).toBe(true);
  await page.reload();
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  expect((await context.request.get("/api/files")).status()).toBe(401);
});
