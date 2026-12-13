import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({ path: "/workspace/chats" }));
rs.mock("next/navigation", () => ({ usePathname: () => state.path }));
rs.mock("@/components/ui/sidebar", () => ({ SidebarTrigger: () => null }));

import { WorkspaceHeader } from "@/components/workspace/workspace-container";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

function renderHeader(
  props: { breadcrumbSection?: { label: string; href: string } } = {},
  locale: "en-US" | "zh-CN" = "en-US",
) {
  return render(
    <I18nContext.Provider
      value={{
        locale,
        setLocale: () => undefined,
        t: locale === "en-US" ? enUS : zhCN,
      }}
    >
      <WorkspaceHeader {...props} />
    </I18nContext.Provider>,
  );
}

beforeEach(() => {
  state.path = "/workspace/chats";
});
afterEach(cleanup);

/**
 * The page header leads only to places in the workspace. The framework's
 * repository is not a place someone using the product has any reason to go.
 */
describe("workspace page header", () => {
  it("links nowhere outside the workspace", () => {
    renderHeader();

    for (const link of screen.queryAllByRole("link")) {
      expect(link.getAttribute("href")).toMatch(/^\//);
    }
  });
});

for (const [locale, label] of [
  ["en-US", "Synths"],
  ["zh-CN", "Synth"],
] as const) {
  it(`localizes the plain list title in ${locale}`, () => {
    state.path = "/workspace/synths";
    renderHeader({}, locale);
    expect(screen.getByText(label)).toBeDefined();
    expect(screen.queryByRole("link", { name: label })).toBeNull();
  });
}
it("a synth's page returns to the list instead of the internal route", () => {
  state.path = "/workspace/instances";
  renderHeader({
    breadcrumbSection: { label: "Synths", href: "/workspace/synths" },
  });
  expect(
    screen.getByRole("link", { name: "Synths" }).getAttribute("href"),
  ).toBe("/workspace/synths");
  expect(screen.queryByText("Agent instances")).toBeNull();
});
