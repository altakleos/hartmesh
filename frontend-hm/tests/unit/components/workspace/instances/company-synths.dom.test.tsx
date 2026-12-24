import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  administrator: true,
  provider: null as string | null,
}));
const names = rs.hoisted(
  () =>
    new Map([
      ["admin", "Robin"],
      ["kim", "Kim"],
      ["lee", "Lee"],
    ]),
);
rs.mock("next/navigation", () => ({
  usePathname: () => "/workspace/synths/company",
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "admin",
      system_role: state.administrator ? "admin" : "user",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    isLoading: false,
    ...(state.administrator ? { administrator: true } : {}),
  }),
  useBranding: () => ({
    administrator: state.administrator,
    providerName: state.provider,
  }),
  useDocumentTitle: () => undefined,
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceHeader: () => null,
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => children,
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => names.get(id) ?? null,
  usePersonNames: (ids: string[]) =>
    new Map(ids.map((id) => [id, names.get(id) ?? null])),
}));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: ({
    onChange,
    includeSelf,
  }: {
    onChange: (person: unknown) => void;
    includeSelf?: boolean;
  }) => (
    <button
      data-self={includeSelf}
      onClick={() =>
        onChange({ id: "lee", name: "Lee", email: "lee@x.test", active: true })
      }
    >
      Pick Lee
    </button>
  ),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { CompanySynthsPage } from "@/components/workspace/instances/company-synths";
import { InstanceApiError } from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { CompanySynths } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths.company;
const id = (letter: string) => letter.repeat(32);
function answer(
  overrides: Partial<CompanySynths["counts"]> = {},
): CompanySynths {
  return {
    ownerless: [
      {
        id: id("a"),
        name: "Nova",
        status: "active",
        shared_count: 2,
        previous_owner_id: "kim",
        ownerless_since: "2026-11-02T10:00:00Z",
        ownerless_reason: "account-off",
      },
      {
        id: id("b"),
        name: "Orion",
        status: "suspended",
        shared_count: 0,
        previous_owner_id: "kim",
        ownerless_since: "2026-11-03T10:00:00Z",
        ownerless_reason: "seat-released",
      },
    ],
    shared: [{ id: id("c"), name: "Vega", owner_id: "kim" }],
    counts: {
      allowed: 10,
      in_use: 7,
      ownerless: 2,
      per_user: 5,
      people: [
        { user_id: "lee", owned: 1, account_off: false },
        { user_id: "kim", owned: 3, account_off: true },
      ],
      ...overrides,
    },
  };
}
const region = (name: string) => within(screen.getByRole("region", { name }));
const dialog = () => within(screen.getByRole("dialog"));
async function show() {
  const view = renderSynth(<CompanySynthsPage />);
  await screen.findByRole("region", { name: copy.ownerless });
  return view;
}
beforeEach(() => {
  state.administrator = true;
  state.provider = null;
  rs.mocked(synths.getCompanySynths).mockReset().mockResolvedValue(answer());
  rs.mocked(synths.assignOwners).mockReset();
});
afterEach(cleanSynth);

test("anyone else who opens the address is told that only administrators can, and nothing is read", () => {
  state.administrator = false;
  renderSynth(<CompanySynthsPage />);
  expect(
    screen.getByText(enUS.synths.refusals["not-administrator"]),
  ).toBeDefined();
  expect(synths.getCompanySynths).not.toHaveBeenCalled();
});
const KEPT_EN =
  "Private synths of a person whose account is off come back when it is turned on, or are deleted with the account. ";
const KEPT_ZH =
  "账号已停用者的私有 Synth 会在账号重新启用后恢复；如果删除账号，它们也会一并删除。";
test.each([
  [
    "en-US",
    null,
    `${KEPT_EN}Your provider can also delete only these synths, which frees their places while the seat stays taken.`,
  ],
  [
    "en-US",
    "Acme",
    `${KEPT_EN}Acme can also delete only these synths, which frees their places while the seat stays taken.`,
  ],
  [
    "zh-CN",
    null,
    `${KEPT_ZH}你的服务提供方也可以只删除这些 Synth，这样会空出 Synth 名额，但席位仍被占用。`,
  ],
  [
    "zh-CN",
    "Acme",
    `${KEPT_ZH}Acme 也可以只删除这些 Synth，这样会空出 Synth 名额，但席位仍被占用。`,
  ],
] as const)(
  "leads to People for an account, and says what became of a deleted one (%s, %s)",
  async (locale, provider, note) => {
    state.provider = provider;
    const zh = locale === "zh-CN";
    const words = (zh ? zhCN : enUS).synths.company;
    // The first Chinese screen suspends while its words are loaded.
    await act(async () => {
      renderSynth(<CompanySynthsPage />, locale);
    });
    await screen.findByRole("region", { name: words.ownerless });
    screen.getByText(
      zh
        ? "有人离开时，请在“设置 > 人员”中停用其账号。"
        : "When someone leaves, turn their account off in Settings > People.",
    );
    screen.getByText(note);
    screen.getByText(zh ? "账号已删除" : "Account deleted");
  },
);
test("shows the total, and how many each person owns without naming a synth", async () => {
  await show();
  expect(screen.getByText(copy.total(7, 10))).toBeDefined();
  const people = region(copy.perPerson);
  const rows = people.getAllByRole("row").map((row) => row.textContent);
  expect(rows).toEqual([
    `${copy.person}${copy.owned}`,
    `Kim ${copy.accountOff}3`,
    "Lee1",
  ]);
  expect(people.getByText(copy.perPersonNote)).toBeDefined();
  expect(people.getByText(copy.accountOffNote(null))).toBeDefined();
  for (const name of ["Nova", "Orion", "Vega"])
    expect(people.queryByText(name)).toBeNull();
});
test("says when there are more synths than are allowed", async () => {
  rs.mocked(synths.getCompanySynths).mockResolvedValue(
    answer({ in_use: 12, people: [] }),
  );
  await show();
  expect(screen.getByText(copy.over(12, 10))).toBeDefined();
  expect(screen.queryByText(copy.accountOffNote(null))).toBeNull();
});
test("lists synths without an owner with their people, previous owner, time and reason", async () => {
  await show();
  const [nova, orion] = region(copy.ownerless)
    .getAllByRole("listitem")
    .map((row) => row.textContent);
  expect(nova).toContain(enUS.synths.card.sharedWith(2));
  expect(nova).toContain(copy.previous("Kim"));
  expect(nova).toContain(copy.since("Nov 2, 2026"));
  expect(nova).toContain(copy.reasonOff);
  expect(orion).toContain(copy.sharedWithNobody);
  expect(orion).toContain(copy.reasonLeft);
  expect(orion).toContain(enUS.synths.card.paused);
  expect(screen.queryByRole("link", { name: "Nova" })).toBeNull();
});
test("lists shared synths by name and owner and nothing else", async () => {
  await show();
  const [vega] = region(copy.sharedTitle).getAllByRole("listitem");
  expect(vega!.textContent).toBe(`Vega${enUS.synths.card.owner("Kim")}`);
  expect(within(vega!).queryByRole("link")).toBeNull();
});
test("selecting in one list clears the selection in the other", async () => {
  await show();
  fireEvent.click(screen.getByLabelText("Nova"));
  expect(screen.getByRole("button", { name: copy.assign })).toBeDefined();
  fireEvent.click(screen.getByLabelText("Vega"));
  expect(screen.queryByRole("button", { name: copy.assign })).toBeNull();
  expect(screen.getByLabelText<HTMLInputElement>("Nova").checked).toBe(false);
  expect(screen.getByRole("button", { name: copy.changeOwner })).toBeDefined();
});
test("assigning an owner says what the person gets and reports each synth in the order selected", async () => {
  await show();
  fireEvent.click(screen.getByLabelText("Orion"));
  fireEvent.click(screen.getByLabelText("Nova"));
  fireEvent.click(screen.getByRole("button", { name: copy.assign }));
  expect(dialog().getByText(copy.assignTitle(2))).toBeDefined();
  expect(dialog().getByText(copy.assignGets)).toBeDefined();
  expect(dialog().getByText(copy.assignPreviousKeeps)).toBeDefined();
  const pick = dialog().getByRole("button", { name: "Pick Lee" });
  expect(pick.getAttribute("data-self")).toBe("true");
  fireEvent.click(pick);
  rs.mocked(synths.assignOwners).mockResolvedValue({
    results: [
      { instance_id: id("b"), outcome: "done" },
      {
        instance_id: id("a"),
        outcome: "refused",
        reason: "lifecycle-pending",
      },
    ],
  });
  rs.mocked(synths.getCompanySynths).mockResolvedValue({
    ...answer({ ownerless: 1 }),
    ownerless: answer().ownerless.slice(0, 1),
  });
  fireEvent.click(dialog().getByRole("button", { name: copy.assign }));
  await dialog().findByText(copy.assigned("Orion", "Lee"));
  expect(
    dialog()
      .getAllByRole("listitem")
      .map((line) => line.textContent),
  ).toEqual([
    copy.assigned("Orion", "Lee"),
    `Nova: ${enUS.synths.refusals["lifecycle-pending"].administrator("Nova")}`,
  ]);
  expect(rs.mocked(synths.assignOwners).mock.calls[0]![0]).toMatchObject({
    instance_ids: [id("b"), id("a")],
    owner_id: "lee",
  });
  await waitFor(() => expect(synths.getCompanySynths).toHaveBeenCalledTimes(2));
  fireEvent.click(dialog().getAllByRole("button", { name: "Close" })[0]!);
  await waitFor(() => expect(screen.queryByLabelText("Orion")).toBeNull());
});
test("says nothing about a previous owner whose seat was released", async () => {
  await show();
  fireEvent.click(screen.getByLabelText("Orion"));
  fireEvent.click(screen.getByRole("button", { name: copy.assign }));
  expect(dialog().queryByText(copy.assignPreviousKeeps)).toBeNull();
});
test("changing an owner says that the current owners keep access", async () => {
  await show();
  fireEvent.click(screen.getByLabelText("Vega"));
  fireEvent.click(screen.getByRole("button", { name: copy.changeOwner }));
  expect(dialog().getByText(copy.changeTitle(1))).toBeDefined();
  fireEvent.click(dialog().getByRole("button", { name: "Pick Lee" }));
  expect(dialog().getByText(copy.changeBody("Lee"))).toBeDefined();
  expect(copy.changeBody("Lee")).toContain("keep access");
  expect(dialog().queryByText(copy.assignGets)).toBeNull();
  rs.mocked(synths.assignOwners).mockRejectedValueOnce(new TypeError("lost"));
  fireEvent.click(dialog().getByRole("button", { name: copy.changeOwner }));
  const retry = await dialog().findByRole("button", { name: "Try again" });
  rs.mocked(synths.assignOwners).mockResolvedValue({
    results: [
      { instance_id: id("c"), outcome: "refused", reason: "same-owner" },
    ],
  });
  fireEvent.click(retry);
  await dialog().findByText(
    `Vega: ${enUS.synths.refusals["same-owner"]("Lee", "Vega")}`,
  );
  const calls = rs.mocked(synths.assignOwners).mock.calls;
  expect(calls[1]![0]).toEqual(calls[0]![0]);
});
test("says so when every synth has an owner and none is shared", async () => {
  rs.mocked(synths.getCompanySynths).mockResolvedValue({
    ownerless: [],
    shared: [],
    counts: { ...answer().counts, ownerless: 0 },
  });
  await show();
  expect(screen.getByText(copy.none)).toBeDefined();
  expect(screen.getByText(copy.sharedNone)).toBeDefined();
});
test("loads further synths without an owner, and a lost role reads as such", async () => {
  rs.mocked(synths.getCompanySynths).mockResolvedValue(
    answer({ ownerless: 130 }),
  );
  const view = await show();
  fireEvent.click(
    screen.getByRole("button", { name: enUS.agentInstances.more }),
  );
  await waitFor(() =>
    expect(synths.getCompanySynths).toHaveBeenLastCalledWith(
      100,
      expect.any(AbortSignal),
    ),
  );
  view.unmount();
  rs.mocked(synths.getCompanySynths).mockRejectedValue(
    new InstanceApiError(403, "private", "not-administrator"),
  );
  renderSynth(<CompanySynthsPage />);
  await screen.findByText(enUS.synths.refusals["not-administrator"]);
});
