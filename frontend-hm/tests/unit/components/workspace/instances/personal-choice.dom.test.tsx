import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "kim",
      system_role: "user",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
const features = rs.hoisted(() => ({
  useAgentInstances: () => ({ connections: true }),
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/features", () => features);
rs.mock("@/core/features/hooks", () => features);
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  request: rs.fn(),
}));

import { PersonalConnections } from "@/components/workspace/instances/personal-connections";
import * as api from "@/core/agent-instances/api";
import type { PersonalGrant } from "@/core/agent-instances/connections";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const words = (en: string, zh: string) => ({ en, zh });
const choices = {
  without: {
    name: words("Look only", "仅查看"),
    text: words("Reads {service}.", "读取 {service}。"),
  },
  with: {
    name: words("May also order", "也可以下单"),
    text: words("Orders for you, too.", "也会替你下单。"),
  },
};
const grant = (changes: Partial<PersonalGrant> = {}): PersonalGrant => ({
  service_id: "sample-shop",
  name: "Sample Shop",
  account_label: "kim@example.test",
  state: "connected",
  granted: true,
  granted_at: "2026-01-15T10:00:00Z",
  limited: false,
  choice: "without",
  choices,
  ...changes,
});
let rows: PersonalGrant[];
type Write = (path: string, init: RequestInit) => Promise<unknown>;
let write: Write;
const writes = () =>
  rs
    .mocked(api.request)
    .mock.calls.filter(([, init]) => init?.method)
    .map(([path, init]) => [init!.method, String(path), init!.body]);
beforeEach(() => {
  rows = [grant()];
  write = async (_path, init) => {
    const { choice } = JSON.parse(init.body as string) as {
      choice: "with" | "without";
    };
    rows = [grant({ choice })];
  };
  rs.mocked(api.request)
    .mockReset()
    .mockImplementation(
      async (path, init) =>
        (init?.method
          ? await write(String(path), init)
          : { connections: rows }) as never,
    );
});
afterEach(cleanSynth);

const show = () => renderSynth(<PersonalConnections instance={synthView()} />);
const LINK = "Change what it may do: Sample Shop";
const link = () => screen.findByRole("button", { name: LINK });
async function open() {
  const opener = await link();
  opener.focus();
  fireEvent.click(opener);
  return screen.findByRole("dialog", { name: "Sample Shop for Nova" });
}
const press = (window: HTMLElement, name: string) =>
  fireEvent.click(within(window).getByRole("button", { name }));

test("a row begins with what was chosen, and only one that is on can be changed", async () => {
  show();
  await link();
  expect(screen.getByText("Look only").tagName).toBe("STRONG");
  expect(screen.getByRole("listitem").textContent).toContain(
    "Look only · kim@example.test · Connected",
  );
  cleanSynth();
  for (const other of [
    grant({ granted: false, choice: null }),
    grant({ choice: "with", choices: null }),
    grant({ choice: undefined, choices: undefined }),
  ]) {
    rows = [other];
    show();
    await screen.findByRole("switch");
    expect(screen.queryByRole("button", { name: LINK })).toBeNull();
    expect(document.querySelector("strong")).toBeNull();
    cleanSynth();
  }
});

test("the window shows both choices in the service's own words, and saves another one", async () => {
  show();
  const window = await open();
  const group = within(window).getByRole("group", {
    name: "What may it do with your Sample Shop?",
  });
  const [without, also] = within(group).getAllByRole<HTMLInputElement>("radio");
  expect(without!.checked).toBe(true);
  expect(document.activeElement).toBe(without);
  expect(within(group).getByText("Reads Sample Shop.")).toBeDefined();
  expect(
    within(window).getByText("It counts from your next message on."),
  ).toBeDefined();
  fireEvent.click(also!);
  press(window, "Save");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(writes()).toEqual([
    [
      "PUT",
      expect.stringMatching(/\/my-connections\/sample-shop\/choice$/),
      JSON.stringify({ choice: "with" }),
    ],
  ]);
  expect(await screen.findByText("May also order")).toBeDefined();
  expect(document.activeElement).toBe(await link());
});

test("cancelling changes nothing", async () => {
  show();
  const window = await open();
  fireEvent.click(within(window).getAllByRole("radio")[1]!);
  press(window, "Cancel");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(writes()).toEqual([]);
  // What was picked and not saved is not picked the next time.
  expect(
    within(await open()).getAllByRole<HTMLInputElement>("radio")[0]!.checked,
  ).toBe(true);
});

test.each([
  [
    "not-switched-on",
    "Sample Shop is switched off for Nova. Switch it on first.",
  ],
  ["no-choice", "There is nothing to choose for Sample Shop right now."],
] as const)(
  "a refused change stays in the window and says why: %s",
  async (reason, text) => {
    write = async () => {
      rows = [grant({ granted: false, choice: null })];
      throw new api.InstanceApiError(409, "private", reason);
    };
    show();
    const window = await open();
    fireEvent.click(within(window).getAllByRole("radio")[1]!);
    press(window, "Save");
    expect((await within(window).findByRole("alert")).textContent).toBe(text);
    // The link is gone with the switch, so the switch takes the focus.
    press(window, "Cancel");
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("switch")),
    );
  },
);

test("a change whose answer was lost is looked up", async () => {
  write = async () => {
    rows = [grant({ choice: "with" })];
    throw new TypeError("offline");
  };
  show();
  let window = await open();
  fireEvent.click(within(window).getAllByRole("radio")[1]!);
  press(window, "Save");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await screen.findByText("May also order");

  write = async () => {
    throw new TypeError("offline");
  };
  window = await open();
  fireEvent.click(within(window).getAllByRole("radio")[0]!);
  press(window, "Save");
  expect((await within(window).findByRole("alert")).textContent).toBe(
    "That did not work, and nothing was changed. Try again.",
  );
});

test("nobody says that nothing was changed while that is not known", async () => {
  show();
  const window = await open();
  rs.mocked(api.request).mockRejectedValue(new TypeError("offline"));
  fireEvent.click(within(window).getAllByRole("radio")[1]!);
  press(window, "Save");
  const alert = await within(window).findByRole("alert");
  expect(alert.textContent).not.toContain("nothing was changed");
});

test("a save under way is sent once, and the window waits for it", async () => {
  let done!: () => void;
  write = () => new Promise<void>((resolve) => (done = resolve));
  show();
  const window = await open();
  press(window, "Save");
  press(window, "Save");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.getByRole("dialog")).toBe(window);
  expect(writes()).toHaveLength(1);
  await act(async () => done());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("what was held back can be switched off after its service lost the choice", async () => {
  rows = [grant({ state: "no-longer-offered", choices: null })];
  write = async () => {
    rows = [
      grant({
        state: "no-longer-offered",
        choices: null,
        granted: false,
        choice: null,
      }),
    ];
  };
  show();
  const control = await screen.findByRole<HTMLButtonElement>("switch");
  expect(screen.getByRole("listitem").textContent).toContain("Not available");
  expect(control.disabled).toBe(false);
  fireEvent.click(control);
  await waitFor(() => expect(writes()[0]?.[0]).toBe("DELETE"));
  await waitFor(() => expect(control.disabled).toBe(true));
});
