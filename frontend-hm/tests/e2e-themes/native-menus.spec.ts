import { expect, test, type Locator } from "@playwright/test";

import { mockLangGraphAPI } from "../e2e/utils/mock-api";
import {
  expectPressableTarget,
  pressControl,
} from "../e2e/utils/pressable-target";
import { themeRoutes } from "../fixtures/theme-routes";

async function expectNativeMenu(control: Locator, minimum: number) {
  const geometry = await control.evaluate((element) => {
    const { width, height } = element.getBoundingClientRect();
    const { appearance, borderTopWidth, fontSize } = getComputedStyle(element);
    return {
      width,
      height,
      fontSize: parseFloat(fontSize),
      appearance,
      border: parseFloat(borderTopWidth),
      native: element instanceof HTMLSelectElement,
    };
  });
  await test.info().attach("native menu geometry", {
    contentType: "application/json",
    body: JSON.stringify(geometry),
  });
  expect(geometry.native).toBe(true);
  expect(geometry.appearance).toBe("auto");
  expect(geometry.border).toBeGreaterThan(0);
  expect(geometry.fontSize).toBeGreaterThanOrEqual(16);
  expect(geometry.height).toBeGreaterThanOrEqual(minimum);
  await expectPressableTarget(control, minimum);
}

const narrowPhone = { width: 320, height: 568 };

for (const narrow of [false, true]) {
  test(`native Language and Category menus reach every corner at ${
    narrow ? "320px" : "the standard viewport"
  }`, async ({ page, browserName, hasTouch }) => {
    test.skip(narrow && !hasTouch, "The narrow profile uses a touch device");
    const viewport = narrow
      ? narrowPhone
      : !hasTouch
        ? { width: 1280, height: 800 }
        : browserName === "webkit"
          ? { width: 375, height: 667 }
          : { width: 360, height: 640 };
    const minimum = hasTouch ? 44 : 36;
    await page.setViewportSize(viewport);
    mockLangGraphAPI(page);
    await themeRoutes(page);
    await page.goto("/workspace/chats/new?settings=appearance");

    const language = page.getByRole("combobox", { name: "Language" });
    await expect(language).toBeVisible();
    await expectNativeMenu(language, minimum);

    await pressControl(
      page,
      page.getByRole("button", { name: "Choose a theme" }),
    );
    const chooser = page.getByRole("dialog", { name: "Choose a theme" });
    const category = chooser.getByRole("combobox", { name: "Category" });
    await expect(category).toBeVisible();
    await expectNativeMenu(category, minimum);
    await category.selectOption("contrast");
    await expect(category).toHaveValue("contrast");
    await expect(
      chooser.getByRole("button", { name: "Sample Contrast", exact: true }),
    ).toBeVisible();

    await chooser.getByRole("button", { name: "Done" }).click();
    await language.selectOption("zh-CN");
    await expect(page.getByRole("combobox", { name: "语言" })).toHaveValue(
      "zh-CN",
    );
  });
}
