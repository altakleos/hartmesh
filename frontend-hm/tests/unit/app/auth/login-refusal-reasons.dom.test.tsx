import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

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
rs.mock("@/components/ui/flickering-grid", () => ({
  FlickeringGrid: () => null,
}));

import LoginPage from "@/app/(auth)/login/page";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

/** The code a password attempt is refused with; `null` leaves no password form. */
let passwordRefusal: string | null = null;

beforeEach(() => {
  rs.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = input instanceof Request ? input.url : String(input);
    if (url.includes("/login/local"))
      return Promise.resolve(
        new Response(
          JSON.stringify({
            detail: { code: passwordRefusal, message: "INTERNAL" },
          }),
          { status: 401 },
        ),
      );
    return Promise.resolve(
      new Response(
        JSON.stringify(
          url.includes("/providers")
            ? {
                providers: [
                  { id: "company", display_name: "Acme", type: "oidc" },
                ],
              }
            : {
                needs_setup: false,
                registration_enabled: false,
                sign_on_only: passwordRefusal === null,
              },
        ),
        { headers: { "Content-Type": "application/json" } },
      ),
    );
  });
});

afterEach(() => {
  rs.restoreAllMocks();
  cleanup();
  search = "";
  passwordRefusal = null;
  window.history.replaceState({}, "", "/");
});

function renderPage(t = enUS) {
  render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t }}
    >
      <LoginPage />
    </I18nContext.Provider>,
  );
}

/** Send the password form and return the sentence the page answers with. */
async function triedPassword() {
  const password = await waitFor(() =>
    screen.getByLabelText(enUS.login.password, { selector: "input" }),
  );
  fireEvent.change(
    screen.getByLabelText(enUS.login.email, { selector: "input" }),
    { target: { value: "pat@example.com" } },
  );
  fireEvent.change(password, { target: { value: "fixture-password" } });
  fireEvent.submit(password.closest("form")!);
  // The old notice leaves as soon as the form is sent.
  await waitFor(() =>
    expect(
      screen.queryByRole("alert")?.textContent ?? enUS.login.failed[0],
    ).not.toContain("no access"),
  );
  return (await screen.findByRole("alert")).textContent;
}

/** Press the company button and return where the browser was sent. */
async function pressedSignIn(t = enUS, rendered = false) {
  if (!rendered) renderPage(t);
  const button = await waitFor(() =>
    screen.getByRole("button", { name: t.login.continueWith("Acme") }),
  );
  const notice = screen.queryByRole("alert")?.textContent ?? null;
  window.history.replaceState({}, "", "/login");
  fireEvent.click(button);
  return { notice, asked: new URL(window.location.href) };
}

describe("a refusal the sign-in page explains", () => {
  it.each([
    [
      "English",
      enUS,
      "This account has no access to HartMesh. Press the button again and choose your work account. If you did, ask an administrator at your company.",
    ],
    [
      "Chinese",
      zhCN,
      "此账号没有使用 HartMesh 的权限。 请再次点击按钮并选择你的工作账号。如果已经选择了工作账号，请联系你所在公司的管理员。",
    ],
  ] as const)(
    "tells a private account to choose the work account, in %s",
    async (_language, t, sentence) => {
      search = "error=sso_wrong_account";
      const { notice, asked } = await pressedSignIn(t);

      expect(notice).toBe(sentence);
      expect(asked.pathname).toBe("/api/v1/auth/oauth/company");
      expect(asked.searchParams.get("prompt")).toBe("select_account");
      expect(asked.searchParams.get("next")).toBe("/workspace");
    },
  );

  it("says access was turned off to somebody sent here from an open page", async () => {
    search = "next=%2Fworkspace&error=account_disabled";
    const { notice, asked } = await pressedSignIn();

    expect(notice).toBe(enUS.login.accessOff.join(" "));
    expect(asked.searchParams.has("prompt")).toBe(false);
  });

  it("says access was turned off when the password is refused for that", async () => {
    passwordRefusal = "account_disabled";
    renderPage();

    expect(await triedPassword()).toBe(enUS.login.accessOff.join(" "));
  });

  it("still asks to choose an account after a password was refused", async () => {
    passwordRefusal = "invalid_credentials";
    search = "error=sso_wrong_account";
    renderPage();
    expect(await triedPassword()).toBe(enUS.login.invalidCredentials.join(" "));

    const { asked } = await pressedSignIn(enUS, true);

    expect(asked.searchParams.get("prompt")).toBe("select_account");
  });

  it.each([
    "",
    "sso_access_off",
    "sso_no_access",
    "no_seats_left",
    "sso_email_unusable",
    "sso_email_taken",
    "sso_account_exists",
    "sso_not_allowed",
    "sso_failed",
    "account_disabled",
  ])("asks the provider nothing more after %s", async (code) => {
    search = code ? `error=${code}` : "";
    const { asked } = await pressedSignIn();

    expect([...asked.searchParams.keys()]).toEqual(["next", "remember_me"]);
  });
});
