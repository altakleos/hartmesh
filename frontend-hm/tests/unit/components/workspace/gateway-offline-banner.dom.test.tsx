import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";

import { GatewayOfflineBanner } from "@/components/workspace/gateway-offline-banner";
import { AuthProvider, useAuth } from "@/core/auth/AuthProvider";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
}));

rs.mock("@/core/static-mode", () => ({
  isStaticWebsiteOnly: () => false,
}));

// Keep the banner's i18n lookup hermetic — real translations are not
// relevant here, we just need a stable accessible name for the button.
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({
    locale: "en-US",
    t: {
      workspace: {
        logout: "Sign out",
        gatewayUnavailable: "Gateway unavailable.",
        gatewayUnavailableRetrying: "Retrying…",
      },
    },
    changeLocale: rs.fn(),
  }),
}));

afterEach(() => {
  rs.restoreAllMocks();
  cleanup();
});

function renderBanner() {
  return render(
    <AuthProvider initialUser={null}>
      <GatewayOfflineBanner gatewayUnavailable />
    </AuthProvider>,
  );
}

describe("GatewayOfflineBanner logout recovery (#3001)", () => {
  it("ignores an old probe that completes after another identity has been applied", async () => {
    let resolve!: (response: Response) => void;
    // The transport deliberately ignores abort, covering a body already read
    // or a response queued just before the previous subtree was retired.
    const pending = new Promise<Response>((done) => {
      resolve = done;
    });
    rs.spyOn(globalThis, "fetch").mockReturnValue(pending);
    let auth!: ReturnType<typeof useAuth>;
    function Identity() {
      auth = useAuth();
      return <div data-testid="identity">{auth.user?.id ?? "unknown"}</div>;
    }
    render(
      <AuthProvider initialUser={null}>
        <GatewayOfflineBanner gatewayUnavailable />
        <Identity />
      </AuthProvider>,
    );

    act(() =>
      auth.applyUser({
        id: "bob",
        email: "bob@example.com",
        system_role: "user",
        needs_setup: false,
      }),
    );
    await act(async () => {
      resolve(
        Response.json({
          id: "alice",
          email: "alice@example.com",
          system_role: "user",
          needs_setup: false,
        }),
      );
    });
    expect(screen.getByTestId("identity").textContent).toBe("bob");
  });

  it("submits logout as a POST to the frontend", async () => {
    rs.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(new Response(null, { status: 503 })),
    );
    renderBanner();

    const logout = await screen.findByRole("button", { name: "Sign out" });
    expect(logout.getAttribute("type")).toBe("submit");
    const form = logout.closest("form");
    expect(form?.getAttribute("action")).toBe("/auth/logout-local");
    expect(form?.getAttribute("method")).toBe("post");
  });
});
