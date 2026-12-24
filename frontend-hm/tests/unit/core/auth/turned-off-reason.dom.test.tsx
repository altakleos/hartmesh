import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { act, cleanup, render } from "@testing-library/react";
import { useEffect } from "react";

const router = rs.hoisted(() => ({ push: rs.fn() }));
rs.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/workspace",
}));
rs.mock("next/headers", () => ({
  cookies: async () => ({ get: () => ({ value: "session" }) }),
}));
rs.mock("@/core/static-mode", () => ({ isStaticWebsiteOnly: () => false }));
rs.mock("@/core/i18n/hooks", () => ({
  useI18n: () => ({ t: { common: { loading: "Loading" } } }),
}));

import { RedirectToLogin } from "@/components/workspace/redirect-to-login";
import { fetch as apiFetch } from "@/core/api/fetcher";
import { AuthProvider, useAuth, type User } from "@/core/auth/AuthProvider";
import { getServerSideUser } from "@/core/auth/server";

const alice: User = {
  id: "alice",
  email: "alice@example.com",
  system_role: "user",
  needs_setup: false,
};
const next = encodeURIComponent("/workspace/chats/1?settings=account");
const signIn = `/login?next=${next}`;
const told = `${signIn}&error=account_disabled`;

const refused = (code: string) =>
  new Response(JSON.stringify({ detail: { code, message: "INTERNAL" } }), {
    status: 401,
  });

// What the server says, and the address each kind of 401 leads to.
const CASES = [
  ["account_disabled", told],
  ["new_link", `${signIn}&error=new_link`],
  ["token_invalid", signIn],
  ["sign_on_required", signIn],
] as const;

let refresh: () => Promise<void>;

function Probe() {
  const auth = useAuth();
  useEffect(() => {
    refresh = auth.refreshUser;
  });
  return null;
}

beforeEach(() => {
  router.push.mockReset();
  window.history.replaceState({}, "", "/workspace/chats/1?settings=account");
});

afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});

describe.each(CASES)("an open page refused with %s", (code, address) => {
  it("leaves for that sign-in address when any request is refused", async () => {
    rs.stubGlobal(
      "fetch",
      rs.fn(async () => refused(code)),
    );
    await expect(apiFetch("/api/models")).rejects.toThrow();
    const url = new URL(window.location.href);
    expect(`${url.pathname}${url.search}`).toBe(address);
  });

  it("leaves for that sign-in address from the check of the session", async () => {
    rs.stubGlobal(
      "fetch",
      rs.fn(async () => refused(code)),
    );
    render(
      <AuthProvider initialUser={alice}>
        <Probe />
      </AuthProvider>,
    );
    await act(() => refresh());
    expect(router.push).toHaveBeenCalledWith(address);
  });

  it("leaves for that sign-in address at the first load", async () => {
    rs.stubGlobal(
      "fetch",
      rs.fn(async () => refused(code)),
    );
    const result = await getServerSideUser();
    expect(result.tag).toBe("unauthenticated");
    const replace = rs.fn();
    rs.stubGlobal("location", {
      pathname: "/workspace/chats/1",
      search: "?settings=account",
      replace,
    });
    render(
      <RedirectToLogin
        refused={"refused" in result ? result.refused : undefined}
      />,
    );
    expect(replace).toHaveBeenCalledWith(address);
  });
});

it("leaves for the plain sign-in address when the refusal has no body", async () => {
  rs.stubGlobal(
    "fetch",
    rs.fn(async () => new Response(null, { status: 401 })),
  );
  await expect(apiFetch("/api/models")).rejects.toThrow();
  const url = new URL(window.location.href);
  expect(`${url.pathname}${url.search}`).toBe(signIn);
});
