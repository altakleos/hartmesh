import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  push: rs.fn(),
  replace: rs.fn(),
  instance: "a".repeat(32),
  permissions: ["agents:read", "agents:write"],
  feature: {} as Record<string, unknown>,
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push, replace: state.replace }),
  usePathname: () => "/workspace/synths/copy",
  useSearchParams: () => new URLSearchParams({ instance: state.instance }),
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
      system_role: "user",
      permissions: state.permissions,
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.feature,
  useStorage: () => null,
  useDocumentTitle: () => undefined,
  useBranding: () => ({ providerName: "Acme", supportURL: null }),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  createInstanceConversation: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { CopySynthPage } from "@/components/workspace/instances/copy-synth";
import { ADDED_SENTENCE } from "@/core/agent-instances/added-sentence";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { readCreation } from "@/core/agent-instances/unfinished";
import { enUS } from "@/core/i18n/locales/en-US";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

import { synthDetail, synthView, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const start = synthStartEn;
const copy = start.copy;
const refusals = enUS.synths.refusals;
const BRIEF = "Sort the seed lists.";
const SENTENCE = ADDED_SENTENCE["en-US"];
const SOURCE = `/workspace/instances?instance=${SYNTH_ID}`;

function source(overrides: Partial<SynthDetail> = {}, brief = BRIEF) {
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ name: "Nova", sharing: "private", ...overrides }),
  );
  rs.mocked(synths.getSynthDefinition).mockResolvedValue({
    revision: "revision-1",
    brief,
    settings: { description: "private words", skills: ["search"] },
  });
}
/** Opens the address; the page may lead elsewhere. */
async function visit(locale: "en-US" | "zh-CN" = "en-US") {
  await act(async () => {
    renderSynth(<CopySynthPage />, locale);
  });
}
/** Opens the page and waits for its form. */
async function show(locale?: "zh-CN") {
  await visit(locale);
  await screen.findByRole("heading", { level: 1 });
}
const name = () =>
  screen.getByRole<HTMLInputElement>("textbox", { name: "Name" });
const brief = () =>
  screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: start.instructions,
  });
const submit = () => screen.getByRole("button", { name: "Create synth" });
const sent = () => rs.mocked(synths.createSynth).mock.calls;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  state.push.mockReset();
  state.replace.mockReset();
  state.instance = SYNTH_ID;
  state.permissions = ["agents:read", "agents:write"];
  state.feature = {
    known: true,
    enabled: true,
    start: true,
    execution: "ready",
    reason: null,
    synths: { allowed: 10, mine: 1, inUse: 1, perUser: 5 },
  };
  rs.mocked(synths.getSynth).mockReset();
  rs.mocked(synths.getSynthDefinition).mockReset();
  source();
  rs.mocked(synths.createSynth).mockReset().mockResolvedValue(synthView());
  rs.mocked(api.createInstanceConversation)
    .mockReset()
    .mockResolvedValue({ thread_id: "thread" });
});
afterEach(cleanSynth);

test("sends the name, the instructions as shown and where they come from, and nothing else", async () => {
  await show();
  expect(
    screen.getByRole("heading", { name: copy.title("Nova"), level: 1 }),
  ).toBe(document.activeElement);
  expect(screen.getByText(copy.who)).toBeDefined();
  expect(screen.getByText(copy.what("Nova"))).toBeDefined();
  expect(screen.queryByRole("radio")).toBeNull();
  expect(name().value).toBe("Nova (shared)");
  expect(brief().value).toBe(`${SENTENCE}\n\n${BRIEF}`);
  fireEvent.click(submit());
  await waitFor(() =>
    expect(state.replace).toHaveBeenCalledWith(
      "/workspace/chats/thread?welcome=1",
    ),
  );
  expect(sent()).toHaveLength(1);
  expect(sent()[0]![0]).toEqual({
    creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    name: "Nova (shared)",
    sharing: "shared",
    brief: `${SENTENCE}\n\n${BRIEF}`,
    copy_of: SYNTH_ID,
  });
  expect(readCreation("owner-1")).toBeNull();
});

test("sends what the person changed, without the sentence they took out", async () => {
  await show();
  fireEvent.click(screen.getByRole("button", { name: start.sentence.takeOut }));
  expect(brief().value).toBe(BRIEF);
  fireEvent.change(brief(), { target: { value: "Sort them by year." } });
  fireEvent.change(name(), { target: { value: "  Seeds  " } });
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]![0]).toMatchObject({
    name: "Seeds",
    brief: "Sort them by year.",
  });
});

test("Create keeps the changes, and after a reload sends the same creation again", async () => {
  await show();
  fireEvent.change(name(), { target: { value: "Seeds" } });
  rs.mocked(synths.createSynth).mockReturnValueOnce(new Promise(() => null));
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(1));
  cleanSynth();
  await show();
  expect(name().value).toBe("Seeds");
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]![0]).toEqual(sent()[0]![0]);
  await waitFor(() => expect(sessionStorage.length).toBe(0));
});

test("changed instructions stay, also when those they were made from change", async () => {
  await show();
  fireEvent.change(brief(), { target: { value: "Sort them by year." } });
  for (const read of ["Sort the bulb lists.", "Sort the pod lists."]) {
    cleanSynth();
    source({}, read);
    await show();
    expect(brief().value).toBe("Sort them by year.");
  }
});

test("instructions nobody changed give way to the source's new ones", async () => {
  await show();
  fireEvent.change(name(), { target: { value: "Seeds" } });
  cleanSynth();
  source({}, "Sort the bulb lists.");
  await show();
  expect(name().value).toBe("Seeds");
  expect(brief().value).toBe(`${SENTENCE}\n\nSort the bulb lists.`);
});

test("adds no second sentence to instructions that begin with one", async () => {
  source({}, `${ADDED_SENTENCE["zh-CN"]}\n\n${BRIEF}`);
  await show();
  expect(brief().value).toBe(`${ADDED_SENTENCE["zh-CN"]}\n\n${BRIEF}`);
});

test("speaks and adds in the language of the screen", async () => {
  await show("zh-CN");
  await screen.findByRole("heading", { name: "Nova 的共享副本" });
  expect(screen.getByLabelText<HTMLInputElement>("名称").value).toBe(
    "Nova（共享）",
  );
  expect(
    screen.getByLabelText<HTMLTextAreaElement>(synthStartZh.instructions).value,
  ).toBe(`${ADDED_SENTENCE["zh-CN"]}\n\n${BRIEF}`);
});

test("an unanswered request is sent again unchanged and can be finished later", async () => {
  rs.mocked(synths.createSynth).mockRejectedValueOnce(new TypeError("lost"));
  await show();
  fireEvent.click(submit());
  await screen.findByText(enUS.synths.create.lost("Nova (shared)"));
  expect(readCreation("owner-1")).toEqual(sent()[0]![0]);
  expect(name().disabled).toBe(true);
  expect(brief().disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(state.replace).toHaveBeenCalledOnce());
  expect(sent()[1]![0]).toEqual(sent()[0]![0]);
});

test("a place lost meanwhile leaves everything typed, and the button for the next try", async () => {
  rs.mocked(synths.createSynth).mockRejectedValueOnce(
    new api.InstanceApiError(
      409,
      "DIAGNOSTIC",
      "synth-owner-limit",
      undefined,
      {
        mine: 5,
        per_user: 5,
      },
    ),
  );
  await show();
  fireEvent.change(brief(), { target: { value: "My words." } });
  fireEvent.click(submit());
  const notice = await screen.findByRole("alert");
  expect(notice.textContent).toBe(
    [
      "Nova (shared) was not created.",
      refusals["synth-owner-limit"].self(5, 5),
      start.keptOpen,
    ].join(" "),
  );
  expect(document.activeElement).toBe(notice);
  expect(brief().value).toBe("My words.");
  expect(brief().disabled).toBe(false);
  fireEvent.click(submit());
  await waitFor(() => expect(state.replace).toHaveBeenCalledOnce());
  expect(sent()[1]![0].brief).toBe("My words.");
});

test.each([
  [409, "lifecycle-pending", refusals["lifecycle-pending"].owner("Nova")],
  [409, "not-private", copy.onlyPrivate],
  [403, "not-owner", refusals.unavailable],
  [404, undefined, refusals.unavailable],
  [409, undefined, enUS.synths.create.failed("Nova (shared)")],
])(
  "a refusal with %s %s is told in words",
  async (status, reason, sentence) => {
    rs.mocked(synths.createSynth).mockRejectedValue(
      new api.InstanceApiError(status, "DIAGNOSTIC", reason),
    );
    await show();
    fireEvent.click(submit());
    expect((await screen.findByRole("alert")).textContent).toBe(sentence);
    expect(submit()).toBeDefined();
    expect(document.body.textContent).not.toContain("DIAGNOSTIC");
  },
);

test("a missing name is told at its field", async () => {
  await show();
  fireEvent.change(name(), { target: { value: " " } });
  fireEvent.click(submit());
  expect(document.activeElement).toBe(name());
  expect(screen.getByText(enUS.synths.create.nameRequired)).toBeDefined();
  expect(sent()).toHaveLength(0);
});

test("leaving asks only when something was changed", async () => {
  await show();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(state.push).toHaveBeenCalledWith(SOURCE);
  state.push.mockReset();
  fireEvent.change(name(), { target: { value: "Seeds" } });
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(state.push).not.toHaveBeenCalled();
  expect(
    screen.getByRole("dialog", { name: enUS.synths.create.leaveTitle }),
  ).toBeDefined();
  fireEvent.click(
    screen.getByRole("button", { name: enUS.synths.create.leave }),
  );
  expect(state.push).toHaveBeenCalledWith(SOURCE);
});

test.each([
  ["the release does not offer it", () => delete state.feature.start],
  [
    "the person may create nothing",
    () => (state.permissions = ["agents:read"]),
  ],
  ["the address names no synth", () => (state.instance = "nonsense")],
])("leads to the list and reads nothing when %s", async (_case, arrange) => {
  arrange();
  await visit();
  expect(state.replace).toHaveBeenCalledWith("/workspace/synths");
  expect(synths.getSynth).not.toHaveBeenCalled();
  expect(document.body.textContent).toBe("");
});

test.each([
  ["shared", { sharing: "shared" }],
  ["somebody else's", { access: "shared" }],
  ["not finished", { status: "provisioning" }],
  ["deleted", { status: "deleted" }],
] as const)(
  "leads to the synth's own page when it is %s",
  async (_case, overrides) => {
    source(overrides);
    await visit();
    await waitFor(() => expect(state.replace).toHaveBeenCalledWith(SOURCE));
    expect(synths.getSynthDefinition).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
  },
);

test("says that it could not be read, and reads again", async () => {
  rs.mocked(synths.getSynthDefinition).mockRejectedValueOnce(
    new TypeError("lost"),
  );
  await visit();
  await screen.findByText(enUS.agentInstances.operationError);
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(name().value).toBe("Nova (shared)"));
});
