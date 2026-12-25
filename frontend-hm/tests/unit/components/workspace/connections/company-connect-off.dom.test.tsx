import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mock = rs.hoisted(() => ({
  load: rs.fn(),
  start: rs.fn(),
  saveKey: rs.fn(),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "default", system_role: "admin" } }),
}));
rs.mock("@/core/features/hooks", () => ({
  useBranding: () => ({
    providerName: "Example",
    providerLabel: "Example",
    supportURL: null,
  }),
}));
rs.mock("@/core/connections/api", () => ({
  loadConnections: mock.load,
  signIn: mock.start,
  saveKey: mock.saveKey,
  checkConnection: rs.fn(),
  disconnect: rs.fn(),
}));
rs.mock("next/navigation", () => ({ useRouter: () => ({ push: rs.fn() }) }));
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/settings/tool-settings-page", () => ({
  ToolSettingsPage: () => null,
}));

import { ConnectionsSettingsPage } from "@/components/workspace/connections/settings-page";
import { syncSettingsLocation } from "@/components/workspace/settings/settings-dialog-store";
import type { ServiceView } from "@/core/connections/types";
import { noteGates } from "@/core/features/gates";

import { adminService, answer } from "../../../../fixtures/connection-rows";

import {
  leaveAddress,
  mount,
  openList,
  pageTitle,
  readRow,
  rowOf,
} from "./support";

beforeEach(() => {
  noteGates({ first_page: true });
  [mock.load, mock.start, mock.saveKey].forEach((call) => call.mockReset());
});
afterEach(cleanup);

const off = (id: string, changes: Partial<ServiceView> = {}) =>
  adminService(id, 0, {
    status: "off",
    enabled_by: null,
    enabled_at: null,
    company: null,
    ...changes,
  });
const unset = (row: ServiceView): ServiceView => ({
  ...row,
  setup: { ...row.setup!, client: "provided", state: "needed" },
});
const lines = (window: HTMLElement) =>
  [...window.querySelectorAll("p")].map((line) => line.textContent);

let client: Awaited<ReturnType<typeof mount>>;
/** What the list says once a colleague has changed something. */
async function meanwhile(rows: ServiceView[]) {
  mock.load.mockResolvedValue(answer(rows));
  await act(async () => {
    await client.invalidateQueries();
    // The list shows a new state one timer later.
    await new Promise((done) => setTimeout(done, 20));
  });
}
async function list(rows: ServiceView[], zh = false) {
  mock.load.mockResolvedValue(answer(rows));
  client = await mount(<ConnectionsSettingsPage title={pageTitle} />, zh);
  return openList(zh ? "公司连接" : "Company connections");
}
const pressConnect = (panel: HTMLElement, name: string) =>
  fireEvent.click(
    within(rowOf(panel, name)).getByRole("button", {
      name: /Connect|连接|Enter key/,
    }),
  );
const question = async () => screen.findByRole("dialog");

describe("a company connection to a disabled service", () => {
  it("lists it only where the first page is open", async () => {
    noteGates({});
    const closed = await list([off("sample-mail")]);
    expect(rowOf(closed, "Sample Mail")).toBeUndefined();
    cleanup();
    leaveAddress();
    noteGates({ first_page: true });
    const panel = await list([off("sample-mail")]);
    expect(readRow(panel, "Sample Mail").state).toBe("Not connected");
  });

  it.each([
    [
      false,
      "This also switches Sample Mail on here, so that people can connect their own account.",
    ],
    [true, "这也会在此处开启 Sample Mail，让大家可以连接自己的账号。"],
  ])("says what else happens, Chinese %s", async (zh, line) => {
    const panel = await list([off("sample-mail")], zh);
    pressConnect(panel, "Sample Mail");
    const window = await question();
    // Early enough to be read before the button is in reach.
    expect(lines(window)[1]).toBe(line);
    fireEvent.click(
      within(window).getByRole("button", { name: /Continue|前往/ }),
    );
    await waitFor(() => expect(mock.start).toHaveBeenCalled());
    // No choice for the company's account, then the wish.
    expect(mock.start.mock.calls[0]!.slice(5)).toEqual([undefined, true]);
  });

  it("leaves out who else could connect where nobody can", async () => {
    const panel = await list([
      off("sample-mail", { offered: { personal: null, company: "sign-in" } }),
    ]);
    pressConnect(panel, "Sample Mail");
    expect(lines(await question())).toContain(
      "This also switches Sample Mail on here.",
    );
  });

  it("says nothing of it for a service that is on", async () => {
    const panel = await list([
      adminService("sample-mail", 0, { company: null }),
    ]);
    pressConnect(panel, "Sample Mail");
    const window = await question();
    expect(window.textContent).not.toContain("also switches");
    fireEvent.click(within(window).getByRole("button", { name: /Continue/ }));
    await waitFor(() => expect(mock.start).toHaveBeenCalled());
    expect(mock.start.mock.calls[0]!.slice(5)).toEqual([undefined]);
  });

  it("sends the wish with a key", async () => {
    mock.saveKey.mockResolvedValue(null);
    const panel = await list([off("sample-pay")]);
    pressConnect(panel, "Sample Pay");
    const window = await question();
    expect(lines(window)).toContain("This also switches Sample Pay on here.");
    for (const field of window.querySelectorAll("input"))
      fireEvent.change(field, { target: { value: "made-up" } });
    fireEvent.click(
      within(window).getByRole("button", { name: "Save and check" }),
    );
    await waitFor(() => expect(mock.saveKey).toHaveBeenCalled());
    expect(mock.saveKey.mock.calls[0]!.slice(3)).toEqual([undefined, true]);
  });

  it.each([
    ["off", off("sample-mail")],
    [
      "on",
      adminService("sample-mail", 0, { company: null, status: "being-set-up" }),
    ],
  ])("leads to the steps of one not yet set up, %s", async (_, row) => {
    const panel = await list([unset(row)]);
    pressConnect(panel, "Sample Mail");
    await waitFor(() =>
      expect(
        document.querySelector("[data-connections-page=services]"),
      ).not.toBeNull(),
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() =>
      expect(document.activeElement?.textContent).toBe("Set up"),
    );
  });

  const on = (id: string) => adminService(id, 0, { company: null });
  const confirm = (window: HTMLElement) =>
    fireEvent.click(
      within(window).getByRole("button", {
        name: /^Continue|^Save and check/,
      }),
    );
  const fill = (window: HTMLElement) => {
    for (const field of window.querySelectorAll("input"))
      fireEvent.change(field, { target: { value: "made-up" } });
  };

  it.each(["sample-mail", "sample-pay"])(
    "closed, sends no wish for %s switched off under an open question",
    async (id) => {
      noteGates({});
      const panel = await list([on(id)]);
      const name = on(id).name;
      pressConnect(panel, name);
      const window = await question();
      await meanwhile([off(id)]);
      expect(window.textContent).not.toContain("also switches");
      fill(window);
      confirm(window);
      const sent = id === "sample-pay" ? mock.saveKey : mock.start;
      await waitFor(() => expect(sent).toHaveBeenCalled());
      expect(sent.mock.calls[0]).toHaveLength(id === "sample-pay" ? 4 : 6);
    },
  );

  it.each([
    ["switched off", on("sample-mail"), off("sample-mail"), 7],
    ["switched on", off("sample-mail"), on("sample-mail"), 6],
  ])(
    "asks again about a service %s under an open question",
    async (_, before, after, sent) => {
      const panel = await list([before]);
      pressConnect(panel, "Sample Mail");
      const window = await question();
      const read = lines(window);
      await meanwhile([after]);
      expect(lines(window)).toEqual(read);
      confirm(window);
      const alert = await within(window).findByRole("alert");
      expect(alert.textContent).toContain("has changed meanwhile");
      // On top, with the focus, so that it has been in view.
      expect(document.activeElement).toBe(alert);
      expect(window.querySelector("p")).toBe(alert);
      expect(mock.start).not.toHaveBeenCalled();
      expect(lines(window)).not.toEqual(read);
      confirm(window);
      await waitFor(() => expect(mock.start).toHaveBeenCalled());
      expect(mock.start.mock.calls[0]).toHaveLength(sent);
    },
  );
});

describe("what the list and the question must not leave out", () => {
  it("puts the line before the fields of a key", async () => {
    const panel = await list([off("sample-pay")]);
    pressConnect(panel, "Sample Pay");
    const window = await question();
    const line = [...window.querySelectorAll("p")].find((p) =>
      p.textContent?.startsWith("This also switches"),
    )!;
    expect(
      line.compareDocumentPosition(window.querySelector("input")!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it.each(["sample-mail", "sample-pay"])(
    "marks %s as not tested, in the list and in the question",
    async (id) => {
      const row = off(id, { unverified: true });
      const panel = await list([row]);
      expect(readRow(panel, row.name).mark).toBe("Not tested yet");
      pressConnect(panel, row.name);
      expect((await question()).textContent).toContain("Not tested yet");
    },
  );

  it("adds no mark where the first page is not offered", async () => {
    noteGates({});
    const row = adminService("sample-mail", 0, {
      company: null,
      unverified: true,
    });
    const panel = await list([row]);
    expect(readRow(panel, row.name).mark).toBe("");
    pressConnect(panel, row.name);
    expect((await question()).textContent).not.toContain("Not tested yet");
  });

  it.each(["no-secret", "no-database"] as const)(
    "does not say that no service exists when it is %s",
    async (reason) => {
      mock.load.mockResolvedValue(
        answer([adminService("sample-mail", 0, { company: null })], {
          reason,
          catalogue: "ready",
        }),
      );
      window.history.replaceState(
        null,
        "",
        "/?settings=connections&connections_page=company",
      );
      syncSettingsLocation();
      await mount(<ConnectionsSettingsPage title={pageTitle} />);
      await waitFor(() => expect(mock.load).toHaveBeenCalled());
      await act(() => new Promise((done) => setTimeout(done, 20)));
      expect(document.body.textContent).not.toContain("No service here offers");
    },
  );

  it("says so where none does", async () => {
    const panel = await list([
      off("sample-mail", { offered: { personal: "sign-in", company: null } }),
    ]);
    expect(panel.textContent).toContain("No service here offers");
  });
});
