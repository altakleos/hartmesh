import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { useSyncExternalStore } from "react";

const state = rs.hoisted(() => {
  const told = new Set<() => void>();
  const visited = ["/workspace/synths/new"];
  const change = (alter: () => void) => {
    alter();
    told.forEach((tell) => tell());
  };
  return {
    visited,
    told,
    router: {
      push: rs.fn((to: string) => change(() => visited.push(to))),
      replace: rs.fn((to: string) => change(() => visited.splice(-1, 1, to))),
      back: rs.fn(() => change(() => visited.pop())),
    },
    role: "user",
    feature: {} as Record<string, unknown>,
  };
});
const address = () => state.visited.at(-1)!;
rs.mock("next/navigation", () => ({
  useRouter: () => state.router,
  usePathname: () => address().split("?")[0],
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore((tell) => {
        state.told.add(tell);
        return () => state.told.delete(tell);
      }, address).split("?")[1],
    ),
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
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.feature,
  useStorage: () => null,
  useDocumentTitle: () => undefined,
  useBranding: () => ({ providerName: "Acme", supportURL: null }),
}));
rs.mock("@/core/connections/hooks", () => ({
  useConnections: () => ({ isError: false, data: { services: [] } }),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof api>("@/core/agent-instances/api"),
  createInstanceConversation: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { CreateSynthPage } from "@/components/workspace/instances/create-agent";
import { ADDED_SENTENCE } from "@/core/agent-instances/added-sentence";
import * as api from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import type { SynthJob } from "@/core/agent-instances/synths";
import { readCreation } from "@/core/agent-instances/unfinished";
import { enUS } from "@/core/i18n/locales/en-US";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const start = synthStartEn;
const create = enUS.synths.create;
const FIRST = "/workspace/synths/new";
const SENTENCE = ADDED_SENTENCE["en-US"];
const digest = (letter: string) => letter.repeat(64);

const seeds: SynthJob = {
  id: "sort-seeds",
  digest: digest("a"),
  icon: "checklist",
  title: { en: "Sort seed lists", zh: "整理种子清单" },
  text: { en: "Puts every list in order", zh: "把每份清单排好" },
  name: { en: "Seed keeper", zh: "种子管家" },
  instructions: { en: "Sort by year.", zh: "按年份排序。" },
  needs: [{ file: { en: "A map", zh: "一张地图" }, for: "message" }],
  first: null,
};
const maps: SynthJob = {
  ...seeds,
  id: "read-maps",
  digest: digest("b"),
  icon: null,
  title: { en: "Read old maps", zh: "阅读旧地图" },
  name: { en: "Map reader", zh: "地图读者" },
  instructions: { en: "Name every river.", zh: "写出每条河。" },
  needs: [],
};

async function show(locale: "en-US" | "zh-CN" = "en-US") {
  await act(async () => {
    renderSynth(<CreateSynthPage />, locale);
  });
  await screen.findByRole("heading", { level: 1 });
}
const row = (title: string) =>
  screen.findByRole("button", { name: RegExp(title) });
const press = async (title: string) => fireEvent.click(await row(title));
const name = () =>
  screen.getByRole<HTMLInputElement>("textbox", { name: "Name" });
const brief = () =>
  screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: start.instructions,
  });
const type = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });
const only = () =>
  screen.getByRole<HTMLInputElement>("radio", { name: "Only me" });
const shared = () => screen.getByRole("radio", { name: "Me and colleagues" });
const submit = () => screen.getByRole("button", { name: create.submit });
const sent = () =>
  rs.mocked(synths.createSynth).mock.calls.map(([body]) => body);
const refuse = (reason: string, extra: Record<string, unknown> = {}) =>
  rs
    .mocked(synths.createSynth)
    .mockRejectedValueOnce(
      new api.InstanceApiError(409, "private", reason, undefined, extra),
    );

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  state.visited.splice(0, Infinity, FIRST);
  state.role = "user";
  Object.values(state.router).forEach((spy) => spy.mockClear());
  state.feature = {
    known: true,
    enabled: true,
    start: true,
    execution: "ready",
    reason: null,
    synths: { allowed: 10, mine: 1, inUse: 1, perUser: 5 },
  };
  rs.mocked(synths.listSynthJobs)
    .mockReset()
    .mockResolvedValue({ jobs: [seeds, maps] });
  rs.mocked(synths.createSynth).mockReset().mockResolvedValue(synthView());
  rs.mocked(api.createInstanceConversation)
    .mockReset()
    .mockResolvedValue({ thread_id: "thread" });
});
afterEach(cleanSynth);

test("a job is chosen, read and created, for one person alone", async () => {
  await show();
  expect(document.activeElement?.textContent).toBe("New synth");
  expect(screen.getByText(enUS.synths.begin.introduction)).toBeDefined();
  expect(screen.getByRole("heading", { name: start.jobs })).toBeDefined();
  expect(screen.queryByRole("textbox")).toBeNull();
  await press("Sort seed lists");
  expect(address()).toBe(`${FIRST}?step=instructions`);
  expect(document.activeElement?.textContent).toBe("New synth");
  expect(screen.getByText("Sort seed lists")).toBeDefined();
  expect(brief().value).toBe("Sort by year.");
  expect(name().value).toBe("Seed keeper");
  expect(only().checked).toBe(true);
  expect(screen.getByText(/works best with: a map\./)).toBeDefined();
  fireEvent.click(submit());
  await waitFor(() =>
    expect(state.router.replace).toHaveBeenCalledWith(
      "/workspace/chats/thread?welcome=1",
    ),
  );
  expect(sent()).toEqual([
    {
      creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
      name: "Seed keeper",
      sharing: "private",
      brief: "Sort by year.",
      job: { id: "sort-seeds", digest: digest("a") },
    },
  ]);
});

test("says everything in Chinese", async () => {
  await show("zh-CN");
  await press("整理种子清单");
  expect(
    screen.getByRole<HTMLTextAreaElement>("textbox", {
      name: synthStartZh.instructions,
    }).value,
  ).toBe("按年份排序。");
  expect(screen.getByDisplayValue("种子管家")).toBeDefined();
  expect(document.body.textContent).toContain("这项工作最好配合：一张地图。");
});

test("back and forth keeps everything, and the same job changes nothing", async () => {
  await show();
  await press("Sort seed lists");
  type(name(), "Nova");
  type(brief(), "Own words.");
  fireEvent.click(shared());
  fireEvent.click(screen.getByRole("button", { name: start.change }));
  expect(address()).toBe(FIRST);
  await press("Sort seed lists");
  expect(name().value).toBe("Nova");
  expect(brief().value).toBe(`${SENTENCE}\n\nOwn words.`);
  fireEvent.click(screen.getByRole("link", { name: start.purpose }));
  expect(address()).toBe(FIRST);
  await press(start.byHand);
  expect(screen.getByText(start.ownInstructions)).toBeDefined();
  expect(screen.getByText(start.inOwnWords)).toBeDefined();
  expect(name().value).toBe("Nova");
  expect(brief().value).toBe(`${SENTENCE}\n\nOwn words.`);
  expect(screen.queryByText(/works best with/)).toBeNull();
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).not.toHaveProperty("job");
});

test("another job asks before it replaces changed instructions", async () => {
  await show();
  await press("Sort seed lists");
  type(brief(), "Own words.");
  for (const [answer, words, title] of [
    [start.replace.keep, "Own words.", "Sort seed lists"],
    [start.replace.replace, "Name every river.", "Read old maps"],
  ] as const) {
    fireEvent.click(screen.getByRole("button", { name: start.change }));
    await press("Read old maps");
    const question = within(screen.getByRole("dialog"));
    expect(question.getByText(start.replace.title)).toBeDefined();
    expect(address()).toBe(FIRST);
    fireEvent.click(question.getByRole("button", { name: answer }));
    expect(address()).toBe(`${FIRST}?step=instructions`);
    expect(brief().value).toBe(words);
    expect(screen.getByText(title)).toBeDefined();
  }
  expect(name().value).toBe("Map reader");
});

test("the sentence for colleagues comes with the choice and goes with it", async () => {
  await show();
  await press("Sort seed lists");
  expect(screen.getByText(start.who.administrator)).toBeDefined();
  expect(
    screen.queryByRole("button", { name: start.sentence.takeOut }),
  ).toBeNull();
  fireEvent.click(shared());
  expect(brief().value).toBe(`${SENTENCE}\n\nSort by year.`);
  fireEvent.click(screen.getByRole("button", { name: start.sentence.takeOut }));
  expect(brief().value).toBe("Sort by year.");
  fireEvent.click(screen.getByRole("button", { name: start.sentence.add }));
  fireEvent.click(only());
  expect(brief().value).toBe("Sort by year.");
  expect(screen.queryByText(start.sentence.added)).toBeNull();
});

test("an administrator is not told about administrators", async () => {
  state.role = "admin";
  await show();
  await press("Sort seed lists");
  expect(screen.getByText(start.who.shared)).toBeDefined();
  expect(screen.queryByText(start.who.administrator)).toBeNull();
});

test("a missing name is said at its field, and empty instructions are not", async () => {
  await show();
  await press(start.byHand);
  expect(screen.queryByText(create.nameRequired)).toBeNull();
  fireEvent.click(submit());
  expect(document.activeElement).toBe(name());
  expect(screen.getByRole("alert").textContent).toBe(create.nameRequired);
  expect(sent()).toEqual([]);
  type(name(), " Nova ");
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).toMatchObject({ name: "Nova", brief: "" });
});

test("a refusal at the limit keeps the page, and the button works again", async () => {
  await show();
  await press("Sort seed lists");
  refuse("synth-limit", { allowed: 10, in_use: 10 });
  fireEvent.click(submit());
  const notice = await screen.findByRole("alert");
  expect(notice.textContent).toContain("Seed keeper was not created.");
  expect(notice.textContent).toContain(start.keptOpen);
  expect(brief().value).toBe("Sort by year.");
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]!.creation_id).not.toBe(sent()[0]!.creation_id);
});

test("a job that changed meanwhile is read again before anything is created", async () => {
  await show();
  await press("Sort seed lists");
  type(name(), "Nova");
  refuse("job-changed");
  rs.mocked(synths.listSynthJobs).mockResolvedValue({
    jobs: [
      {
        ...seeds,
        digest: digest("c"),
        instructions: { en: "Sort by colour.", zh: "按颜色排序。" },
      },
    ],
  });
  fireEvent.click(submit());
  await waitFor(() => expect(brief().value).toBe("Sort by colour."));
  expect(screen.getByRole("alert").textContent).toBe(start.jobChanged);
  expect(name().value).toBe("Nova");
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]!.job).toEqual({ id: "sort-seeds", digest: digest("c") });
});

test("a job that changed around a person's own words shows its new text, and can take their place", async () => {
  await show();
  await press("Sort seed lists");
  type(brief(), "Own words.");
  refuse("job-changed");
  rs.mocked(synths.listSynthJobs).mockResolvedValue({
    jobs: [
      {
        ...seeds,
        digest: digest("c"),
        instructions: { en: "Sort by colour.", zh: "按颜色排序。" },
      },
    ],
  });
  fireEvent.click(submit());
  const now = await screen.findByRole("region", { name: "Sort seed lists" });
  expect(now.textContent).toContain("Sort by colour.");
  expect(brief().value).toBe("Own words.");
  for (const [answer, words] of [
    [start.replace.keep, "Own words."],
    [start.replace.replace, "Sort by colour."],
  ] as const) {
    fireEvent.click(screen.getByRole("button", { name: start.change }));
    await press("Sort seed lists");
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: answer }),
    );
    expect(brief().value).toBe(words);
  }
  // What was read and taken is the job as it is now: nothing is asked again.
  fireEvent.click(screen.getByRole("button", { name: start.change }));
  await press("Sort seed lists");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(brief().value).toBe("Sort by colour.");
});

test.each([
  ["button", start.change],
  ["link", start.purpose],
])("pressed twice, the %s goes back one step only", async (role, name) => {
  await show();
  await press("Sort seed lists");
  type(brief(), "Own words.");
  // The page moves some time after the press, as in a browser.
  const move = state.router.back.getMockImplementation()!;
  state.router.back.mockImplementation(() => undefined);
  const control = screen.getByRole(role, { name });
  fireEvent.click(control);
  fireEvent.click(control);
  expect(state.router.back).toHaveBeenCalledTimes(1);
  state.router.back.mockImplementation(move);
  act(() => state.router.back());
  expect(address()).toBe(FIRST);
  await press("Sort seed lists");
  expect(brief().value).toBe("Own words.");
  fireEvent.click(screen.getByRole(role, { name }));
  expect(address()).toBe(FIRST);
});

test("a request without an answer is sent again as it was, and Back does not hide it", async () => {
  await show();
  await press("Sort seed lists");
  rs.mocked(synths.createSynth).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(submit());
  await screen.findByText(create.lost("Seed keeper"));
  expect(readCreation("owner-1")).toEqual(sent()[0]);
  expect(screen.queryByRole("button", { name: start.change })).toBeNull();
  act(() => state.router.back());
  expect(address()).toBe(`${FIRST}?step=instructions`);
  expect(brief().disabled).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: enUS.agentInstances.retry }),
  );
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]).toEqual(sent()[0]);
});

test("Create keeps the text, and after a reload sends the same creation again", async () => {
  await show();
  await press("Sort seed lists");
  type(name(), "Nova");
  rs.mocked(synths.createSynth).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(submit());
  await screen.findByText(create.lost("Nova"));
  // A reload: the page and what it knew in memory are gone.
  cleanSynth();
  await show();
  await screen.findByRole("textbox", { name: start.instructions });
  expect(name().value).toBe("Nova");
  fireEvent.click(submit());
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]).toEqual(sent()[0]);
  await waitFor(() => expect(sessionStorage.length).toBe(0));
});

test("without jobs the page begins with the instructions", async () => {
  rs.mocked(synths.listSynthJobs).mockResolvedValue({ jobs: [] });
  await show();
  await screen.findByRole("textbox", { name: start.instructions });
  expect(address()).toBe(FIRST);
  expect(screen.queryByText(start.purpose)).toBeNull();
  expect(
    screen.getByRole("link", { name: enUS.synths.list.title }),
  ).toBeDefined();
});

test("jobs that cannot be read leave the way of one's own words", async () => {
  rs.mocked(synths.listSynthJobs).mockRejectedValueOnce(new Error("private"));
  await show();
  const notice = await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: start.byHand })).toBeDefined();
  const again = within(notice).getByRole("button");
  let fail!: () => void;
  rs.mocked(synths.listSynthJobs).mockImplementationOnce(
    () => new Promise((_, reject) => (fail = () => reject(new Error("again")))),
  );
  again.focus();
  fireEvent.click(again);
  await waitFor(() => expect(again.getAttribute("aria-disabled")).toBe("true"));
  fireEvent.click(again);
  expect(synths.listSynthJobs).toHaveBeenCalledTimes(2);
  await act(async () => fail());
  await waitFor(() => expect(again.getAttribute("aria-disabled")).toBeNull());
  expect(document.activeElement).toBe(again);
  fireEvent.click(again);
  await row("Sort seed lists");
  // The button is gone with the notice, so the page's title takes the focus.
  expect(document.activeElement?.textContent).toBe("New synth");
});

test("the address of the second step alone leads to the first", async () => {
  state.visited.splice(0, Infinity, `${FIRST}?step=instructions`);
  await show();
  await row("Sort seed lists");
  expect(address()).toBe(FIRST);
});

test("leaving asks once something is chosen", async () => {
  await show();
  await press("Sort seed lists");
  fireEvent.click(screen.getByRole("button", { name: enUS.common.cancel }));
  expect(
    within(screen.getByRole("dialog")).getByText(create.leaveTitle),
  ).toBeDefined();
  expect(address()).toBe(`${FIRST}?step=instructions`);
});

test("keeps the page when the features are read again without an answer", async () => {
  await show();
  await press("Sort seed lists");
  type(name(), "Nova");
  state.feature = { ...state.feature, start: undefined, known: false };
  fireEvent.click(shared());
  expect(name().value).toBe("Nova");
  expect(brief().value).toContain("Sort by year.");
});
