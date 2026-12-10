import { expect, test, type Page } from "@playwright/test";

import { MOCK_THREAD_ID, mockLangGraphAPI } from "./utils/mock-api";

declare global {
  interface Window {
    __deerflowNotifications?: Array<{ title: string; body?: string }>;
  }
}

async function installNotificationMock(
  page: Page,
  initialPermission: NotificationPermission = "default",
) {
  await page.addInitScript((permission) => {
    window.__deerflowNotifications = [];

    class MockNotification {
      static permission: NotificationPermission = permission;

      static async requestPermission(): Promise<NotificationPermission> {
        MockNotification.permission = "granted";
        return "granted";
      }

      onclick: (() => void) | null = null;
      onerror: ((error: Event) => void) | null = null;
      closed = false;

      constructor(title: string, options?: NotificationOptions) {
        window.__deerflowNotifications?.push({
          title,
          body: options?.body,
        });
      }

      close() {
        this.closed = true;
      }
    }

    Object.defineProperty(window, "Notification", {
      configurable: true,
      value: MockNotification,
    });
  }, initialPermission);
}

// Chrome for Android exposes the API and grants permission, but its
// constructor throws: only a service worker can create a notification there.
async function refuseNotificationConstruction(page: Page) {
  await page.addInitScript(() => {
    function RefusingNotification(): never {
      throw new TypeError(
        "Failed to construct 'Notification': Illegal constructor. Use ServiceWorkerRegistration.showNotification() instead.",
      );
    }
    // Keep the installed mock's permission and requestPermission.
    Object.setPrototypeOf(RefusingNotification, window.Notification);
    Object.defineProperty(window, "Notification", {
      configurable: true,
      value: RefusingNotification,
    });
  });
}

async function openNotificationSettings(page: Page, navigate = true) {
  if (navigate) await page.goto("/workspace/chats/new");
  if ((page.viewportSize()?.width ?? 1280) < 1024) {
    await page.locator("[data-sidebar='trigger']:visible").first().click();
  }
  await page.getByRole("button", { name: "Settings and more" }).click();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: /^Notifications/ }).click();
  return dialog;
}

test.describe("Notification settings", () => {
  test("can request permission and send the first test notification immediately @phone", async ({
    page,
  }) => {
    mockLangGraphAPI(page);
    await installNotificationMock(page);

    const dialog = await openNotificationSettings(page);
    const control = dialog.getByRole("switch", {
      name: "Tell me when an answer is ready",
    });
    await expect(control).not.toBeChecked();
    await expect(control).toBeEnabled();
    await control.click();
    await expect(control).toBeChecked();
    const mark = control.locator(":scope > span");
    await expect(mark).not.toHaveCSS("background-color", "rgba(0, 0, 0, 0)");
    await expect(mark.locator(":scope > span")).not.toHaveCSS(
      "background-color",
      "rgba(0, 0, 0, 0)",
    );
    const received = () =>
      page.evaluate(() => window.__deerflowNotifications ?? []);
    const notice = { title: "HartMesh", body: "This is a test notification." };
    await expect.poll(received).toEqual([notice]);
    await dialog
      .getByRole("button", { name: "Send a test notification" })
      .click();
    await expect(
      dialog.getByText("Sent. It shows outside this window."),
    ).toBeVisible();

    await expect.poll(received).toEqual([notice, notice]);
  });

  test("sends a completion notification when chat finishes while the page is unfocused", async ({
    page,
  }) => {
    mockLangGraphAPI(page);
    await installNotificationMock(page, "granted");
    await page.addInitScript(() => {
      Document.prototype.hasFocus = () => false;
    });

    await page.goto("/workspace/chats/new");

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await textarea.fill("Run a one minute task");
    await textarea.press("Enter");

    await expect
      .poll(() => page.evaluate(() => window.__deerflowNotifications ?? []))
      .toEqual([
        {
          title: "New Chat",
          body: "Hello from DeerFlow!",
        },
      ]);
  });

  test("keeps a chat finished when the browser cannot create the notification", async ({
    page,
  }) => {
    mockLangGraphAPI(page, {
      threads: [{ thread_id: MOCK_THREAD_ID, title: "Settled chat" }],
    });
    await installNotificationMock(page, "granted");
    await refuseNotificationConstruction(page);
    await page.addInitScript(() => {
      Document.prototype.hasFocus = () => false;
    });
    const warnings: string[] = [];
    page.on("console", (message) => {
      if (message.type() === "warning") warnings.push(message.text());
    });

    await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);

    const textarea = page.getByPlaceholder("Type your message");
    await expect(textarea).toBeVisible({ timeout: 15_000 });
    await textarea.fill("Run a one minute task");
    await textarea.press("Enter");

    // The hook reports the refused notification instead of throwing into
    // the run's completion callback, which would show a stream error.
    await expect
      .poll(() =>
        warnings.some((warning) =>
          warning.startsWith("Notification could not be created:"),
        ),
      )
      .toBe(true);
    await expect(page.getByText("Hello from DeerFlow!")).toBeVisible();
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);
  });
});

test("a denied or unavailable browser has an explanation and no switch @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  await page.addInitScript(() => {
    if (location.search.includes("unsupported")) {
      Reflect.deleteProperty(window, "Notification");
    } else {
      Object.defineProperty(window, "Notification", {
        configurable: true,
        value: { permission: "denied" },
      });
    }
  });
  for (const [suffix, explanation] of [
    ["", /This browser is blocking notifications/],
    ["&unsupported=1", /This browser cannot show notifications/],
  ] as const) {
    await page.goto("/workspace/chats/new?settings=notification" + suffix);
    const settings = page.getByRole("dialog");
    await expect(settings.getByText(explanation)).toBeVisible();
    await expect(settings.getByRole("switch")).toHaveCount(0);
    await expect(
      settings.getByText(/This setting is kept in this browser/),
    ).toBeVisible();
  }
});

test("notification construction failure persists until a reload and resets the preference @phone", async ({
  page,
}) => {
  mockLangGraphAPI(page);
  await page.addInitScript(() => {
    const key = "deerflow.local-settings";
    if (localStorage.getItem(key) === null)
      localStorage.setItem(
        key,
        JSON.stringify({ notification: { enabled: false } }),
      );
    class Notifying {
      static permission = "granted";
      constructor() {
        throw new Error("No document notifications");
      }
    }
    Object.defineProperty(window, "Notification", {
      configurable: true,
      value: Notifying,
    });
  });
  await page.goto("/workspace/chats/new?settings=notification");
  const dialog = page.getByRole("dialog");
  const control = dialog.getByRole("switch", {
    name: "Tell me when an answer is ready",
  });
  await expect(control).not.toBeChecked();
  await control.click();
  await expect(
    dialog.getByText(/This browser cannot show notifications/),
  ).toBeVisible();
  await expect(control).toHaveCount(0);
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await openNotificationSettings(page, false);
  await expect(
    dialog.getByText(/This browser cannot show notifications/),
  ).toBeVisible();
  await page.reload();
  await expect(control).toBeVisible();
  await expect(control).not.toBeChecked();
});
