import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", permissions: ["agents:read", "agents:write"] },
  }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => (id ? "Kim" : null),
}));
rs.mock("@/core/people/hooks", () => ({
  usePeople: () =>
    new Map([["kim", { person: { active: true, name: "Kim", email: "k" } }]]),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  request: rs.fn(),
}));

import {
  ConnectionsReadOnly,
  OwnerConnections,
} from "@/components/workspace/instances/instance-connections";
import * as api from "@/core/agent-instances/api";
import type { ManagedConnection } from "@/core/agent-instances/connections";
import type { SynthView } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.agentInstances.connections;
const lines = enUS.synths.connections;
const row = (change: Partial<ManagedConnection> = {}): ManagedConnection => ({
  id: "calendar",
  name: "Calendar",
  host: "calendar.example",
  description: "Company calendar",
  given: false,
  given_at: null,
  given_by: null,
  can_give: true,
  reason: null,
  ...change,
});
let rows: unknown[];
const writes = () =>
  rs
    .mocked(api.request)
    .mock.calls.filter(([, init]) => init?.method !== undefined);
beforeEach(() => {
  rows = [row()];
  rs.mocked(api.request)
    .mockReset()
    .mockImplementation(async () => ({ connections: rows }) as never);
});
afterEach(cleanSynth);
const owner = (change: Partial<SynthView> = {}) =>
  renderSynth(<OwnerConnections instance={synthView(change)} />);
const toggle = () =>
  screen.findByRole<HTMLButtonElement>("switch", { name: "Calendar" });

test("the owner switches a company connection on after reading what it can send and to whom", async () => {
  owner({ shared_count: 2 });
  fireEvent.click(await toggle());
  const dialog = within(screen.getByRole("dialog"));
  for (const text of [
    copy.giveScope("Nova"),
    copy.giveData("Nova"),
    copy.giveAccount,
    copy.brief("Nova"),
    copy.members(3, "Nova"),
  ])
    expect(dialog.getByText(text)).toBeDefined();
  expect(writes()).toHaveLength(0);
  fireEvent.click(dialog.getByRole("button", { name: copy.give }));
  await waitFor(() => expect(writes()).toHaveLength(1));
  expect(writes()[0]![0]).toContain("/connections/calendar");
  expect(writes()[0]![1]!.method).toBe("PUT");
});
test("a private synth's connections speak of nobody else", async () => {
  owner({ sharing: "private", shared_count: 0 });
  fireEvent.click(await toggle());
  expect(
    within(screen.getByRole("dialog")).queryByText(copy.members(1, "Nova")),
  ).toBeNull();
});
test("switching off needs no confirmation, and says who switched it on", async () => {
  rows = [
    row({ given: true, given_by: "kim", given_at: "2026-11-02T10:00:00Z" }),
  ];
  owner();
  await screen.findByText(
    "calendar.example · " + copy.givenBy("Kim", "Nov 2, 2026"),
  );
  fireEvent.click(await toggle());
  await waitFor(() => expect(writes()).toHaveLength(1));
  expect(writes()[0]![1]!.method).toBe("DELETE");
});
test("a connection just switched on says so before the list is read again", async () => {
  rows = [row({ service_name: "Calendar", host: "" })];
  owner();
  const flip = await toggle();
  rs.mocked(api.request).mockImplementation(async (_, init) =>
    init?.method ? ({} as never) : new Promise<never>(() => undefined),
  );
  fireEvent.click(flip);
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: copy.give }),
  );
  await screen.findByText(/^Switched on by you, \w{3} \d{1,2}, \d{4}$/);
});
test.each([
  "switched-off",
  "not-remote",
  "per-person-credentials",
  "per-request-credentials",
  "agent-credential",
  "long-running",
  "ambiguous",
] as const)("a connection that cannot be used says why: %s", async (reason) => {
  rows = [row({ can_give: false, reason })];
  owner();
  await screen.findByText(
    "calendar.example · " +
      (reason === "agent-credential"
        ? copy.credentialReserved
        : copy.reasons[reason]),
  );
  expect((await toggle()).disabled).toBe(true);
});
test.each([
  ["app-unavailable", "Not available right now"],
  ["private-not-allowed", "Private accounts are not allowed"],
] as const)(
  "a connection that is kept says so and can still be switched: %s",
  async (reason, line) => {
    rows = [row({ service_name: "Calendar", reason })];
    owner().unmount();
    owner();
    await screen.findByText(line);
    expect((await toggle()).disabled).toBe(false);
    cleanSynth();
    rows = [
      row({
        service_name: "Calendar",
        reason,
        given: true,
        given_by: "kim",
        given_at: "2026-11-02T10:00:00Z",
      }),
    ];
    owner();
    await screen.findByText(copy.givenBy("Kim", "Nov 2, 2026"));
    expect(screen.getByText(line)).toBeDefined();
    expect((await toggle()).disabled).toBe(false);
  },
);
test("a person it is shared with reads one line and switches nothing", async () => {
  rows = [{ name: "Calendar" }, { name: "Mail" }];
  const shared = { access: "shared", owner_id: "kim" } as const;
  let view = renderSynth(<ConnectionsReadOnly instance={synthView(shared)} />);
  await screen.findByText(
    lines.companyReadOnly("Nova", "Kim", "Calendar, Mail"),
  );
  expect(screen.queryByRole("switch")).toBeNull();
  view.unmount();
  view = renderSynth(
    <ConnectionsReadOnly instance={synthView({ ...shared, owner_id: null })} />,
  );
  await screen.findByText(
    lines.companyReadOnlyOwnerless("Nova", "Calendar, Mail"),
  );
  view.unmount();
  rows = [];
  renderSynth(<ConnectionsReadOnly instance={synthView(shared)} />);
  await screen.findByText(lines.companyNone("Nova"));
});
test("no screen offers a person's own connections to a synth", async () => {
  owner();
  await toggle();
  expect(document.body.textContent).not.toMatch(
    /your (own )?connections|personal connection/i,
  );
});
