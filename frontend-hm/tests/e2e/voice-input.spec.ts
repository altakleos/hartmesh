import { expect, test, type Page } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";
import { expectPressableTarget } from "./utils/pressable-target";

// Real Chromium MediaRecorder, with a synthetic microphone. Only the remote
// feature/transcription endpoints are replaced; no speech service is required.
test.use({
  launchOptions: ({ browserName }, setOptions) =>
    setOptions(
      browserName === "chromium"
        ? {
            args: [
              "--use-fake-ui-for-media-stream",
              "--use-fake-device-for-media-stream",
            ],
          }
        : {},
    ),
});

const syntheticMicrophone = "Requires Chromium's synthetic microphone";

async function configure(
  page: Page,
  voice: unknown = {
    enabled: true,
    max_audio_bytes: 10485760,
    max_duration_seconds: 120,
  },
) {
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: true },
        agent_instances: {
          enabled: true,
          execution: "ready",
          reason: null,
          synths: { allowed: 8, in_use: 1, per_user: 3, mine: 1 },
        },
        browser_control: { enabled: false },
        mcp_tasks: { enabled: false },
        knowledge_base: { scope_selection_enabled: false },
        voice_input: voice,
      },
    }),
  );
}

async function startRecording(page: Page) {
  await page.getByTestId("voice-transcription-button").click();
  await expect(page.getByTestId("voice-input-status")).toContainText(
    "Recording",
  );
  // Wait for a real encoded chunk, not just an empty MediaRecorder header.
  await page.waitForTimeout(400);
}

test.beforeEach(async ({ page }) => {
  mockLangGraphAPI(page, {
    agents: [
      {
        name: "test-agent",
        description: "Test agent",
        system_prompt: "Synthetic test agent",
      },
    ],
    threads: [
      { thread_id: MOCK_THREAD_ID, title: "Another conversation" },
      {
        thread_id: "bound-conversation",
        title: "Managed synth conversation",
        agent_instance: {
          id: "managed",
          name: "Managed synth",
          status: "active",
          requester_id: "default",
        },
      },
    ],
  });
});

for (const [name, feature] of [
  ["missing", undefined],
  ["disabled", { enabled: false }],
  ["invalid", { enabled: true }],
] as const) {
  test(
    `${name} configuration keeps browser dictation and disables its shortcut`,
    { tag: "@phone" },
    async ({ page, hasTouch }) => {
      const width = hasTouch ? 360 : 1280;
      await page.setViewportSize({ width, height: hasTouch ? 640 : 800 });
      // Explicit undefined would select configure's default.
      await configure(page, feature ?? null);
      await page.addInitScript(() => {
        Object.defineProperty(window, "SpeechRecognition", {
          value: class Recognition {},
          configurable: true,
        });
      });
      let uploads = 0;
      page.on("request", (r) => {
        if (r.url().endsWith("/voice-input/transcribe")) uploads++;
      });
      await page.goto("/workspace/chats/new");
      const input = page.getByPlaceholder("Type your message");
      await input.fill("Draft");
      await input.press("Control+m");
      await expect(page.getByTestId("voice-transcription-button")).toHaveCount(
        0,
      );
      const voice = page.getByTestId("voice-input-button");
      const attach = page.getByRole("button", { name: "Attach", exact: true });
      await expect(voice).toBeVisible();
      await expect(voice).toHaveAccessibleName("Speak your message");
      await expect(voice).toHaveAttribute("aria-pressed", "false");
      const mic = (await voice.locator("svg").boundingBox())!;
      const paperclip = (await attach.locator("svg").boundingBox())!;
      expect([mic.width, mic.height]).toEqual([
        paperclip.width,
        paperclip.height,
      ]);
      if (hasTouch) {
        const target = (await voice.boundingBox())!;
        expect(target.width).toBeGreaterThanOrEqual(44);
        expect(target.height).toBeGreaterThanOrEqual(44);
      }
      await expect(page.getByTestId("voice-input-status")).toHaveCount(0);
      await expect(input).toHaveValue("Draft");
      expect(uploads).toBe(0);
    },
  );
}

for (const path of [
  "/workspace/chats/bound-conversation",
  "/workspace/agents/test-agent/chats/bound-conversation",
]) {
  test(`opening a managed conversation at ${path} cannot offer external recording`, async ({
    page,
  }) => {
    await configure(page);
    await page.goto(path);
    await expect(page.getByTestId("voice-input-button")).toBeVisible();
    await expect(page.getByTestId("voice-transcription-button")).toHaveCount(0);
  });
}

test("feature request failure keeps browser dictation", async ({ page }) => {
  await page.route("**/api/features", (route) =>
    route.fulfill({ status: 503, json: {} }),
  );
  await page.goto("/workspace/chats/new");
  await expect(page.getByPlaceholder("Type your message")).toBeVisible();
  await expect(page.getByTestId("voice-transcription-button")).toHaveCount(0);
});

test("records from the composer, uploads real audio once, then polishes the transcript", async ({
  page,
}, testInfo) => {
  await configure(page);
  let uploads = 0;
  let audioBytes = 0;
  let audioType = "";
  let polishedText: string | undefined;
  await page.route("**/api/voice-input/transcribe", (route) => {
    uploads++;
    audioBytes = route.request().postDataBuffer()?.length ?? 0;
    audioType = route.request().headers()["content-type"] ?? "";
    expect(route.request().headers()["x-hartmesh-voice-viewer"]).toBe(
      "default",
    );
    return route.fulfill({ json: { text: "research energy storage" } });
  });
  await page.route("**/api/input-polish", (route) => {
    polishedText = (route.request().postDataJSON() as { text: string }).text;
    return route.fulfill({
      json: {
        rewritten_text:
          "Please research energy storage and provide a structured report.",
        changed: true,
      },
    });
  });
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await input.fill("Task:");
  await expect(page.getByTestId("voice-transcription-button")).toBeEnabled();
  await page.screenshot({ path: testInfo.outputPath("voice-input-entry.png") });
  await testInfo.attach("Configured voice input beside Send", {
    path: testInfo.outputPath("voice-input-entry.png"),
    contentType: "image/png",
  });
  await startRecording(page);
  await page.screenshot({
    path: testInfo.outputPath("voice-input-recording.png"),
  });
  await testInfo.attach("Recording status and cancel", {
    path: testInfo.outputPath("voice-input-recording.png"),
    contentType: "image/png",
  });
  await expect(input).toHaveValue("Task:");
  await expect(page.getByTestId("composer-options")).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Send", exact: true }),
  ).toBeDisabled();
  await input.press("Enter");
  await expect(input).toHaveValue("Task: research energy storage");
  expect(uploads).toBe(1);
  expect(audioBytes).toBeGreaterThan(100);
  expect(audioType).toContain("audio/webm");
  await page.getByTestId("composer-options").click();
  await page.getByTestId("polish-input-button").click();
  await expect.poll(() => polishedText).toBe("Task: research energy storage");
  await expect(input).toHaveValue(
    "Please research energy storage and provide a structured report.",
  );
  await page.getByTestId("composer-options").click();
  await page.getByTestId("polish-input-button").click();
  await expect(input).toHaveValue("Task: research energy storage");
  const micBox = (await page
    .getByTestId("voice-transcription-button")
    .boundingBox())!;
  const sendBox = (await page
    .getByRole("button", { name: "Send", exact: true })
    .boundingBox())!;
  expect(micBox.x + micBox.width).toBeLessThanOrEqual(sendBox.x);
  expect(
    Math.abs(sendBox.y + sendBox.height / 2 - (micBox.y + micBox.height / 2)),
  ).toBeLessThanOrEqual(2);
});

test("cancel releases the microphone and preserves the draft without upload", async ({
  page,
}) => {
  await configure(page);
  let uploads = 0;
  page.on("request", (r) => {
    if (r.url().endsWith("/voice-input/transcribe")) uploads++;
  });
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await input.fill("Keep my draft");
  await startRecording(page);
  await input.press("Escape");
  await expect(page.getByTestId("voice-input-status")).toBeHidden();
  await expect(input).toHaveValue("Keep my draft");
  expect(uploads).toBe(0);
  await startRecording(page);
  await page.getByRole("button", { name: "Cancel voice input" }).click();
  await expect(page.getByTestId("voice-input-status")).toBeHidden();
});

test("transcription failure preserves the draft and allows retry", async ({
  page,
}) => {
  await configure(page);
  await page.route("**/api/voice-input/transcribe", (route) =>
    route.fulfill({ status: 502, json: { detail: "unavailable" } }),
  );
  await page.goto("/workspace/chats/new");
  const input = page.getByPlaceholder("Type your message");
  await input.fill("Original");
  await startRecording(page);
  await input.press("Control+m");
  await expect(
    page.getByText("Voice input failed. Please try again."),
  ).toBeVisible();
  await expect(input).toHaveValue("Original");
  await expect(page.getByTestId("voice-input-status")).toBeHidden();
  await startRecording(page);
});

for (const action of ["edit", "navigate"] as const) {
  test(`${action} while transcribing ignores the late response`, async ({
    page,
  }) => {
    await configure(page);
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
      finish = resolve;
    });
    await page.route("**/api/voice-input/transcribe", async (route) => {
      await pending;
      await route
        .fulfill({ json: { text: "stale result" } })
        .catch(() => undefined);
    });
    await page.goto("/workspace/chats/new");
    const input = page.getByPlaceholder("Type your message");
    await input.fill("Draft");
    await startRecording(page);
    await input.press("Enter");
    await expect(page.getByTestId("voice-input-status")).toContainText(
      "Transcribing",
    );
    if (action === "edit") await input.fill("My edited draft");
    else {
      await page
        .getByRole("link", { name: "Another conversation", exact: true })
        .click();
      await expect(page).toHaveURL(new RegExp(`/chats/${MOCK_THREAD_ID}$`));
    }
    finish();
    await expect(page.getByTestId("voice-input-status")).toBeHidden();
    await expect(input).toHaveValue(action === "edit" ? "My edited draft" : "");
  });
}

test("recording stops automatically at the configured duration", async ({
  page,
}) => {
  await configure(page, {
    enabled: true,
    max_audio_bytes: 10485760,
    max_duration_seconds: 1,
  });
  await page.route("**/api/voice-input/transcribe", (route) =>
    route.fulfill({ json: { text: "Automatic stop" } }),
  );
  await page.goto("/workspace/chats/new");
  await startRecording(page);
  await expect(page.getByPlaceholder("Type your message")).toHaveValue(
    "Automatic stop",
  );
});

test(
  "mobile recording and cancel remain accessible in both themes",
  { tag: "@phone" },
  async ({ browserName, page }, testInfo) => {
    test.skip(browserName !== "chromium", syntheticMicrophone);
    await configure(page);
    await page.addInitScript(() => localStorage.setItem("theme", "system"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/workspace/chats/new");
    expect(
      (await page.getByTestId("voice-transcription-button").boundingBox())!
        .height,
    ).toBeGreaterThanOrEqual(44);
    await startRecording(page);
    for (const theme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: theme });
      await expect(page.locator("html")).toHaveCSS("color-scheme", theme);
      const cancel = page.getByRole("button", { name: "Cancel voice input" });
      expect((await cancel.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBeLessThanOrEqual(390);
      await page.screenshot({
        path: testInfo.outputPath(`voice-${theme}.png`),
      });
    }
    await page.getByRole("button", { name: "Cancel voice input" }).focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("voice-input-status")).toBeHidden();
  },
);

for (const [width, touch, minimum] of [
  [360, true, 44],
  [1280, true, 44],
  [1280, false, 32],
] as const) {
  test.describe(`voice targets at ${width}px with ${touch ? "touch" : "pointer"}`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: touch,
      isMobile: touch,
    });

    test(
      "record and cancel reach their corners",
      { tag: width === 360 ? "@phone" : [] },
      async ({ browserName, page }) => {
        test.skip(browserName !== "chromium", syntheticMicrophone);
        await configure(page);
        await page.goto("/workspace/chats/new");
        expect(
          await page.evaluate(() => matchMedia("(pointer: coarse)").matches),
        ).toBe(touch);
        await expectPressableTarget(
          page.getByTestId("voice-transcription-button"),
          minimum,
        );
        await startRecording(page);
        const cancel = page.getByRole("button", { name: "Cancel voice input" });
        await expectPressableTarget(cancel, minimum);
        await cancel.click();
        await expect(cancel).toBeHidden();
      },
    );
  });
}
