import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

const customer = "Customer Example";
const features = {
  agents_api: { enabled: true },
  branding: { company_name: customer, has_logo: true },
};
const sidebar: { state: "expanded" | "collapsed"; isMobile: boolean } = {
  state: "expanded",
  isMobile: false,
};

rs.mock("next/navigation", () => ({ usePathname: () => "/workspace" }));
rs.mock("@/env", () => ({ env: {} }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: null }),
}));
rs.mock("@/core/api/fetcher", () => ({
  fetch: async () => Response.json(features),
}));
rs.mock("@/components/ui/sidebar", () => ({
  useSidebar: () => sidebar,
  SidebarTrigger: () => null,
  SidebarMenu: ({ children }: { children?: ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuItem: ({ children }: { children?: ReactNode }) => (
    <div>{children}</div>
  ),
  SidebarMenuButton: ({ children }: { children?: ReactNode }) => (
    <div>{children}</div>
  ),
}));

import {
  WorkspaceHeader,
  productInitials,
} from "@/components/workspace/workspace-header";
import { I18nContext } from "@/core/i18n/context";
import { createEnUS, enUS } from "@/core/i18n/locales/en-US";

const clients = new Set<QueryClient>();

function renderHeader(t = enUS, answered = true) {
  const client = new QueryClient();
  clients.add(client);
  if (answered) client.setQueryData(["features", null, null], features);
  return render(
    <QueryClientProvider client={client}>
      <I18nContext.Provider
        value={{ locale: "en-US", setLocale: () => undefined, t }}
      >
        <WorkspaceHeader />
      </I18nContext.Provider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  clients.forEach((client) => client.clear());
  clients.clear();
  sidebar.state = "expanded";
  sidebar.isMobile = false;
});

describe("WorkspaceHeader", () => {
  it("shows only the product when customer branding is configured", () => {
    const view = renderHeader(createEnUS("Example Product"));
    expect(screen.getByText("Example Product")).toBeTruthy();
    expect(view.container.innerHTML).not.toContain(customer);
    expect(view.container.querySelector("img")).toBeNull();
    expect(screen.getByText(enUS.sidebar.newChat)).toBeTruthy();
  });

  it("uses product initials in the collapsed rail", () => {
    sidebar.state = "collapsed";
    renderHeader(createEnUS("Example Product"));
    expect(screen.getByText("EP")).toBeTruthy();
    expect(screen.queryByText("CE")).toBeNull();
    expect(document.querySelector("img")).toBeNull();
  });

  it("shows the full product name in the phone drawer after desktop collapse", () => {
    sidebar.state = "collapsed";
    sidebar.isMobile = true;
    const view = renderHeader(createEnUS("Example Product"));
    expect(screen.getByText("Example Product")).toBeTruthy();
    expect(view.container.innerHTML).not.toContain(customer);
  });

  it("renders the default product independently of pending tenant features", () => {
    renderHeader(enUS, false);
    expect(screen.getByText("HartMesh")).toBeTruthy();
  });
});

describe("productInitials", () => {
  it("takes the first letters of the first two words", () => {
    expect(productInitials("Example Services Co.")).toBe("ES");
    expect(productInitials("Acme")).toBe("A");
    expect(productInitials("  two   words here ")).toBe("TW");
    expect(productInitials("🦊 Foxes")).toBe("🦊F");
  });
});
