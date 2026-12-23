import { afterEach, expect, rs, test } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { AppearanceSettingsPage } from "@/components/workspace/settings/appearance-settings-page";
import { I18nProvider } from "@/core/i18n/context";
import { getLocalSettings } from "@/core/settings/local";
import { updateLocalSettings } from "@/core/settings/store";

import { menu, records } from "../../../../fixtures/theme-routes";

const mock = rs.hoisted(() => ({
  multiple: false,
  counts: false,
  technicalScreens: true,
}));
rs.mock("@/core/models/hooks", () => ({
  useModels: () => ({ tokenUsageEnabled: mock.counts }),
}));
rs.mock("@/core/features/hooks", () => ({
  useWorkspacePresentation: () => ({
    technicalScreens: mock.technicalScreens,
  }),
}));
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

test("token counts have a switch only for a person who is shown them", () => {
  const name = "Token counts under answers";
  const control = () => screen.getByRole("switch", { name });
  mock.multiple = false;
  show();
  expect(screen.queryByRole("switch", { name })).toBeNull();
  cleanup();

  mock.counts = true;
  show();
  expect(control().getAttribute("aria-checked")).toBe("true");
  const hint = control().getAttribute("aria-describedby")!;
  expect(document.getElementById(hint)?.textContent).toBe(
    "This setting is kept in this browser. Other browsers and devices you use have their own.",
  );
  fireEvent.click(control());
  expect(control().getAttribute("aria-checked")).toBe("false");
  expect(getLocalSettings().tokenUsage.inlineMode).toBe("off");
  fireEvent.click(screen.getByText(name));
  expect(control().getAttribute("aria-checked")).toBe("true");
  cleanup();

  // A choice stored by an earlier release stays.
  updateLocalSettings("tokenUsage", { headerTotal: true, inlineMode: "off" });
  show();
  expect(control().getAttribute("aria-checked")).toBe("false");
  updateLocalSettings("tokenUsage", { inlineMode: "per_turn" });
  mock.counts = false;
});

test("the switch goes with the technical screens, whatever the models said before", () => {
  mock.counts = true;
  mock.technicalScreens = false;
  show();
  expect(screen.queryByRole("switch")).toBeNull();
  expect(screen.queryByText(/^This setting is kept/)).toBeNull();
  mock.counts = false;
  mock.technicalScreens = true;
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
