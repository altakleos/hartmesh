import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  push: rs.fn(),
  replace: rs.fn(),
  role: "user",
  permissions: ["agents:read", "agents:write"],
  feature: {} as Record<string, unknown>,
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push, replace: state.replace }),
  usePathname: () => "/workspace/synths/new",
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: React.ReactNode }) => children,
  WorkspaceHeader: ({ backLink }: { backLink: React.ReactNode }) => (
    <header>{backLink}</header>
  ),
  WorkspaceBody: ({ children }: { children: React.ReactNode }) => (
    <main>{children}</main>
  ),
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      system_role: state.role,
      permissions: state.permissions,
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.feature,
  useStorage: () => null,
  useDocumentTitle: () => undefined,
  useBranding: () => ({
    providerName: "Acme",
    supportURL: "https://help.example.test/",
  }),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  listInstanceRoles: rs.fn(),
  createInstanceConversation: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { CreateSynthPage } from "@/components/workspace/instances/create-agent";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import { readCreation } from "@/core/agent-instances/unfinished";
import { enUS } from "@/core/i18n/locales/en-US";
import { zhCN } from "@/core/i18n/locales/zh-CN";

import { synthView, SYNTH_ID } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths.create;
const roles = enUS.agentInstances.create;
const ROLE = {
  id: "research",
  name: "Researcher",
  description: "Reads reports",
  soul: "Read every report.",
  skills: ["search"],
  work_policy: null,
};
function show(locale: "en-US" | "zh-CN" = "en-US") {
  return renderSynth(<CreateSynthPage />, locale);
}
const name = () => screen.getByLabelText<HTMLInputElement>(copy.name);
const brief = () => screen.getByLabelText<HTMLTextAreaElement>(copy.brief);
const choose = (sharing: "private" | "shared") =>
  fireEvent.click(
    screen.getByRole("radio", {
      name: new RegExp(`^${copy.sharing[sharing].label}`),
    }),
  );
const submit = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: copy.submit });
const write = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });
const role = async () => {
  fireEvent.click(
    await screen.findByRole("button", {
      name: /^(Start from an example|Example:)/,
    }),
  );
  fireEvent.click(await screen.findByRole("button", { name: /^Researcher/ }));
};
beforeEach(() => {
  localStorage.clear();
  state.push.mockReset();
  state.replace.mockReset();
  state.role = "user";
  state.permissions = ["agents:read", "agents:write"];
  state.feature = {
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
    synths: { allowed: 10, mine: 0, inUse: 0, perUser: 5 },
  };
  rs.mocked(api.listInstanceRoles)
    .mockReset()
    .mockResolvedValue({ roles: [ROLE] });
  rs.mocked(synths.createSynth).mockReset().mockResolvedValue(synthView());
  rs.mocked(api.createInstanceConversation)
    .mockReset()
    .mockResolvedValue({ thread_id: "thread" });
});
afterEach(cleanSynth);

test("creates in one step, with a name, a choice nobody made for the person, and a brief", async () => {
  show();
  for (const radio of screen.getAllByRole<HTMLInputElement>("radio"))
    expect(radio.checked).toBe(false);
  const permanent = screen.getByText(copy.sharing.permanent);
  const privateOption = screen.getByRole("radio", {
    name: copy.sharing.private.label,
  });
  expect(
    permanent.compareDocumentPosition(privateOption) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.getByText(copy.sharing.private.help)).toBeDefined();
  expect(screen.getByText(copy.sharing.shared.help)).toBeDefined();
  write(name(), "Nova");
  expect(document.body.textContent).not.toContain("Nova");
  expect(copy.sharing.shared.help).toMatch(/It can never be made private\.$/);
  expect(submit().disabled).toBe(false);
  fireEvent.click(submit());
  expect(screen.getByText(copy.sharingRequired)).toBeDefined();
  expect(synths.createSynth).not.toHaveBeenCalled();
  choose("private");
  expect(submit().disabled).toBe(false);
  write(brief(), "Keep the calendar.");
  fireEvent.click(submit());
  await waitFor(() =>
    expect(state.replace).toHaveBeenCalledWith(
      "/workspace/chats/thread?welcome=1",
    ),
  );
  expect(rs.mocked(synths.createSynth).mock.calls[0]![0]).toEqual({
    creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    name: "Nova",
    sharing: "private",
    brief: "Keep the calendar.",
  });
  expect(readCreation("owner-1")).toBeNull();
  expect(document.body.textContent).not.toMatch(
    /Step \d|supervisor|custom agent|AI assistant|AI employee|connection/i,
  );
});
test("sends an empty brief as it is", async () => {
  show();
  write(name(), "Nova");
  choose("private");
  fireEvent.click(submit());
  await waitFor(() => expect(synths.createSynth).toHaveBeenCalledOnce());
  expect(rs.mocked(synths.createSynth).mock.calls[0]![0].brief).toBe("");
});
test("choosing colleagues puts the suggested sentence into an empty brief, with its help only then", () => {
  show();
  expect(screen.queryByText(copy.briefSuggestionHelp)).toBeNull();
  choose("shared");
  expect(brief().value).toBe(copy.briefSuggestion);
  expect(screen.getByText(copy.briefSuggestionHelp)).toBeDefined();
  choose("private");
  expect(brief().value).toBe("");
  expect(screen.queryByText(copy.briefSuggestionHelp)).toBeNull();
});
test("the sentence is in the language of the screen", async () => {
  await act(async () => {
    show("zh-CN");
  });
  fireEvent.click(
    screen.getByRole("radio", {
      name: new RegExp(`^${zhCN.synths.create.sharing.shared.label}`),
    }),
  );
  expect(
    screen.getByLabelText<HTMLTextAreaElement>(zhCN.synths.create.brief).value,
  ).toBe(zhCN.synths.create.briefSuggestion);
});
test("the sentence goes before a role's text, whichever is chosen first", async () => {
  const both = `${copy.briefSuggestion}\n\n${ROLE.soul}`;
  const view = show();
  await role();
  expect(brief().value).toBe(ROLE.soul);
  expect(name().value).toBe("Researcher");
  choose("shared");
  expect(brief().value).toBe(both);
  choose("private");
  expect(brief().value).toBe(ROLE.soul);
  view.unmount();
  show();
  choose("shared");
  await role();
  expect(brief().value).toBe(both);
});
test("a brief the person changed is left alone by the choice", () => {
  show();
  choose("shared");
  write(brief(), `${copy.briefSuggestion} And be brief.`);
  choose("private");
  expect(brief().value).toBe(`${copy.briefSuggestion} And be brief.`);
  write(brief(), "My own words.");
  choose("shared");
  expect(brief().value).toBe("My own words.");
});
test("a role never silently replaces a brief the person wrote", async () => {
  show();
  write(brief(), "My own words.");
  await role();
  const dialog = () =>
    within(
      screen
        .getByText(roles.replaceBrief)
        .closest<HTMLElement>("[role=dialog]")!,
    );
  fireEvent.click(dialog().getByRole("button", { name: roles.keepBrief }));
  expect(brief().value).toBe("My own words.");
  await role();
  fireEvent.click(dialog().getByRole("button", { name: roles.useRoleBrief }));
  expect(brief().value).toBe(ROLE.soul);
});
test("sends a role's settings with the brief", async () => {
  show();
  await role();
  choose("private");
  fireEvent.click(submit());
  await waitFor(() => expect(synths.createSynth).toHaveBeenCalledOnce());
  expect(rs.mocked(synths.createSynth).mock.calls[0]![0].settings).toEqual({
    description: ROLE.description,
    skills: ROLE.skills,
  });
});
test("a name or brief that is too long cannot be sent", () => {
  show();
  choose("private");
  write(name(), "x".repeat(129));
  expect(screen.getByText(roles.nameInvalid)).toBeDefined();
  expect(submit().disabled).toBe(false);
  fireEvent.click(submit());
  expect(synths.createSynth).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(name());
  write(name(), "Nova");
  write(brief(), "x".repeat(65_537));
  expect(screen.getByText(roles.briefTooLong)).toBeDefined();
  expect(submit().disabled).toBe(false);
  fireEvent.click(submit());
  expect(synths.createSynth).not.toHaveBeenCalled();
  expect(document.activeElement).toBe(brief());
});
test("an unanswered creation is repeated exactly and kept for finishing later", async () => {
  rs.mocked(synths.createSynth).mockRejectedValueOnce(
    new TypeError("private transport"),
  );
  show();
  write(name(), "Nova");
  choose("shared");
  fireEvent.click(submit());
  await screen.findByText(copy.lost("Nova"));
  expect(readCreation("owner-1")?.name).toBe("Nova");
  expect(name().disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(state.replace).toHaveBeenCalledOnce());
  const calls = rs.mocked(synths.createSynth).mock.calls;
  expect(calls[1]![0]).toEqual(calls[0]![0]);
  expect(document.body.textContent).not.toContain("private transport");
});
test("a created synth whose first conversation fails opens its own page", async () => {
  rs.mocked(api.createInstanceConversation).mockRejectedValue(
    new TypeError("lost"),
  );
  show();
  write(name(), "Nova");
  choose("private");
  fireEvent.click(submit());
  await waitFor(() =>
    expect(state.replace).toHaveBeenCalledWith(
      `/workspace/instances?instance=${SYNTH_ID}&added=1`,
    ),
  );
  expect(state.push).not.toHaveBeenCalled();
});
test.each([
  [
    "synth-owner-limit",
    { mine: 5, per_user: 5 },
    [enUS.synths.refusals["synth-owner-limit"].self(5, 5)],
  ],
  [
    "synth-limit",
    { allowed: 10, in_use: 10, mine: 0, administrator: false },
    [enUS.synths.refusals["synth-limit"].notOwner(10)],
  ],
  [
    "synth-limit",
    { allowed: 10, in_use: 10, mine: 2, administrator: true },
    [
      enUS.synths.refusals["synth-limit"].owner(10),
      enUS.synths.refusals["synth-limit"].administrator("Acme"),
    ],
  ],
  ["synth-none-free", {}, [enUS.synths.list.noStorageMember]],
] as const)(
  "a creation refused with %s says what this reader can do",
  async (reason, extra, sentences) => {
    if ("administrator" in extra && extra.administrator) state.role = "admin";
    rs.mocked(synths.createSynth).mockRejectedValue(
      new api.InstanceApiError(409, "DIAGNOSTIC", reason, undefined, extra),
    );
    const view = show();
    write(name(), "Nova");
    choose("private");
    fireEvent.click(submit());
    for (const sentence of sentences) await screen.findByText(sentence);
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(readCreation("owner-1")).toBeNull();
    expect(
      typeof view.client.getQueryData(["synth-creation-pause", "owner-1"]) ===
        "number",
    ).toBe(reason === "synth-none-free");
    expect(screen.getByText(copy.refused("Nova"))).toBeDefined();
    expect(screen.getByText(copy.kept)).toBeDefined();
    expect(document.activeElement).toBe(screen.getByRole("alert"));
    expect(document.body.textContent).not.toContain("DIAGNOSTIC");
  },
);

test("an ordinary creation error permits editing and submits a new attempt", async () => {
  rs.mocked(synths.createSynth).mockRejectedValueOnce(
    new api.InstanceApiError(500, "private detail", "unknown"),
  );
  show();
  write(name(), "Nova");
  choose("private");
  fireEvent.click(submit());
  await screen.findByText(copy.failed("Nova"));
  expect(name().disabled).toBe(false);
  expect(brief().disabled).toBe(false);
  write(name(), "Updated");
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(state.replace).toHaveBeenCalledOnce());
  const calls = rs.mocked(synths.createSynth).mock.calls;
  expect(calls[1]![0].name).toBe("Updated");
  expect(calls[1]![0].creation_id).not.toBe(calls[0]![0].creation_id);
  expect(document.body.textContent).not.toContain("private detail");
});

test("an empty submit describes every missing field and focuses the name", async () => {
  show();
  expect(
    screen.getByRole("heading", { name: enUS.synths.list.new, level: 1 }),
  ).toBe(document.activeElement);
  fireEvent.click(submit());
  expect(name().getAttribute("aria-invalid")).toBe("true");
  expect(document.activeElement).toBe(name());
  const first = screen.getByRole("radio", { name: copy.sharing.private.label });
  expect(
    screen
      .getByRole("group", { name: copy.sharing.label })
      .getAttribute("aria-invalid"),
  ).toBe("true");
  expect(screen.getByText(copy.nameRequired)).toBeDefined();
  expect(screen.getByText(copy.sharingRequired)).toBeDefined();
  expect(
    screen
      .getByRole("group", { name: copy.sharing.label })
      .getAttribute("aria-describedby"),
  ).toContain("-permanent");
  write(name(), "Nova");
  expect(screen.queryByText(copy.nameRequired)).toBeNull();
  fireEvent.click(submit());
  expect(document.activeElement).toBe(first);
  expect(synths.createSynth).not.toHaveBeenCalled();
});

test("a read-only account goes directly to the list and gets no editable form", async () => {
  state.permissions = ["agents:read"];
  show();
  await waitFor(() =>
    expect(state.replace).toHaveBeenCalledWith("/workspace/synths"),
  );
  expect(
    screen.queryByRole("heading", { name: enUS.synths.list.new }),
  ).toBeNull();
  expect(synths.createSynth).not.toHaveBeenCalled();
});
