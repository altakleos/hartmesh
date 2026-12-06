import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { act, cleanup, render, screen } from "@testing-library/react";

import { fetch as apiFetch } from "@/core/api/fetcher";
import { AuthProvider, useAuth } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";

const router = { push: rs.fn() };
const mode = { static: false };

rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/chats/example",
  useRouter: () => router,
}));
rs.mock("@/core/static-mode", () => ({
  isStaticWebsiteOnly: () => mode.static,
}));

const user: User = {
  id: "example-user",
  email: "member@example.test",
  system_role: "user",
  needs_setup: false,
};

const session = rs.fn<() => Promise<Response>>();
const offline = () => new Response(null, { status: 503 });
const unauthorized = () => new Response(null, { status: 401 });
const healthy = () => Response.json(user);

function Session() {
  const auth = useAuth();
  return (
    <>
      <output>{auth.connectionStatus}</output>
      <input aria-label="Draft" defaultValue="Keep my place" />
      <span>{auth.user?.id}</span>
    </>
  );
}

function mount() {
  return render(
    <AuthProvider initialUser={user} monitorConnection>
      <Session />
    </AuthProvider>,
  );
}

async function advance(ms: number) {
  await act(async () => rs.advanceTimersByTimeAsync(ms));
}

async function dispatch(event: "online" | "offline") {
  await act(async () => {
    window.dispatchEvent(new Event(event));
  });
}

beforeEach(() => {
  mode.static = false;
  router.push.mockReset();
  session.mockReset();
  session.mockImplementation(async () => offline());
  rs.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout"] });
  rs.stubGlobal(
    "fetch",
    rs.fn(async (input: string) => {
      if (input === "/api/v1/auth/me") return session();
      throw new TypeError("Failed to fetch");
    }),
  );
  window.history.replaceState({}, "", "/workspace/chats/example");
});

afterEach(() => {
  cleanup();
  rs.useRealTimers();
  rs.unstubAllGlobals();
});

describe("workspace session reachability", () => {
  it.each([
    [
      "network error",
      async () => Promise.reject(new TypeError("Failed to fetch")),
    ],
    ["5xx response", async () => offline()],
    ["malformed person", async () => Response.json({})],
  ])(
    "requires two failures for a %s and stops polling on recovery",
    async (_label, fail) => {
      session.mockImplementation(fail);
      mount();
      const draft = screen.getByRole("textbox", { name: "Draft" });
      await dispatch("offline");
      expect(session).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("status").textContent).toBe("online");
      await advance(1_999);
      expect(session).toHaveBeenCalledTimes(1);
      await advance(1);
      expect(session).toHaveBeenCalledTimes(2);
      expect(screen.getByRole("status").textContent).toBe("unreachable");
      await advance(9_999);
      expect(session).toHaveBeenCalledTimes(2);
      await advance(1);
      expect(session).toHaveBeenCalledTimes(3);
      session.mockImplementation(async () => healthy());
      await advance(10_000);
      expect(session).toHaveBeenCalledTimes(4);
      expect(screen.getByRole("status").textContent).toBe("reconnected");
      expect(screen.getByRole("textbox", { name: "Draft" })).toBe(draft);
      expect(router.push).not.toHaveBeenCalled();
      await advance(4_999);
      expect(screen.getByRole("status").textContent).toBe("reconnected");
      await advance(1);
      expect(screen.getByRole("status").textContent).toBe("online");
      await advance(30_000);
      expect(session).toHaveBeenCalledTimes(4);
    },
  );

  it("counts the session's own timeout as a failed check", async () => {
    globalThis.fetch = rs.fn(
      (_input: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () =>
            reject(new DOMException("Check timed out", "AbortError")),
          );
        }),
    );
    mount();
    await dispatch("offline");
    await advance(11_999);
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status").textContent).toBe("online");
    await advance(1);
    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
    await advance(10_000);
    expect(screen.getByRole("status").textContent).toBe("unreachable");
  });

  it("coalesces concurrent signals, retries online immediately during an outage, and leaves a healthy page idle", async () => {
    session.mockImplementationOnce(async () => healthy());
    mount();
    await advance(60_000);
    expect(session).not.toHaveBeenCalled();
    await act(async () => {
      await Promise.allSettled(
        Array.from({ length: 5 }, () => apiFetch("/api/models")),
      );
    });
    await dispatch("offline");
    await dispatch("online");
    expect(session).toHaveBeenCalledTimes(1);
    await advance(10_000);
    await dispatch("online");
    expect(session).toHaveBeenCalledTimes(2);
    await advance(2_000);
    expect(screen.getByRole("status").textContent).toBe("unreachable");
    session.mockImplementation(async () => healthy());
    await dispatch("online");
    expect(session).toHaveBeenCalledTimes(4);
    expect(screen.getByRole("status").textContent).toBe("reconnected");
  });

  it("keeps the page after a transient 401 and lets the session probe own sign-in", async () => {
    mount();
    await dispatch("offline");
    await advance(2_000);
    globalThis.fetch = rs.fn(async (input: RequestInfo | URL) => {
      if (input === "/api/v1/auth/me") return session();
      return unauthorized();
    });
    expect((await apiFetch("/api/models")).status).toBe(401);
    expect(window.location.pathname).toBe("/workspace/chats/example");
    session.mockImplementationOnce(async () => unauthorized());
    await advance(10_000);
    expect(router.push).not.toHaveBeenCalled();
    session.mockImplementationOnce(async () => healthy());
    await advance(10_000);
    expect(screen.getByRole("status").textContent).toBe("reconnected");
    expect(screen.getByText(user.id)).toBeTruthy();
  });

  it("requires three consecutive 401s during an outage", async () => {
    mount();
    await dispatch("offline");
    await advance(2_000);
    session
      .mockImplementationOnce(async () => unauthorized())
      .mockImplementationOnce(async () => offline())
      .mockImplementation(async () => unauthorized());
    await advance(40_000);
    expect(router.push).not.toHaveBeenCalled();
    await advance(10_000);
    expect(router.push).toHaveBeenCalledOnce();
    expect(router.push).toHaveBeenCalledWith(
      "/login?next=%2Fworkspace%2Fchats%2Fexample",
    );
  });

  it("routes to sign-in on the first 401 when the page is healthy", async () => {
    session.mockImplementation(async () => unauthorized());
    mount();
    await dispatch("online");
    expect(router.push).toHaveBeenCalledOnce();
  });

  it("never probes in a static build", async () => {
    mode.static = true;
    mount();
    await dispatch("offline");
    await dispatch("online");
    await advance(60_000);
    expect(session).not.toHaveBeenCalled();
  });
});
