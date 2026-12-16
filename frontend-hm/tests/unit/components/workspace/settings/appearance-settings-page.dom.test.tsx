import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

import { AppearanceSettingsPage } from "@/components/workspace/settings/appearance-settings-page";
import { I18nProvider } from "@/core/i18n/context";

import { menu, records } from "../../../../fixtures/theme-routes";

const mock = rs.hoisted(() => ({ multiple: false }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: null }),
}));
rs.mock("@/core/appearance/context", () => ({
  useAppearance: () => {
    const catalogue = mock.multiple ? menu : null;
    return {
      enabled: !!catalogue,
      current: mock.multiple ? records[0] : null,
      catalogue,
      choice: "light",
      version: "light",
      setChoice: rs.fn(),
      choose: rs.fn(),
    };
  },
}));

afterEach(cleanup);

function show() {
  return render(
    <I18nProvider initialLocale="en-US" productName="Workspace">
      <AppearanceSettingsPage />
    </I18nProvider>,
  );
}

test("the shipped theme leaves the existing Appearance controls and browser-only hint", () => {
  mock.multiple = false;
  show();
  expect(screen.queryByRole("heading", { name: "Theme" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Choose a theme" })).toBeNull();
  expect(screen.getByRole("group", { name: "Light or dark" })).toBeDefined();
  expect(screen.getByRole("combobox", { name: "Language" })).toBeDefined();
  expect(
    screen.getByText(
      "Light or dark, and the language, are kept in this browser.",
    ),
  ).toBeDefined();
});

test("multiple themes show the current palette preview and its category", () => {
  mock.multiple = true;
  const { container } = show();
  expect(screen.getByRole("heading", { name: "Theme" })).toBeDefined();
  expect(screen.getByRole("button", { name: "Choose a theme" })).toBeDefined();
  expect(screen.getByText("Sample Plain")).toBeDefined();
  expect(screen.getByText("Everyday · the default")).toBeDefined();
  expect(
    container.querySelector<HTMLElement>('section [aria-hidden="true"]')?.style
      .backgroundColor,
  ).toBe("#f7f8fa");
  expect(
    screen.getByText(/Your theme is the same wherever you sign in/),
  ).toBeDefined();
});
