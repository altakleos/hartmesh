import {
  expect,
  test,
  type Locator,
  type Page,
  type Route,
} from "@playwright/test";

import {
  handleRunStream,
  isSkillsCollection,
  mockLangGraphAPI,
} from "./utils/mock-api";

async function expectDeviceFile(form: Locator, name: string) {
  const chip = form.locator("[data-device-attachment]");
  await expect(chip.getByText(name, { exact: true })).toBeVisible();
  const label = form.getByTitle(name, { exact: true });
  await expect(label).toBeVisible();
  await expect(label).toHaveText(name);
}

async function openLiveComposer(page: Page) {
  await page.goto("/workspace/chats/new");
  await expect(page.getByTestId("add-attachments-button")).toBeVisible();
}

function textFromMessageContent(content: unknown) {
  if (typeof content === "string") {
    return content;
  }
  if (!Array.isArray(content)) {
    return undefined;
  }
  return content
    .map((block) =>
      typeof block === "object" &&
      block !== null &&
      "text" in block &&
      typeof block.text === "string"
        ? block.text
        : "",
    )
    .join("");
}

test.describe("Streaming message actions", () => {
  test("keeps a completed answer copyable while the next turn starts", async ({
    page,
  }) => {
    let streamCalls = 0;
    let releaseSecondStream!: () => void;
    const secondStreamHeld = new Promise<void>((resolve) => {
      releaseSecondStream = resolve;
    });

    const handleCopyRegressionStream = async (route: Route) => {
      streamCalls += 1;
      if (streamCalls === 2) {
        await secondStreamHeld;
      }
      return handleRunStream(route, {}, undefined, {
        responseMessage: {
          type: "ai",
          id: `copy-regression-ai-${streamCalls}`,
          content:
            streamCalls === 1 ? "First completed answer" : "Second answer",
        },
        messageMetadata: {
          langgraph_node: "agent",
          langgraph_step: streamCalls,
        },
      });
    };
    mockLangGraphAPI(page, {
      createdThreadMessages: [
        {
          type: "human",
          id: "copy-regression-human-1",
          content: "First question",
        },
        {
          type: "ai",
          id: "copy-regression-ai-1",
          content: "First completed answer",
        },
      ],
      runStreamHandler: handleCopyRegressionStream,
    });

    try {
      await openLiveComposer(page);
      const textarea = page.getByPlaceholder("Type your message");
      await expect(textarea).toBeVisible({ timeout: 15_000 });

      await textarea.fill("First question");
      await textarea.press("Enter");
      await expect.poll(() => streamCalls).toBe(1);
      await expect(page.getByText("First completed answer")).toBeVisible({
        timeout: 10_000,
      });

      await textarea.fill("Second question");
      await textarea.press("Enter");
      await expect.poll(() => streamCalls).toBe(2);

      const completedTurn = page
        .locator('[data-assistant-turn=""]')
        .filter({ hasText: "First completed answer" });
      await completedTurn.hover();
      await expect(
        completedTurn.getByRole("button", { name: "Copy", exact: true }),
      ).toBeVisible();
    } finally {
      releaseSecondStream();
    }
  });
});

test.describe("Chat workspace", () => {
  test.beforeEach(async ({ page }) => {
    mockLangGraphAPI(page);
  });

  test("new chat page loads with input box", async ({ page }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await expect(page.getByRole("button", { name: /load more/i })).toBeHidden();
  });

  test("omits the composer footer in the Chinese locale", async ({ page }) => {
    await openLiveComposer(page);
    await page.evaluate(() => {
      document.cookie = "locale=zh-CN; path=/; SameSite=Lax";
    });
    await page.reload();

    await expect(page.getByPlaceholder("输入消息")).toBeVisible({
      timeout: 15_000,
    });
    await expect(
      page.getByText("内容由AI生成，重要信息请务必核查", { exact: true }),
    ).toHaveCount(0);
  });

  test("can type a message in the input box", async ({ page }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("Hello, DeerFlow!");
    await expect(textarea).toHaveValue("Hello, DeerFlow!");
  });

  test("restores a draft after reload and clears it after sending", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await textarea.fill("Keep this unfinished draft");

    await page.reload();

    const restoredTextarea = page.getByPlaceholder("Type your message");
    await expect(restoredTextarea).toHaveValue("Keep this unfinished draft");
    await restoredTextarea.press("Enter");
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });

    await page.reload();
    await expect(page.getByPlaceholder("Type your message")).toHaveValue("");
  });

  test("restores a repeated draft that matches the last sent prompt", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await textarea.fill("Repeat this request");
    await textarea.press("Enter");
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
    await expect(textarea).toHaveValue("");

    await textarea.fill("Repeat this request");
    await expect
      .poll(() =>
        page.evaluate(() => Object.values(window.sessionStorage).join("\n")),
      )
      .toContain("Repeat this request");

    await page.reload();
    await expect(page.getByPlaceholder("Type your message")).toHaveValue(
      "Repeat this request",
    );
  });

  test("restores a selected slash skill draft after reload", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await textarea.fill("/dat");
    await textarea.press("Enter");

    await expect(page.getByText("/data-analysis")).toBeVisible();
    const skillInput = page.getByRole("textbox", {
      name: "Message",
    });
    await skillInput.fill("Analyze the latest results");
    await expect
      .poll(() =>
        page.evaluate(() => Object.values(window.sessionStorage).join("\n")),
      )
      .toContain("Analyze the latest results");

    await page.reload();

    await expect(page.getByText("/data-analysis")).toBeVisible();
    await expect(
      page.getByRole("textbox", {
        name: "Message",
      }),
    ).toHaveText("Analyze the latest results");
  });

  test("continues without draft persistence when sessionStorage is blocked", async ({
    page,
  }) => {
    let submittedText: string | undefined;
    await page.addInitScript(() => {
      const realSessionStorage = window.sessionStorage;
      Reflect.set(window, "__blockComposerDraftStorage", false);
      Object.defineProperty(window, "sessionStorage", {
        configurable: true,
        get() {
          if (Reflect.get(window, "__blockComposerDraftStorage") === true) {
            throw new DOMException("Blocked", "SecurityError");
          }
          return realSessionStorage;
        },
      });
    });
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      submittedText = textFromMessageContent(content);
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await page.evaluate(() => {
      Reflect.set(window, "__blockComposerDraftStorage", true);
    });
    const runRequest = page.waitForRequest(
      (request) =>
        request.method() === "POST" && request.url().endsWith("/runs/stream"),
    );
    await textarea.fill("Send while storage is blocked");
    await textarea.press("Enter");

    expect((await runRequest).postDataJSON()).toMatchObject({
      context: { reply_in_interface: true },
    });

    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe("Send while storage is blocked");
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("does not rewrite an accepted attachment draft from a stale debounce", async ({
    page,
  }) => {
    let releaseUpload!: () => void;
    const uploadHeld = new Promise<void>((resolve) => {
      releaseUpload = resolve;
    });
    let uploadStarted = false;
    let submittedText: string | undefined;

    await page.route("**/api/threads/*/uploads", async (route) => {
      uploadStarted = true;
      await uploadHeld;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          success: true,
          message: "Uploaded",
          files: [
            {
              filename: "notes.txt",
              size: 12,
              path: "notes.txt",
              virtual_path: "/mnt/user-data/uploads/notes.txt",
              artifact_url: "/api/threads/test/uploads/notes.txt",
              extension: ".txt",
            },
          ],
        }),
      });
    });
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      submittedText = textFromMessageContent(content);
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await page.getByLabel("Upload files").setInputFiles({
      name: "notes.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("fake notes"),
    });
    await textarea.fill("Send this immediately");
    await textarea.press("Enter");

    await expect.poll(() => uploadStarted).toBe(true);
    await page.waitForTimeout(500);
    expect(submittedText).toBeUndefined();
    expect(
      await page.evaluate(() =>
        Object.values(window.sessionStorage).join("\n"),
      ),
    ).toContain("Send this immediately");

    releaseUpload();
    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe("Send this immediately");
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });

    // A pending upload retains the draft. Once the send is admitted, neither
    // its old debounce nor the new conversation's persistence key may save it.
    await expect
      .poll(() =>
        page.evaluate(() => Object.values(window.sessionStorage).join("\n")),
      )
      .not.toContain("Send this immediately");
    await page.waitForTimeout(500);
    expect(
      await page.evaluate(() =>
        Object.values(window.sessionStorage).join("\n"),
      ),
    ).not.toContain("Send this immediately");

    await page.reload();
    await expect(page.getByPlaceholder("Type your message")).toHaveValue("");
  });

  test("polishes draft input before sending", async ({ page }) => {
    let polishRequest: { text?: string; model_name?: string } | undefined;
    let submittedText: string | undefined;
    let finishPolish!: () => void;
    const polishCanFinish = new Promise<void>((resolve) => {
      finishPolish = resolve;
    });

    await page.route("**/api/input-polish", async (route) => {
      polishRequest = route.request().postDataJSON() as {
        text?: string;
        model_name?: string;
      };
      await polishCanFinish;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          rewritten_text: "Please summarize the uploaded report clearly.",
          changed: true,
        }),
      });
    });
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      if (typeof content === "string") {
        submittedText = content;
      } else if (Array.isArray(content)) {
        submittedText = content
          .map((block) =>
            typeof block === "object" &&
            block !== null &&
            "text" in block &&
            typeof block.text === "string"
              ? block.text
              : "",
          )
          .join("");
      }
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("summarize report");
    await page.getByTestId("composer-options").click();
    await page.getByTestId("polish-input-button").click();

    await expect
      .poll(() => polishRequest?.text, { timeout: 10_000 })
      .toBe("summarize report");
    expect(polishRequest?.model_name).toBeUndefined();
    await expect(textarea).toBeDisabled();
    await expect(page.getByText("Polishing input...")).toBeVisible();

    finishPolish();

    await expect(textarea).toHaveValue(
      "Please summarize the uploaded report clearly.",
    );
    await expect(textarea).toBeEnabled();
    await page.getByTestId("composer-options").click();
    await expect(page.getByTestId("polish-input-button")).toHaveAccessibleName(
      "Undo polish",
    );
    await page.keyboard.press("Escape");

    await textarea.press("Enter");

    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe("Please summarize the uploaded report clearly.");
  });

  test("undoes polished draft from the polish button", async ({ page }) => {
    await page.route("**/api/input-polish", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          rewritten_text: "Please summarize the uploaded report clearly.",
          changed: true,
        }),
      }),
    );

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("summarize report");
    await page.getByTestId("composer-options").click();
    await page.getByTestId("polish-input-button").click();

    await expect(textarea).toHaveValue(
      "Please summarize the uploaded report clearly.",
    );

    await page.getByTestId("composer-options").click();
    const polishButton = page.getByTestId("polish-input-button");
    await expect(polishButton).toHaveAccessibleName("Undo polish");
    await polishButton.click();

    await expect(textarea).toHaveValue("summarize report");
    await page.getByTestId("composer-options").click();
    await expect(polishButton).toHaveAccessibleName(
      "Improve the wording of my message",
    );
  });

  test("cancels an in-flight polish request", async ({ page }) => {
    // Hold the polish response open so the request stays in flight while we
    // exercise the cancel affordance.
    let releasePolish!: () => void;
    const polishHeld = new Promise<void>((resolve) => {
      releasePolish = resolve;
    });
    await page.route("**/api/input-polish", async (route) => {
      await polishHeld;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          rewritten_text: "Please summarize the uploaded report clearly.",
          changed: true,
        }),
      });
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("summarize report");
    await page.getByTestId("composer-options").click();
    await page.getByTestId("polish-input-button").click();

    await expect(page.getByText("Polishing input...")).toBeVisible();
    await expect(textarea).toBeDisabled();

    await page.getByTestId("cancel-polish-input-button").click();

    // Cancelling aborts the request, re-enables the composer, and leaves the
    // original draft untouched (no rewrite applied).
    await expect(page.getByText("Polishing input...")).toBeHidden();
    await expect(textarea).toBeEnabled();
    await expect(textarea).toHaveValue("summarize report");
    await page.getByTestId("composer-options").click();
    await expect(page.getByTestId("polish-input-button")).toHaveAccessibleName(
      "Improve the wording of my message",
    );

    releasePolish();
  });

  test("suggests matching skills after a leading slash", async ({ page }) => {
    let submittedText: string | undefined;
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      if (typeof content === "string") {
        submittedText = content;
      } else if (Array.isArray(content)) {
        submittedText = content
          .map((block) =>
            typeof block === "object" &&
            block !== null &&
            "text" in block &&
            typeof block.text === "string"
              ? block.text
              : "",
          )
          .join("");
      }
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/dat");
    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeVisible();
    await expect(
      page.getByRole("option", { name: /disabled-skill/i }),
    ).toBeHidden();

    await textarea.press("Enter");

    await expect(page.getByText("/data-analysis")).toBeVisible();
    const skillInput = page.getByRole("textbox", {
      name: "Message",
    });
    await expect(skillInput).toBeVisible();

    await skillInput.fill("summarize this dataset");
    await skillInput.press("Enter");

    await expect
      .poll(() => submittedText)
      .toBe("/data-analysis summarize this dataset");
  });

  test("reopens the skill list with a slash after a skill is selected", async ({
    page,
  }) => {
    let submittedText: string | undefined;
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      submittedText = textFromMessageContent(
        body.input?.messages?.at(-1)?.content,
      );
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/dat");
    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeVisible();
    await textarea.press("Enter");
    await expect(page.getByText("/data-analysis")).toBeVisible();

    const skillInput = page.getByRole("textbox", {
      name: "Message",
    });
    await expect(skillInput).toBeVisible();

    await skillInput.pressSequentially("/");

    const dataAnalysis = page.getByRole("option", { name: /data-analysis/i });
    const frontendDesign = page.getByRole("option", {
      name: /frontend-design/i,
    });
    await expect(dataAnalysis).toBeVisible();
    await expect(frontendDesign).toBeVisible();
    // Builtin commands own the whole composer line, so they stay out of the
    // list while a skill is selected even though an empty query matches them.
    await expect(page.getByRole("option", { name: /goal/i })).toBeHidden();

    await skillInput.pressSequentially("fro");
    await expect(frontendDesign).toHaveAttribute("aria-selected", "true");

    await skillInput.press("Enter");

    await expect(page.getByText("/frontend-design")).toBeVisible();
    await expect(page.getByText("/data-analysis")).toBeHidden();

    await skillInput.pressSequentially("polish the composer");
    await skillInput.press("Enter");

    await expect
      .poll(() => submittedText)
      .toBe("/frontend-design polish the composer");
  });

  test("does not offer a skill whose name a slash command owns", async ({
    page,
  }) => {
    // Registered after the shared mock, so it wins: nothing rejects these
    // names when the skill is created.
    const catalog = page.waitForRequest(
      (request) =>
        request.method() === "GET" &&
        isSkillsCollection(new URL(request.url())),
    );
    await page.route(isSkillsCollection, (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          skills: [
            {
              name: "data-analysis",
              description: "Analyze structured data and produce charts.",
              category: "public",
              enabled: true,
            },
            {
              name: "compact",
              description: "A custom skill named after a builtin command.",
              category: "custom",
              enabled: true,
            },
            {
              name: "status",
              description: "A custom skill named after a reserved command.",
              category: "custom",
              enabled: true,
            },
          ],
        }),
      }),
    );

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/comp");
    expect(new URL((await catalog).url()).search).toBe("");
    // Reserved outside chip mode: the builtin is offered, the skill is not.
    await expect(
      page.getByRole("option", { name: /compact/i }),
    ).toHaveAccessibleName(/Compact earlier context/i);

    // A contract-reserved name has no builtin standing in for it, so the list
    // is empty rather than showing a skill both slash parsers would refuse.
    await textarea.fill("/stat");
    await expect(page.getByRole("option", { name: /status/i })).toBeHidden();

    await textarea.fill("/dat");
    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeVisible();
    await textarea.press("Enter");
    await expect(page.getByText("/data-analysis")).toBeVisible();

    const skillInput = page.getByRole("textbox", {
      name: "Message",
    });
    await skillInput.pressSequentially("/comp");

    // Reserved in chip mode too. Selecting it would set a `/compact` chip that
    // `parseCompactCommand` intercepts on submit, so context compaction would
    // run instead of the skill.
    await expect(page.getByRole("option", { name: /compact/i })).toBeHidden();

    await skillInput.fill("/stat");
    await expect(page.getByRole("option", { name: /status/i })).toBeHidden();
  });

  test("goal command sets a goal and starts an agent run", async ({ page }) => {
    let streamCalls = 0;
    await openLiveComposer(page);
    await page.route("**/runs/stream", (route) => {
      streamCalls += 1;
      return route.fallback();
    });

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/go");
    await expect(page.getByRole("option", { name: /goal/i })).toBeVisible();

    await textarea.fill("/goal finish all tests");
    await textarea.press("Enter");

    await expect(
      page.locator("span.font-medium", { hasText: "finish all tests" }),
    ).toBeVisible();
    await expect.poll(() => streamCalls).toBe(1);
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
  });

  test("goal command keeps the welcome header clear of the goal status", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill(
      "/goal finish a small repo check and report the result",
    );
    await textarea.press("Enter");

    const goal = page.locator("span.font-medium", {
      hasText: "finish a small repo check",
    });
    await expect(goal).toBeVisible();
    await expect(page.getByText(/welcome to/i)).toBeHidden();

    const overlaps = await page.evaluate(() => {
      const welcome = [...document.querySelectorAll("p")].find((el) =>
        el.textContent?.toLowerCase().includes("welcome to"),
      );
      const goal = [...document.querySelectorAll("span")].find((el) =>
        el.textContent?.includes(
          "finish a small repo check and report the result",
        ),
      );
      if (!welcome || !goal) {
        return false;
      }
      const welcomeRect = welcome.getBoundingClientRect();
      const goalRect = goal.getBoundingClientRect();
      return !(
        welcomeRect.right < goalRect.left ||
        goalRect.right < welcomeRect.left ||
        welcomeRect.bottom < goalRect.top ||
        goalRect.bottom < welcomeRect.top
      );
    });
    expect(overlaps).toBe(false);
  });

  test("uses arrow keys to navigate skill suggestions before prompt history", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/");

    const dataAnalysis = page.getByRole("option", {
      name: /data-analysis/i,
    });
    const frontendDesign = page.getByRole("option", {
      name: /frontend-design/i,
    });
    await expect(dataAnalysis).toBeVisible();
    await expect(frontendDesign).toBeVisible();
    await expect(dataAnalysis).toHaveAttribute("aria-selected", "true");

    await textarea.press("ArrowDown");

    await expect(textarea).toHaveValue("/");
    await expect(dataAnalysis).toHaveAttribute("aria-selected", "false");
    await expect(frontendDesign).toHaveAttribute("aria-selected", "true");

    await textarea.press("ArrowUp");

    await expect(textarea).toHaveValue("/");
    await expect(dataAnalysis).toHaveAttribute("aria-selected", "true");
    await expect(frontendDesign).toHaveAttribute("aria-selected", "false");

    await textarea.press("ArrowDown");
    await textarea.press("Enter");

    await expect(page.getByText("/frontend-design")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Message" })).toBeVisible();
  });

  test("keeps Shift+Enter as newline while skill suggestions are visible", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("/dat");
    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeVisible();

    await textarea.press("Shift+Enter");

    await expect(textarea).toHaveValue("/dat\n");
    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeHidden();
  });

  test("does not suggest skills for slash text away from the prompt start", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("please /dat");

    await expect(
      page.getByRole("option", { name: /data-analysis/i }),
    ).toBeHidden();
  });

  test("sending a message triggers API call and shows response", async ({
    page,
  }) => {
    let streamCalled = false;
    await page.route("**/runs/stream", (route) => {
      streamCalled = true;
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("Hello");
    await textarea.press("Enter");

    await expect.poll(() => streamCalled, { timeout: 10_000 }).toBeTruthy();

    // The AI response should appear in the chat
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
  });

  test(
    "sends literal bracketed words unchanged",
    { tag: "@phone" },
    async ({ page }) => {
      const prompt =
        "Use [topic] as the heading and cite [source](https://example.com).";
      let submittedText: string | undefined;
      await page.route("**/runs/stream", (route) => {
        const body = route.request().postDataJSON() as {
          input?: { messages?: Array<{ content?: unknown }> };
        };
        submittedText = textFromMessageContent(
          body.input?.messages?.at(-1)?.content,
        );
        return handleRunStream(route);
      });

      await openLiveComposer(page);
      const input = page.getByRole("textbox", { name: "Message", exact: true });
      await input.fill(prompt);
      await page.getByRole("button", { name: "Send", exact: true }).click();

      await expect.poll(() => submittedText, { timeout: 10_000 }).toBe(prompt);
      await expect(input).toHaveValue("");
    },
  );

  test("blocks suggestion template placeholders until replaced", async ({
    page,
  }) => {
    let streamCalled = false;
    let submittedText: string | undefined;
    await page.route("**/runs/stream", (route) => {
      streamCalled = true;
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      if (typeof content === "string") {
        submittedText = content;
      } else if (Array.isArray(content)) {
        submittedText = content
          .map((block) =>
            typeof block === "object" &&
            block !== null &&
            "text" in block &&
            typeof block.text === "string"
              ? block.text
              : "",
          )
          .join("");
      }
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill(
      "Conduct a deep dive research on [topic], and summarize the findings.",
    );

    await textarea.press("Enter");
    await page.waitForTimeout(500);

    expect(streamCalled).toBe(false);
    await expect(textarea).toHaveValue(
      "Conduct a deep dive research on [topic], and summarize the findings.",
    );
    await expect
      .poll(
        () =>
          textarea.evaluate((element) => {
            const input = element as HTMLTextAreaElement;
            return input.value.slice(input.selectionStart, input.selectionEnd);
          }),
        { timeout: 5_000 },
      )
      .toBe("[topic]");

    await textarea.pressSequentially("AI agents");
    await expect(textarea).toHaveValue(
      "Conduct a deep dive research on AI agents, and summarize the findings.",
    );

    await textarea.press("Enter");

    await expect.poll(() => streamCalled, { timeout: 10_000 }).toBeTruthy();
    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe(
        "Conduct a deep dive research on AI agents, and summarize the findings.",
      );
  });

  test("slash skill command is submitted as normal chat text", async ({
    page,
  }) => {
    const slashCommand = "/data-analysis analyze uploads/foo.csv";
    let submittedText: string | undefined;
    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: { messages?: Array<{ content?: unknown }> };
      };
      const content = body.input?.messages?.at(-1)?.content;
      if (typeof content === "string") {
        submittedText = content;
      } else if (Array.isArray(content)) {
        submittedText = content
          .map((block) =>
            typeof block === "object" &&
            block !== null &&
            "text" in block &&
            typeof block.text === "string"
              ? block.text
              : "",
          )
          .join("");
      }
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill(slashCommand);
    await textarea.press("Enter");

    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe(slashCommand);
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("slash skill command with attachment preserves command text and file metadata", async ({
    page,
  }) => {
    const slashCommand = "/data-analysis analyze report.docx";
    let uploadCalled = false;
    let submittedText: string | undefined;
    let submittedFiles:
      | Array<{ filename?: string; path?: string; status?: string }>
      | undefined;

    await page.route("**/api/threads/*/uploads", async (route) => {
      uploadCalled = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          success: true,
          message: "Uploaded",
          files: [
            {
              filename: "report.docx",
              size: 12,
              path: "report.docx",
              virtual_path: "/mnt/user-data/uploads/report.docx",
              artifact_url: "/api/threads/test/uploads/report.docx",
              extension: ".docx",
            },
          ],
        }),
      });
    });

    await page.route("**/runs/stream", (route) => {
      const body = route.request().postDataJSON() as {
        input?: {
          messages?: Array<{
            content?: unknown;
            additional_kwargs?: {
              files?: Array<{
                filename?: string;
                path?: string;
                status?: string;
              }>;
            };
          }>;
        };
      };
      const message = body.input?.messages?.at(-1);
      const content = message?.content;
      if (typeof content === "string") {
        submittedText = content;
      } else if (Array.isArray(content)) {
        submittedText = content
          .map((block) =>
            typeof block === "object" &&
            block !== null &&
            "text" in block &&
            typeof block.text === "string"
              ? block.text
              : "",
          )
          .join("");
      }
      submittedFiles = message?.additional_kwargs?.files;
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await page.getByLabel("Upload files").setInputFiles({
      name: "report.docx",
      mimeType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      buffer: Buffer.from("fake docx"),
    });

    await textarea.fill(slashCommand);
    await textarea.press("Enter");

    await expect.poll(() => uploadCalled, { timeout: 10_000 }).toBeTruthy();
    await expect
      .poll(() => submittedText, { timeout: 10_000 })
      .toBe(slashCommand);
    await expect
      .poll(() => submittedFiles, { timeout: 10_000 })
      .toEqual([
        {
          filename: "report.docx",
          size: 12,
          path: "/mnt/user-data/uploads/report.docx",
          status: "uploaded",
        },
      ]);
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
  });

  test("shows gateway upload limits on the attachment entry point", async ({
    page,
  }) => {
    await openLiveComposer(page);

    const addAttachments = page.getByTestId("add-attachments-button");
    await expect(addAttachments).toBeVisible({ timeout: 15_000 });
    await addAttachments.click();

    const sheet = page.getByRole("dialog", { name: "Attach a file" });
    await expect(sheet).toContainText("50 MB");
    await expect(sheet).toContainText("100 MB");
  });

  test("shows structured upload errors as readable messages", async ({
    page,
  }) => {
    await page.route("**/api/threads/*/uploads", (route) =>
      route.fulfill({
        status: 422,
        contentType: "application/json",
        body: JSON.stringify({
          detail: [
            {
              type: "missing",
              loc: ["body", "files"],
              msg: "Field required",
              input: null,
            },
          ],
        }),
      }),
    );

    await openLiveComposer(page);
    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await page.getByLabel("Upload files").setInputFiles({
      name: "report.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("report"),
    });
    await textarea.fill("Summarize this report");
    await textarea.press("Enter");

    const errorToast = page
      .locator("[data-sonner-toast]")
      .filter({ hasText: "body.files: Field required" });
    await expect(errorToast).toBeVisible();
    await expect(errorToast).not.toContainText("[object Object]");
  });

  test("rejects an oversized attachment before upload", async ({ page }) => {
    let uploadCalled = false;
    await page.route("**/api/threads/*/uploads", (route) => {
      if (route.request().method() === "POST") {
        uploadCalled = true;
      }
      return route.fallback();
    });
    await page.route("**/api/threads/*/uploads/limits", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          max_files: 10,
          max_file_size: 5,
          max_total_size: 20,
        }),
      }),
    );

    await openLiveComposer(page);
    const addAttachments = page.getByTestId("add-attachments-button");
    await addAttachments.click();
    await expect(
      page.getByRole("dialog", { name: "Attach a file" }),
    ).toContainText("5 byte");
    await page.keyboard.press("Escape");

    await page.getByLabel("Upload files").setInputFiles({
      name: "too-large.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("123456"),
    });

    await expect(
      page
        .getByTestId("composer-status")
        .getByRole("alert")
        .filter({ hasText: "too-large.txt" }),
    ).toBeVisible();
    await expect(page.locator("form").getByText("too-large.txt")).toBeHidden();

    const textarea = page.locator('textarea[name="message"]');
    await textarea.fill("Continue without the rejected attachment");
    await textarea.press("Enter");
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
    expect(uploadCalled).toBe(false);
  });

  test("keeps valid attachments in order when the total limit is exceeded", async ({
    page,
  }) => {
    await page.route("**/api/threads/*/uploads/limits", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          max_files: 3,
          max_file_size: 10,
          max_total_size: 5,
        }),
      }),
    );

    await openLiveComposer(page);
    const addAttachments = page.getByTestId("add-attachments-button");
    await addAttachments.click();
    await expect(
      page.getByRole("dialog", { name: "Attach a file" }),
    ).toContainText("5 byte");
    await page.keyboard.press("Escape");

    await page.getByLabel("Upload files").setInputFiles([
      {
        name: "first.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("1234"),
      },
      {
        name: "over-total.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("12"),
      },
      {
        name: "second.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("1"),
      },
    ]);

    const promptForm = page.locator("form").filter({
      has: page.locator('textarea[name="message"]'),
    });
    await expectDeviceFile(promptForm, "first.txt");
    await expectDeviceFile(promptForm, "second.txt");
    await expect(promptForm.getByText("over-total.txt")).toBeHidden();
    await expect(
      page
        .getByTestId("composer-status")
        .getByRole("alert")
        .filter({ hasText: "5 byte" }),
    ).toBeVisible();
  });

  test("keeps attachments visible while upload submit is pending", async ({
    page,
  }) => {
    let releaseUpload!: () => void;
    const uploadCanFinish = new Promise<void>((resolve) => {
      releaseUpload = resolve;
    });
    let uploadStarted!: () => void;
    const uploadStartedPromise = new Promise<void>((resolve) => {
      uploadStarted = resolve;
    });

    await page.route("**/api/threads/*/uploads", async (route) => {
      uploadStarted();
      await uploadCanFinish;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          success: true,
          message: "Uploaded",
          files: [
            {
              filename: "report.docx",
              size: 12,
              path: "report.docx",
              virtual_path: "/mnt/user-data/uploads/report.docx",
              artifact_url: "/api/threads/test/uploads/report.docx",
              extension: ".docx",
            },
          ],
        }),
      });
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    const promptForm = page.locator("form").filter({ has: textarea });

    await page.getByLabel("Upload files").setInputFiles({
      name: "report.docx",
      mimeType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      buffer: Buffer.from("fake docx"),
    });
    await expectDeviceFile(promptForm, "report.docx");

    await textarea.fill("Summarize this document");
    await textarea.press("Enter");

    await uploadStartedPromise;
    await expectDeviceFile(promptForm, "report.docx");

    releaseUpload();
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
    await expect(promptForm.getByText("report.docx")).toBeHidden();
  });

  for (const locale of ["en-US", "zh-CN"]) {
    test(`requests follow-up suggestions in the active ${locale} locale`, async ({
      page,
      baseURL,
    }) => {
      await page
        .context()
        .addCookies([{ name: "locale", value: locale, url: baseURL! }]);
      await page.route("**/api/suggestions/config", (route) =>
        route.fulfill({ json: { enabled: true, max_suggestions: 3 } }),
      );
      const configLoaded = page.waitForResponse("**/api/suggestions/config");
      await openLiveComposer(page);
      await configLoaded;
      const textarea = page.locator('textarea[name="message"]');
      await textarea.fill("test");
      const requested = page.waitForRequest("**/api/threads/*/suggestions");
      await textarea.press("Enter");
      expect((await requested).postDataJSON()).toMatchObject({ locale });
    });
  }

  test("does not fetch follow-up suggestions when disabled in config", async ({
    page,
  }) => {
    await page.route("**/api/suggestions/config", (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ enabled: false }),
      });
    });

    let suggestionsFetched = false;
    await page.route("**/api/threads/*/suggestions", (route) => {
      suggestionsFetched = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ suggestions: [] }),
      });
    });

    let streamCalled = false;
    await page.route("**/runs/stream", (route) => {
      streamCalled = true;
      return handleRunStream(route);
    });

    await openLiveComposer(page);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });

    await textarea.fill("Hello");
    await textarea.press("Enter");

    await expect.poll(() => streamCalled, { timeout: 10_000 }).toBeTruthy();
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible({
      timeout: 10_000,
    });
    await page.waitForTimeout(1000);
    expect(suggestionsFetched).toBe(false);
  });
});
