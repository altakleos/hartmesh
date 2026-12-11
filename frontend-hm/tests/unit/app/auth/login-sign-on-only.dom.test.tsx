import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

// The page pulls the router and the query string from next/navigation; hand
// it inert ones so nothing tries to drive a real Next.js router under
// happy-dom.
let search = "";
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  useSearchParams: () => new URLSearchParams(search),
}));
rs.mock("next-themes", () => ({
  useTheme: () => ({ theme: "light", resolvedTheme: "light" }),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: false, user: null, isLoading: false }),
}));
// A canvas animation with no bearing on what the page offers.
rs.mock("@/components/ui/flickering-grid", () => ({
  FlickeringGrid: () => null,
}));

import LoginPage from "@/app/(auth)/login/page";
import { I18nContext } from "@/core/i18n/context";
import { createEnUS, enUS } from "@/core/i18n/locales/en-US";

type SetupStatus = {
  needs_setup: boolean;
  registration_enabled: boolean;
  sign_on_only?: boolean;
};

function installGateway(
  setupStatus: SetupStatus,
  providers: { id: string; display_name: string; type: string }[],
) {
  rs.spyOn(globalThis, "fetch").mockImplementation(
    (input: RequestInfo | URL) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url;
      const body = url.includes("/setup-status")
        ? setupStatus
        : url.includes("/providers")
          ? { providers }
          : null;
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: body === null ? 404 : 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    },
  );
}

function renderLogin(t = enUS) {
  return render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t }}
    >
      <LoginPage />
    </I18nContext.Provider>,
  );
}

afterEach(() => {
  rs.restoreAllMocks();
  cleanup();
  search = "";
});

describe("the login page in sign-on-only mode", () => {
  it("offers the provider's sign-in and nothing local", async () => {
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Continue with Single sign-on" }),
      ).toBeTruthy();
    });
    expect(screen.getByText(enUS.login.companyAccount)).toBeTruthy();
    expect(screen.queryByLabelText(enUS.login.email)).toBeNull();
    expect(screen.queryByLabelText(enUS.login.password)).toBeNull();
    expect(
      screen.queryByRole("button", { name: enUS.login.signIn }),
    ).toBeNull();
    expect(screen.queryByText(enUS.login.noAccountSignUp)).toBeNull();
    expect(screen.queryByText(enUS.login.createAdminAccount)).toBeNull();
    expect(screen.queryByText(enUS.login.orContinueWith)).toBeNull();
  });

  it("says so when the provider list is empty rather than showing a form", async () => {
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [],
    );

    renderLogin();

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        enUS.login.noSignInOffered.join(" "),
      );
    });
    expect(screen.queryByLabelText(enUS.login.password)).toBeNull();
  });

  it("keeps the local form on a Gateway that does not close local passwords", async () => {
    installGateway({ needs_setup: false, registration_enabled: true }, [
      { id: "sso", display_name: "Single sign-on", type: "oidc" },
    ]);

    renderLogin();

    await waitFor(() => {
      expect(screen.getByText(enUS.login.noAccountSignUp)).toBeTruthy();
    });
    expect(screen.getByLabelText(enUS.login.password)).toBeTruthy();
    expect(screen.getByText(enUS.login.orContinueWith)).toBeTruthy();
  });

  it("does not offer the create-admin page while the mode is sign-on only", async () => {
    // A Gateway in sign-on-only mode answers needs_setup: false by contract;
    // this pins the page's own guard should the two ever disagree.
    installGateway(
      { needs_setup: true, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin();

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "Continue with Single sign-on" }),
      ).toBeTruthy();
    });
    expect(screen.queryByText(enUS.login.createAdminAccount)).toBeNull();
  });

  it("shows a Gateway error redirect without suggesting a password", async () => {
    search = "error=sso_account_exists";
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin();

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        enUS.login.emailTaken.join(" "),
      );
    });
    expect(screen.queryByLabelText(enUS.login.password)).toBeNull();
    expect(screen.getByRole("alert").textContent).not.toMatch(
      /your password|clear/i,
    );
  });

  it.each([
    ["sso_no_access", enUS.login.noAccess.join(" ")],
    ["sso_access_off", enUS.login.accessOff.join(" ")],
  ])(
    "tells a person refused by the membership rule what to do (%s)",
    async (code, message) => {
      search = `error=${code}`;
      installGateway(
        { needs_setup: false, registration_enabled: false, sign_on_only: true },
        [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
      );

      renderLogin();

      await waitFor(() => {
        expect(screen.getByRole("alert").textContent).toBe(message);
      });
      expect(message).toContain("Ask an administrator at your company");
      expect(message.toLowerCase()).not.toContain("claim");
      expect(
        screen.getByRole("button", { name: "Continue with Single sign-on" }),
      ).toBeTruthy();
    },
  );

  it("names the address refusal instead of falling back to the generic failure", async () => {
    // An address no account can hold is its own refusal. Without words of its
    // own the page would show "Authentication failed." and send nobody
    // anywhere; it must never read as a conflict with an existing account.
    search = "error=sso_email_unusable";
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin();

    const message = enUS.login.emailUnusable.join(" ");
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(message);
    });
    expect(message).not.toBe(enUS.login.failed.join(" "));
    expect(message.toLowerCase()).not.toContain("already");
    expect(screen.queryByLabelText(enUS.login.password)).toBeNull();
    expect(
      screen.getByRole("button", { name: "Continue with Single sign-on" }),
    ).toBeTruthy();
  });

  it("says an address belongs to another account without suggesting a password", async () => {
    // A new subject carrying an address an old provider account still holds.
    // It must never read as "sign in with your password": there is no
    // password account of theirs to sign in to, and in this mode none can
    // exist at all.
    search = "error=sso_email_taken";
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin();

    const message = enUS.login.emailTaken.join(" ");
    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(message);
    });
    expect(message).not.toBe(enUS.login.failed.join(" "));
    expect(message.toLowerCase()).not.toContain("password");
    expect(screen.queryByLabelText(enUS.login.password)).toBeNull();
    expect(
      screen.getByRole("button", { name: "Continue with Single sign-on" }),
    ).toBeTruthy();
    expect(message).not.toMatch(/release|cleared/i);
  });

  it("names the address refusal on a Gateway that still serves local passwords", async () => {
    search = "error=sso_email_unusable";
    installGateway({ needs_setup: false, registration_enabled: true }, [
      { id: "sso", display_name: "Single sign-on", type: "oidc" },
    ]);

    renderLogin();

    const message = enUS.login.emailUnusable.join(" ");
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    // Proves the mixed-mode branch rendered, not the sign-on-only one.
    expect(screen.getByLabelText(enUS.login.password)).toBeTruthy();
    expect(message).not.toBe(enUS.login.failed.join(" "));
    for (const leak of [
      "special-use",
      "reserved",
      "@-sign",
      "validator",
      "pydantic",
      "already",
    ]) {
      expect(message.toLowerCase()).not.toContain(leak);
    }
  });

  it("names a held address on a Gateway that still serves local passwords", async () => {
    search = "error=sso_email_taken";
    installGateway({ needs_setup: false, registration_enabled: true }, [
      { id: "sso", display_name: "Single sign-on", type: "oidc" },
    ]);

    renderLogin();

    const message = enUS.login.emailTaken.join(" ");
    expect((await screen.findByRole("alert")).textContent).toBe(message);
    // Proves the mixed-mode branch rendered, not the sign-on-only one.
    expect(screen.getByLabelText(enUS.login.password)).toBeTruthy();
    expect(message).not.toBe(enUS.login.failed.join(" "));
    // Even here, where a password door exists, it is not this person's: the
    // account in the way is somebody else's.
    expect(message).not.toMatch(/release|cleared/i);
    expect(message.toLowerCase()).not.toContain("your password");
  });

  it("puts the deployment's product name above the sign-in heading", async () => {
    // Why the name's route is public: this page has it before anyone signs in.
    installGateway(
      { needs_setup: false, registration_enabled: false, sign_on_only: true },
      [{ id: "sso", display_name: "Single sign-on", type: "oidc" }],
    );

    renderLogin(createEnUS("Acme Assist"));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in" }),
    ).toBeTruthy();
    expect(screen.getByText("Acme Assist")).toBeTruthy();
    expect(screen.queryByText("HartMesh")).toBeNull();
  });
});

it.each([false, true])(
  "displays the generic login error for an inherited key in sign-on-only mode %s",
  async (only) => {
    search = "error=constructor";
    installGateway(
      { needs_setup: false, registration_enabled: true, sign_on_only: only },
      [{ id: "company", display_name: "Sign in", type: "oidc" }],
    );
    renderLogin();
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toBe(
        enUS.login.failed.join(" "),
      ),
    );
  },
);
