import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  AGENT_ID,
  setupAgents,
} from "../e2e-real-backend/utils/compose-agents";
import { exampleService } from "../fixtures/connection-catalogue";

import {
  chooseConversationAction,
  openConversationMenu,
} from "./utils/conversation-menu";
import { mockLangGraphAPI, MOCK_THREAD_ID } from "./utils/mock-api";
import { expectPressableTarget } from "./utils/pressable-target";
import { sharedControlsMarkup } from "./utils/shared-controls";

const targetControls = [
  "button",
  "a[href]",
  "input:not([type=hidden]):not([aria-hidden=true])",
  "textarea",
  '[role="button"]',
  '[role="combobox"]',
  '[role="menuitem"]',
  '[role="option"]',
  '[role="tab"]',
].join(",");

async function measureScreen(page: Page) {
  return page.evaluate((selector) => {
    const small: string[] = [];
    const centers: { label: string; x: number; y: number }[] = [];
    const controls = Array.from(
      document.querySelectorAll<HTMLElement>(selector),
    );
    for (const control of controls) {
      if (
        control.closest('[aria-hidden="true"], [inert]') ||
        control.matches(":disabled, [aria-disabled=true]") ||
        (control.matches("a") && control.closest("p"))
      )
        continue;
      const label =
        control instanceof HTMLInputElement &&
        control.matches('[type="checkbox"], [type="radio"]')
          ? control.labels?.[0]
          : null;
      const target = label ?? control;
      const rect = target.getBoundingClientRect();
      if (!rect.width || !rect.height) continue;
      const center = document.elementFromPoint(
        rect.left + rect.width / 2,
        rect.top + rect.height / 2,
      );
      if (!target.contains(center)) continue;
      const size = 23;
      const hits = [-size / 2, size / 2].every((x) =>
        [-size / 2, size / 2].every((y) =>
          target.contains(
            document.elementFromPoint(
              rect.left + rect.width / 2 + x,
              rect.top + rect.height / 2 + y,
            ),
          ),
        ),
      );
      const name =
        control.getAttribute("aria-label") ??
        control.getAttribute("title") ??
        control.getAttribute("placeholder") ??
        control.textContent?.trim().slice(0, 70);
      const description = `${control.dataset.slot ?? control.tagName} · ${name?.trim() ?? ""}`;
      if (!hits) {
        small.push(
          `${description} (${Math.round(rect.width)} × ${Math.round(rect.height)})`,
        );
      }
      if (
        !label &&
        control.matches(
          '.control-target,input[type="checkbox"],input[type="radio"]',
        )
      ) {
        centers.push({
          label: description,
          x: rect.left + rect.width / 2,
          y: rect.top + rect.height / 2,
        });
      }
    }
    const overlaps = centers.flatMap((first, index) =>
      centers
        .slice(index + 1)
        .filter(
          (second) =>
            Math.abs(first.x - second.x) < 43.99 &&
            Math.abs(first.y - second.y) < 43.99,
        )
        .map((second) => [first.label, second.label]),
    );
    return {
      width: document.documentElement.scrollWidth,
      below24: small,
      overlaps,
    };
  }, targetControls);
}

for (const { width, touch, minimum } of [
  { width: 360, touch: true, minimum: 44 },
  { width: 1280, touch: true, minimum: 44 },
  { width: 768, touch: true, minimum: 44 },
  { width: 1280, touch: false, minimum: 36 },
]) {
  test.describe(`control targets at ${width}px with ${touch ? "touch" : "a fine pointer"}`, () => {
    test.use({
      viewport: { width, height: width === 360 ? 640 : 800 },
      hasTouch: touch,
      isMobile: touch,
      reducedMotion: "reduce",
    });

    test(
      "shared control variants reach their corners",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        mockLangGraphAPI(page);
        await page.goto("/workspace/chats/new");
        const styles = await page
          .locator('link[rel="stylesheet"], style')
          .evaluateAll((nodes) => nodes.map((node) => node.outerHTML).join(""));
        const markup = sharedControlsMarkup();
        await page.route("**/test-controls", (route) =>
          route.fulfill({
            contentType: "text/html",
            body: `<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">${styles}</head><body>${markup}</body></html>`,
          }),
        );
        await page.goto("/test-controls");
        expect(
          await page.evaluate(() => matchMedia("(pointer: coarse)").matches),
        ).toBe(touch);
        const controls = page.locator(targetControls);
        for (const control of await controls.all()) {
          const shape = await control.evaluate((element) =>
            element instanceof HTMLInputElement &&
            /^(checkbox|radio)$/.test(element.type)
              ? element.type
              : null,
          );
          if (shape) {
            const label = control.locator("..");
            await expectPressableTarget(label, minimum);
            const visibleSize = shape === "checkbox" ? "24px" : "20px";
            await expect(control).toHaveCSS("width", visibleSize);
            await expect(control).toHaveCSS("height", visibleSize);
          } else {
            await expectPressableTarget(control, minimum);
          }
        }
        if (!touch) {
          for (const [name, height] of [
            ["Button default", 36],
            ["Button sm", 36],
            ["Button lg", 40],
            ["Button icon", 36],
            ["Button icon-sm", 36],
            ["Button icon-lg", 40],
            ["Input", 36],
            ["Select default", 36],
            ["Select small", 36],
            ["Toggle default", 36],
            ["Toggle sm", 36],
            ["Toggle lg", 40],
            ["Input group sm", 36],
            ["Input group icon-sm", 36],
            ["Sidebar input", 36],
          ] as const) {
            await expect(page.getByLabel(name, { exact: true })).toHaveCSS(
              "height",
              `${height}px`,
            );
          }
          await expect(
            page.getByRole("button", { name: "Entry lg", exact: true }),
          ).toHaveCSS("height", "48px");
        }
      },
    );

    test(
      "composer, sidebar, menu and modal controls reach their corners",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        mockLangGraphAPI(page, {
          models: [
            {
              id: "synthetic-model",
              name: "synthetic-model",
              model: "synthetic-model",
              display_name: "Synthetic model",
              supports_thinking: true,
            },
          ],
        });
        await page.goto("/workspace/chats/new");
        expect(
          await page.evaluate(() => matchMedia("(pointer: coarse)").matches),
        ).toBe(touch);
        const attach = page.getByRole("button", {
          name: "Attach",
          exact: true,
        });
        await expect(attach).toBeEnabled();
        const composer = page.getByRole("textbox", { name: "Message" });
        const area = page.locator("[data-composer-field-area]");
        await expectPressableTarget(area, minimum);
        const fieldArea = (await area.boundingBox())!;
        for (const dx of [-minimum / 2 + 1, minimum / 2 - 1]) {
          for (const dy of [-minimum / 2 + 1, minimum / 2 - 1]) {
            await composer.evaluate((field) => field.blur());
            const x = fieldArea.x + fieldArea.width / 2 + dx;
            const y = fieldArea.y + fieldArea.height / 2 + dy;
            if (touch) await page.touchscreen.tap(x, y);
            else await page.mouse.click(x, y);
            expect(
              await composer.evaluate(
                (field) => field === document.activeElement,
              ),
            ).toBe(true);
          }
        }
        await composer.fill(
          "A first line\nA second line\nA third line\nA fourth line",
        );
        const send = page.getByRole("button", { name: "Send", exact: true });
        for (const control of [attach, send]) {
          await expect(control).toBeInViewport({ ratio: 1 });
          await expectPressableTarget(control, minimum);
        }
        await attach.click();
        const file = page.getByRole("button", {
          name: /^Choose a file or take a photo/,
        });
        await expectPressableTarget(file, minimum);
        const picker = page.waitForEvent("filechooser");
        await file.click();
        await (
          await picker
        ).setFiles({
          name: "notes.txt",
          mimeType: "text/plain",
          buffer: Buffer.from("Example notes"),
        });
        await expect(file).toBeHidden();
        const remove = page.getByRole("button", { name: "Remove notes.txt" });
        await expectPressableTarget(remove, minimum);
        await remove.click();
        const model = page.getByTestId("composer-options");
        await expectPressableTarget(model, minimum);
        await model.click();
        const option = page.getByRole("radio", { name: /^Quick/ });
        await expect(option).toBeVisible();
        await option.check();
        await page.keyboard.press("Escape");

        const trigger = page
          .locator('[data-sidebar="trigger"]:visible')
          .first();
        await expectPressableTarget(trigger, minimum);
        if (width < 1024) await trigger.click();
        const newChat = page.getByRole("link", {
          name: "New chat",
          exact: true,
        });
        await expectPressableTarget(newChat, minimum);
        const footer = page.getByRole("button", { name: "Settings and more" });
        await expectPressableTarget(footer, minimum);
        await footer.click();
        const open = page.getByRole("button", {
          name: "Settings",
          exact: true,
        });
        await expectPressableTarget(open, minimum);
        await open.click();
        const settings = page.getByRole("dialog", { name: "Settings" });
        await expectPressableTarget(
          settings.getByRole("button", { name: "Close", exact: true }),
          minimum,
        );
        await settings
          .getByRole("button", { name: "Appearance", exact: true })
          .click();
        const language = page.getByRole("dialog").getByRole("combobox");
        await expectPressableTarget(language, minimum);
        // The browser owns the native options popup. Measure the select and
        // exercise its English option through the native control.
        await language.selectOption({ label: "English" });
        await expect(language).toHaveValue("en-US");
        await expect
          .poll(() => page.evaluate(() => document.documentElement.scrollWidth))
          .toBeLessThanOrEqual(width);
      },
    );

    test(
      "catalogue support links reach their corners",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        const supportURL = "https://help.example.test/contact";
        const linkName = "Contact Example Hosting support";
        const checkSupportLink = async (link: Locator) => {
          await expect(link).toHaveAttribute("href", supportURL);
          await expectPressableTarget(link, minimum);
          const box = (await link.boundingBox())!;
          expect(box.width).toBeGreaterThanOrEqual(minimum);
          expect(box.height).toBeGreaterThanOrEqual(minimum);
        };
        mockLangGraphAPI(page, {
          features: {
            branding: {
              provider: {
                display_name: "Example Hosting",
                support_url: supportURL,
              },
            },
          },
        });
        // Only a program's entry calls for the notice with the support link.
        await page.route("**/api/mcp/config", (route) =>
          route.fulfill({
            json: {
              mcp_servers: { local: { enabled: true, command: "sample" } },
            },
          }),
        );
        let catalogue: "none" | "unreadable" | "ready" = "none";
        await page.route("**/api/connections", (route) =>
          route.fulfill({
            json: {
              administrator: true,
              reason: null,
              sign_in: true,
              return_address: null,
              returned: null,
              catalogue,
              categories: [],
              services:
                catalogue === "unreadable"
                  ? [
                      {
                        ...exampleService("sample-mail"),
                        status: "no-longer-offered",
                        personal: { state: "no-longer-offered" },
                      },
                    ]
                  : [],
            },
          }),
        );

        for (const state of ["none", "unreadable", "ready"] as const) {
          catalogue = state;
          await page.goto("/workspace/chats/new?settings=connections");
          const services = page.getByRole("button", {
            name: "Services",
            exact: true,
          });
          await expect(services).toBeVisible();
          if (state === "unreadable") {
            const warning = page.getByRole("alert").filter({
              hasText: "connections-list-unreadable",
            });
            const link = warning.getByRole("link", { name: linkName });
            await checkSupportLink(link);
          }
          await services.click();
          const catalogueSheet = page.getByRole("dialog", {
            name: "Services",
            exact: true,
          });
          const catalogueLink = catalogueSheet.getByRole("link", {
            name: linkName,
          });
          await checkSupportLink(catalogueLink);
          await catalogueSheet
            .getByRole("button", { name: "Close", exact: true })
            .click();
          await page
            .getByRole("button", { name: "Add by address", exact: true })
            .click();
          const addressSheet = page.getByRole("dialog", {
            name: "Add by address",
            exact: true,
          });
          const addressLink = addressSheet.getByRole("link", {
            name: linkName,
          });
          await checkSupportLink(addressLink);
        }
      },
    );

    test(
      "pressable sheet close and polish cancellation",
      { tag: width === 360 ? "@phone" : [] },
      async ({ page }) => {
        mockLangGraphAPI(page, {
          features: { mcpTasksEnabled: true },
          threads: [
            { thread_id: MOCK_THREAD_ID, title: "Example conversation" },
          ],
        });
        await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
        await chooseConversationAction(page, "background-tasks-trigger");
        const sheet = page.locator('[data-slot="sheet-content"]');
        const close = sheet.getByRole("button", { name: "Close", exact: true });
        await expectPressableTarget(close, minimum);
        await close.click();
        await expect(sheet).toBeHidden();

        let finish!: () => void;
        const held = new Promise<void>((resolve) => {
          finish = resolve;
        });
        await page.route("**/api/input-polish", async (route) => {
          await held;
          await route.fulfill({
            json: { rewritten_text: "Prepare example notes.", changed: true },
          });
        });
        try {
          await page.getByRole("textbox").first().fill("Prepare notes");
          await page.getByTestId("composer-options").click();
          await page.getByTestId("polish-input-button").click();
          const cancel = page.getByTestId("cancel-polish-input-button");
          await expectPressableTarget(cancel, minimum);
          await cancel.click();
          await expect(cancel).toBeHidden();
        } finally {
          finish();
        }
      },
    );
  });
}

test.describe("360px workspace layout", () => {
  test.use({
    viewport: { width: 360, height: 640 },
    hasTouch: true,
    isMobile: true,
    reducedMotion: "reduce",
  });

  test(
    "workspace destinations have no sideways document scroll",
    { tag: "@phone" },
    async ({ page }, info) => {
      await setupAgents(page);
      const screens = [
        ["/workspace/chats/new", page.getByRole("textbox").first()],
        ["/workspace/files", page.getByRole("heading", { name: "My files" })],
        [
          "/workspace/synths",
          page.getByRole("heading", { name: "Synths", exact: true }),
        ],
        [
          `/workspace/instances?instance=${AGENT_ID}`,
          page.getByText("Researcher", { exact: true }).first(),
        ],
        [
          "/workspace/attention",
          page.getByRole("heading", { name: "Attention" }),
        ],
        [
          "/workspace/scheduled-tasks",
          page.getByRole("heading", {
            name: "Scheduled tasks",
            exact: true,
            level: 1,
          }),
        ],
      ] as const;
      const measurements: Record<
        string,
        Awaited<ReturnType<typeof measureScreen>>
      > = {};
      for (const [path, ready] of screens) {
        await page.goto(path);
        await expect(ready).toBeVisible();
        measurements[path] = await measureScreen(page);
      }
      mockLangGraphAPI(page, {
        threads: [
          {
            thread_id: MOCK_THREAD_ID,
            title: "Example conversation",
            artifacts: ["/mnt/user-data/outputs/summary.txt"],
            messages: [
              { type: "human", id: "question", content: "What is ready?" },
              {
                type: "ai",
                id: "answer",
                content: "The example reply is ready.",
              },
            ],
          },
        ],
      });
      await page.goto(`/workspace/chats/${MOCK_THREAD_ID}`);
      await expect(page.getByText("The example reply is ready.")).toBeVisible();
      if ((page.viewportSize()?.width ?? 0) >= 1024)
        await page.getByTestId("artifact-trigger").click({ trial: true });
      else {
        await openConversationMenu(page);
        await page
          .getByRole("button", { name: /Files in this conversation/ })
          .click({ trial: true });
        await page.keyboard.press("Escape");
      }
      measurements["Chat with a reply"] = await measureScreen(page);
      await page.locator('[data-sidebar="trigger"]:visible').first().click();
      await expect(
        page.getByRole("link", { name: "New chat", exact: true }),
      ).toBeVisible();
      measurements["Open sidebar"] = await measureScreen(page);
      await page.getByRole("button", { name: "Settings and more" }).click();
      await page.getByRole("button", { name: "Settings", exact: true }).click();
      const settings = page.getByRole("dialog", { name: "Settings" });
      const sections = settings.getByRole("navigation").getByRole("button");
      await expect(sections.first()).toBeVisible();
      for (const section of await sections.all()) {
        const name = (await section.textContent())!.trim();
        await section.click();
        measurements[`Settings · ${name}`] = await measureScreen(page);
        await page.getByRole("button", { name: "Back to Settings" }).click();
        await expect(settings).toBeVisible();
      }
      await info.attach("workspace-control-measurements", {
        body: JSON.stringify(measurements, null, 2),
        contentType: "application/json",
      });
      expect(
        Object.fromEntries(
          Object.entries(measurements).filter(
            ([, value]) => value.overlaps.length > 0,
          ),
        ),
      ).toEqual({});
      expect(
        Object.fromEntries(
          Object.entries(measurements).filter(([, value]) => value.width > 360),
        ),
      ).toEqual({});
    },
  );
});
