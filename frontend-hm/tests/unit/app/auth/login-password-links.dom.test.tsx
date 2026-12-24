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
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ isAuthenticated: false, user: null, isLoading: false }),
}));

import LoginPage from "@/app/(auth)/login/page";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

let status: Record<string, unknown>;

beforeEach(() => {
  status = { needs_setup: false, registration_enabled: false };
  rs.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    Response.json(
      (input instanceof Request ? input.url : String(input)).includes(
        "/providers",
      )
        ? { providers: [] }
        : status,
    ),
  );
});
afterEach(() => {
  cleanup();
  search = "";
  rs.restoreAllMocks();
});

async function page(zh = false) {
  render(
    <I18nContext.Provider
      value={{
        locale: zh ? "zh-CN" : "en-US",
        setLocale: () => undefined,
        t: zh ? zhCN : enUS,
      }}
    >
      <LoginPage />
    </I18nContext.Provider>,
  );
  await waitFor(() => expect(document.querySelector("form")).toBeTruthy());
  return document.querySelector("main")?.textContent ?? "";
}
const released = "Trouble signing in? Ask an administrator at your company.";
const forgot = "Forgot your password? Ask an administrator for a new link.";
const signedOut =
  "You were signed out because a new link was made for you. Use the new link to choose a password.";

describe("while administrators can make links", () => {
  beforeEach(() => {
    status.password_links = true;
  });

  it("says what to do about a forgotten password", async () => {
    const text = await page();
    expect(text).toContain(forgot);
    expect(text).not.toContain(released);
  });

  it("sends nobody for another link who was just told to use the new one", async () => {
    search = "next=%2Fworkspace&error=new_link";
    const text = await page();
    expect(screen.getByRole("alert").textContent).toBe(signedOut);
    expect(text).not.toContain(forgot);
    expect(text).not.toContain(released);
  });

  it("looks like a message for a new link, and like a refusal for the rest", async () => {
    const look = () => screen.getByRole("alert").outerHTML;
    search = "error=new_link";
    await page();
    expect(look()).toMatch(/bg-warn-bg.*text-warn/s);
    expect(look()).not.toMatch(/\b(bg|text)-bad/);
    cleanup();
    search = "error=sso_access_off";
    await page();
    expect(look()).toMatch(/bg-bad-bg.*text-bad/s);
  });

  it("does the same in Chinese", async () => {
    search = "error=new_link";
    const text = await page(true);
    expect(screen.getByRole("alert").textContent).toBe(
      "已为你生成新链接，因此你的登录已失效。请使用新链接设置密码。",
    );
    expect(text).not.toMatch(/忘记密码|无法登录？/);
    // The page behind that link.
    expect(zhCN.passwordLink.signInAs.join("ana@example.com")).toBe(
      "你的登录邮箱是 ana@example.com。",
    );
    cleanup();
    search = "error=account_disabled";
    await page(true);
    expect(screen.getByRole("alert").textContent).toBe(
      "你使用 HartMesh 的权限已被停用。如需恢复，请联系你所在公司的管理员。",
    );
    cleanup();
    search = "";
    expect(await page(true)).toContain("忘记密码？请联系管理员获取新链接。");
  });

  it("speaks of no forgotten password to somebody who makes an account", async () => {
    status.registration_enabled = true;
    await page();
    fireEvent.click(screen.getByRole("button", { name: /Sign up/ }));
    expect(screen.queryByText(forgot)).toBeNull();
    screen.getByText(released);
  });
});

it.each([undefined, false, "true"])(
  "stays as it was without the server's word for it (%s)",
  async (value) => {
    status.password_links = value;
    search = "error=new_link";
    const text = await page();
    expect(text).toContain(released);
    expect(text).not.toMatch(/link/i);
    expect(screen.getByRole("alert").textContent).toBe(
      enUS.login.failed.join(" "),
    );
  },
);
