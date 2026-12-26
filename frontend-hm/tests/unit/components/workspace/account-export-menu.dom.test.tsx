import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";

const staticMode = rs.hoisted(() => ({ value: false }));
rs.mock("@/core/static-mode", () => ({
  isStaticWebsiteOnly: () => staticMode.value,
}));
const features = {
  agents_api: { enabled: true },
  branding: {
    company_name: "Customer",
    provider: {
      display_name: null as string | null,
      support_url: null as string | null,
    },
  },
};
const account = rs.hoisted(() => ({
  user: null as {
    id: string;
    name: string | null;
    email: string;
    system_role?: "admin";
  } | null,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => account,
}));
rs.mock("@/core/api/fetcher", () => ({
  fetch: async () => Response.json(features),
}));
// The dialog has its own tests; here only whether the menu opens it.
rs.mock("@/components/workspace/account-export-dialog", () => ({
  AccountExportDialog: ({ open }: { open: boolean }) =>
    open ? <div role="dialog">account export dialog</div> : null,
}));

import { SidebarProvider } from "@/components/ui/sidebar";
import { AboutSettingsPage } from "@/components/workspace/settings/about-settings-page";
import {
  WorkspaceAccountMenu,
  WorkspaceNavMenu,
} from "@/components/workspace/workspace-nav-menu";
import { I18nProvider } from "@/core/i18n/context";
import { accountExportTranslations } from "@/core/i18n/locales/account-export";
import { DEFAULT_PRODUCT_NAME } from "@/core/product";

const t = accountExportTranslations("en-US", DEFAULT_PRODUCT_NAME);

const clients = new Set<QueryClient>();

function renderWithFeatures(children: ReactNode) {
  const client = new QueryClient();
  clients.add(client);
  client.setQueryData(
    ["features", account.user?.id ?? null, account.user?.system_role ?? null],
    features,
  );
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider initialLocale="en-US">{children}</I18nProvider>
    </QueryClientProvider>,
  );
}

async function openMenu() {
  renderWithFeatures(
    <SidebarProvider>
      <WorkspaceAccountMenu>
        <WorkspaceNavMenu />
      </WorkspaceAccountMenu>
    </SidebarProvider>,
  );
  const trigger = await screen.findByRole("button", { name: /settings/i });
  fireEvent.click(trigger);
  await screen.findByRole("dialog");
  return trigger;
}

afterEach(() => {
  cleanup();
  staticMode.value = false;
  account.user = null;
  clients.forEach((client) => client.clear());
  clients.clear();
  features.branding.provider.display_name = null;
  features.branding.provider.support_url = null;
});

it.each(["Sofia Park", null])(
  "shows the account identity in both places with name %s",
  async (name) => {
    const email = "an-address-that-needs-to-wrap-for-this-person@example.test";
    account.user = { id: "reader", email, name };
    const trigger = await openMenu();
    expect(
      within(trigger).getByText(name ?? email, { exact: true }),
    ).toBeTruthy();
    const menu = within(screen.getByRole("dialog"));
    expect(menu.getByText(`Signed in as ${email}`)).toBeTruthy();
    expect(menu.getByRole("heading", { name: name ?? email })).toBeTruthy();
  },
);

describe("the menu's Download all my data", () => {
  it("opens the dialog", async () => {
    await openMenu();
    fireEvent.click(screen.getByRole("button", { name: t.menuItem }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
  });

  it("is not offered by a static demo, which has no Gateway", async () => {
    staticMode.value = true;
    await openMenu();
    expect(screen.queryByRole("button", { name: t.menuItem })).toBeNull();
  });
});

it("keeps About in the menu and provider support off the sidebar", async () => {
  features.branding.provider.display_name = "Hosting";
  features.branding.provider.support_url = "https://help.example.test/";
  await openMenu();
  expect(screen.getByRole("button", { name: "About HartMesh" })).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: /customer|support/i }),
  ).toBeNull();
});

describe("provider support in About", () => {
  it("opens the named provider's configured destination", async () => {
    account.user = {
      id: "reader",
      name: null,
      email: "reader@example.test",
      system_role: "admin",
    };
    features.branding.provider.display_name = "Hosting";
    features.branding.provider.support_url = "https://help.example.test/";
    renderWithFeatures(<AboutSettingsPage />);
    const link = await screen.findByRole("link", {
      name: "Opens Hosting's support page",
    });
    expect(link.getAttribute("href")).toBe(
      features.branding.provider.support_url,
    );
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("referrerpolicy")).toBe("no-referrer");
  });

  it.each(["unnamed provider", "no destination"])(
    "omits the link with %s",
    async (caseName) => {
      account.user = {
        id: "reader",
        name: null,
        email: "reader@example.test",
        system_role: "admin",
      };
      features.branding.provider.display_name =
        caseName === "no destination" ? "Hosting" : null;
      features.branding.provider.support_url =
        caseName === "unnamed provider" ? "https://help.example.test/" : null;
      renderWithFeatures(<AboutSettingsPage />);
      await screen.findByRole("heading", { name: "Version" });
      expect(screen.queryByRole("link")).toBeNull();
    },
  );
});
