import { expect, test, type Locator, type Page } from "@playwright/test";

import { refreshAccount } from "../e2e-real-backend/utils/compose-agents";

import { mockLangGraphAPI } from "./utils/mock-api";

const address = `${"a".repeat(49)}@mailbox.example.test`;
const name = "Morgan Wallace " + "B".repeat(45);
const provider = "Example Support " + "S".repeat(24);

async function openSection(
  page: Page,
  section: string,
  role: "admin" | "user" = "admin",
  local = true,
) {
  mockLangGraphAPI(page, {
    threads: [],
  });
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      json: {
        id: "fixture-user",
        email: address,
        name,
        system_role: role,
        oauth_provider: local ? null : "company",
      },
    }),
  );
  await page.route("**/api/v1/auth/providers", (route) =>
    route.fulfill({
      json: {
        providers: [
          { id: "company", display_name: "Example Sign-in", type: "oidc" },
        ],
      },
    }),
  );
  await page.route("**/api/features", (route) =>
    route.fulfill({
      json: {
        agents_api: { enabled: false },
        branding: {
          provider: {
            display_name: provider,
            support_url: "https://support.example.test/",
          },
        },
      },
    }),
  );
  await page.goto(`/workspace/chats/new?settings=${section}`);
  await expect(page.getByRole("dialog")).toBeVisible();
  await refreshAccount(page);
  return page.locator("[data-slot='dialog-content']:visible").first();
}

test("password faults preserve the right fields and success closes one Settings layer @phone", async ({
  page,
}) => {
  const attempts: Array<{ current_password: string; new_password: string }> =
    [];
  await page.route("**/api/v1/auth/change-password", async (route) => {
    attempts.push(route.request().postDataJSON());
    if (attempts.length === 1)
      return route.fulfill({
        status: 400,
        json: { detail: { code: "invalid_credentials", message: "Raw error" } },
      });
    if (attempts.length === 2)
      return route.fulfill({
        status: 422,
        json: { detail: [{ loc: ["body", "new_password"], msg: "Raw error" }] },
      });
    if (attempts.length === 3)
      return route.fulfill({ status: 500, json: { detail: "Raw error" } });
    return route.fulfill({ json: { message: "Updated" } });
  });
  const account = await openSection(page, "account");
  const trigger = account.getByRole("button", { name: "Change password" });
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "Change password" });
  const current = dialog.getByLabel("Current password", { exact: true });
  const next = dialog.getByLabel("New password", { exact: true });
  const submit = dialog.getByRole("button", { name: "Change password" });
  await expect(current).toBeFocused();
  await page.goBack();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await trigger.click();
  await submit.click();
  await expect(dialog.getByText("Type your current password.")).toBeVisible();
  await expect(current).toBeFocused();
  await current.fill("previous value");
  await next.fill("1234567");
  await next.press("Enter");
  await expect(dialog.getByText("Use at least 8 characters.")).toBeVisible();
  expect(attempts).toEqual([]);

  await next.fill("next test value");
  await submit.click();
  await expect(
    dialog.getByText("That is not your current password."),
  ).toBeVisible();
  await expect(current).toBeFocused();
  await expect(current).toHaveValue("");
  await current.fill("correct value");
  await submit.click();
  await expect(
    dialog.getByText("That password is too common. Choose another."),
  ).toBeVisible();
  await expect(next).toHaveValue("next test value");
  await submit.click();
  await expect(
    dialog.getByText("Your password could not be changed. Try again."),
  ).toBeVisible();
  await expect(current).toHaveValue("correct value");
  await expect(next).toHaveValue("next test value");
  await expect(dialog.getByText("Raw error")).toHaveCount(0);

  await submit.click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(
    account
      .getByRole("status")
      .filter({ hasText: "Your password is changed." }),
  ).toBeVisible();
  expect(attempts).toEqual([
    { current_password: "previous value", new_password: "next test value" },
    ...Array.from({ length: 3 }, () => ({
      current_password: "correct value",
      new_password: "next test value",
    })),
  ]);
});

test("appearance uses a single radio stop and changes the browser look immediately @phone", async ({
  page,
}) => {
  const panel = await openSection(page, "appearance");
  const group = panel.getByRole("group", { name: "Light or dark" });
  const light = group.getByRole("radio", { name: "Light", exact: true });
  const dark = group.getByRole("radio", { name: "Dark", exact: true });
  await expect(group.getByRole("radio")).toHaveCount(3);
  await expect(light).toBeChecked();
  await light.focus();
  await page.keyboard.press("ArrowDown");
  await expect(dark).toBeFocused();
  await expect(dark).toBeChecked();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.keyboard.press("Tab");
  await expect(panel.getByLabel("Language")).toBeFocused();
  await expect(panel.locator("[data-theme-preview]")).toHaveCount(0);
});

async function expectFittingControls(region: Locator, minimum: number) {
  const measurements = await region.evaluate((element) => {
    const area = element.querySelector("section[aria-label]") ?? element;
    return {
      overflow: area.scrollWidth - area.clientWidth,
      targets: [
        ...area.querySelectorAll<HTMLElement>("button, input, select, a[href]"),
      ]
        .filter((control) => control.getClientRects().length > 0)
        .map((control) => {
          const target = control.matches(
            "input:is([type=radio], [type=checkbox])",
          )
            ? (control.closest("label") ?? control)
            : control;
          return [
            control.getAttribute("aria-label") ??
              (control.id ? control.id : control.textContent?.trim()),
            target.getBoundingClientRect().height,
          ] as const;
        }),
    };
  });
  expect(measurements.overflow).toBeLessThanOrEqual(1);
  expect(
    measurements.targets.filter(([, size]) => size + 0.01 < minimum),
  ).toEqual([]);
}

for (const width of [320, 360, 375, 768, 1280]) {
  test(`personal sections and password targets fit at ${width}px in light and dark @phone`, async ({
    page,
    isMobile,
  }) => {
    const minimum = isMobile || width < 768 ? 44 : 36;
    await page.setViewportSize({ width, height: 800 });
    await page.addInitScript(() => {
      localStorage.theme ??= "system";
    });
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      for (const section of [
        "account",
        "appearance",
        "notification",
        "about",
      ]) {
        const panel = await openSection(page, section);
        await expect(page.locator("html")).toHaveCSS("color-scheme", scheme);
        await expect(
          panel
            .getByRole("heading", {
              name: new RegExp(
                section === "notification" ? "Notifications" : section,
                "i",
              ),
            })
            .first(),
        ).toBeVisible();
        if (section === "account") {
          await expect(panel.getByText(address, { exact: true })).toBeVisible();
          await expectFittingControls(panel, minimum);
          await panel.getByRole("button", { name: "Change password" }).click();
          await expect(
            page.getByRole("dialog", { name: "Change password" }),
          ).toBeVisible();
        }
        await expectFittingControls(
          page.locator("[data-slot='dialog-content']:visible").last(),
          minimum,
        );
      }
    }
  });
}
