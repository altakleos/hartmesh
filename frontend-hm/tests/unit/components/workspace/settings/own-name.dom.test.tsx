import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";

import { AccountSettingsPage } from "@/components/workspace/settings/account-settings-page";
import { AuthProvider } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { RuntimeProductProvider } from "@/core/product/context";
import { DEFAULT_IDENTITY } from "@/core/product/identity";

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined }),
  usePathname: () => "/workspace",
}));

const toni: User = {
  id: "toni",
  email: "toni@example.com",
  name: null,
  system_role: "user",
  needs_setup: false,
};

type Sent = { act_id: string; name: string | null };
let sent: Sent[];
/** What becomes of the next POST. */
let answer: (body: Sent) => Promise<Response>;
/** What the Gateway says when asked what became of a press. */
let stored: { done: boolean; name: string | null };

const json = (body: unknown, status = 200) =>
  Promise.resolve(Response.json(body, { status }));
const lostAnswer = () => Promise.reject(new TypeError("Failed to fetch"));

beforeEach(() => {
  sent = [];
  stored = { done: false, name: null };
  answer = (body) => json({ name: body.name });
  rs.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = typeof input === "string" ? input : (input as Request).url;
    if (url.includes("/api/v1/auth/name")) {
      if (init?.method !== "POST") return json(stored);
      const body = JSON.parse(init.body as string) as Sent;
      sent.push(body);
      return answer(body);
    }
    if (url.includes("/api/v1/auth/me"))
      return json({ ...toni, name: stored.name });
    return json({ links: [] });
  });
});

afterEach(() => {
  cleanup();
  rs.useRealTimers();
  rs.restoreAllMocks();
});

function account(user: User = toni) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <RuntimeProductProvider snapshot={DEFAULT_IDENTITY} initialLocale="en-US">
        <AuthProvider initialUser={user}>
          <AccountSettingsPage />
        </AuthProvider>
      </RuntimeProductProvider>
    </QueryClientProvider>,
  );
}

const button = (name: string) => screen.getByRole("button", { name });
const field = () => screen.getByLabelText<HTMLInputElement>("Name");

async function save(name: string) {
  fireEvent.change(field(), { target: { value: name } });
  await act(async () => {
    fireEvent.click(button("Save"));
  });
}

const pass = (ms: number) => act(() => rs.advanceTimersByTimeAsync(ms));

test("a first name is saved and the page shows it", async () => {
  account();
  fireEvent.click(button("Add a name"));
  expect(screen.getByRole("dialog", { name: "Add a name" })).toBeTruthy();
  expect(screen.getByText("Everybody here can see this name.")).toBeTruthy();
  expect(field().maxLength).toBe(200);
  await save("  Toni Example ");
  expect(sent.map(({ name }) => name)).toEqual(["Toni Example"]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Toni Example")).toBeTruthy();
  expect(screen.getByText("toni@example.com")).toBeTruthy();
  expect(button("Change name")).toBeTruthy();
});

test("a name that is there is corrected or taken away, and an unchanged one is not sent", async () => {
  account({ ...toni, name: "Toni Example" });
  fireEvent.click(button("Change name"));
  expect(field().value).toBe("Toni Example");
  await save("Toni Example");
  expect(sent).toEqual([]);
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(button("Change name"));
  await save(" ");
  expect(sent.map(({ name }) => name)).toEqual([null]);
  expect(button("Add a name")).toBeTruthy();
});

test("an address as a name is refused at the field", async () => {
  answer = () => json({ detail: { code: "not_understood" } }, 422);
  account();
  fireEvent.click(button("Add a name"));
  await save("toni@example.com");
  expect(screen.getByRole("alert").textContent).toBe(
    "A name can't be an email address.",
  );
  expect(field().getAttribute("aria-invalid")).toBe("true");
});

test("a lost answer for a name that was stored is learned by asking", async () => {
  rs.useFakeTimers();
  stored = { done: true, name: "Toni Example" };
  answer = lostAnswer;
  account();
  fireEvent.click(button("Add a name"));
  await save("Toni Example");
  await pass(0);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Toni Example")).toBeTruthy();
});

test("a name that was not stored is said so, and the next press is the same one", async () => {
  rs.useFakeTimers();
  answer = lostAnswer;
  account();
  fireEvent.click(button("Add a name"));
  await save("Toni Example");
  await pass(6_000);
  expect(screen.getByRole("alert").textContent).toBe(
    "It was not saved. Check your connection and try again.",
  );
  expect(field().value).toBe("Toni Example");
  answer = (body) => json({ name: body.name });
  await save("Toni Example");
  expect(sent).toHaveLength(2);
  expect(sent[1]!.act_id).toBe(sent[0]!.act_id);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the button and its window ask the server nothing", async () => {
  account();
  const settled = () =>
    act(() => new Promise<void>((resolve) => setTimeout(resolve, 60)));
  await settled();
  const asked = rs.mocked(globalThis.fetch).mock.calls.length;
  fireEvent.click(button("Add a name"));
  await settled();
  expect(rs.mocked(globalThis.fetch).mock.calls.length).toBe(asked);
});

test("a company sign-in offers no way to edit the name", () => {
  account({ ...toni, name: "Toni Example", oauth_provider: "company" });
  expect(screen.queryByRole("button", { name: /name/i })).toBeNull();
});
