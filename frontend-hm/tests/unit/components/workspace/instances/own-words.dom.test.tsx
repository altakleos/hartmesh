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
      system_role: "user",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    start: true,
    execution: "ready",
    reason: null,
    synths: { allowed: 10, mine: 1, inUse: 1, perUser: 5 },
  }),
  useStorage: () => null,
  useDocumentTitle: () => undefined,
  useBranding: () => ({ providerName: "Acme", supportURL: null }),
}));
rs.mock("@/core/connections/hooks", () => ({
  useConnections: () => ({
    isError: false,
    data: { services: [{ service_id: "sample-mail", name: "Sample Mail" }] },
  }),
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
import type {
  OwnWordsAnswer,
  OwnWordsState,
  SynthJob,
} from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";
import { synthStartEn } from "@/core/i18n/locales/synth-start-en";
import { synthStartZh } from "@/core/i18n/locales/synth-start-zh";

import { synthView } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const start = synthStartEn;
const own = start.own;
const FIRST = "/workspace/synths/new";
const SECOND = `${FIRST}?step=instructions`;
const WORDS = "I sort our seed lists, every spring.";
const both = (text: string) => ({ en: text, zh: text });
const maps: SynthJob = {
  id: "read-maps",
  digest: "b".repeat(64),
  icon: null,
  title: both("Read old maps"),
  text: both("Names what it finds"),
  name: both("Map reader"),
  instructions: both("Name every river."),
  needs: [],
  first: null,
};
const written: OwnWordsAnswer = {
  kind: "written",
  name: "Seed keeper",
  instructions: "Sort by year.\nAsk for a missing year.",
  needs: [
    { file: "A map", for: "message" },
    { service: "sample-mail" },
    { time: "every spring" },
  ],
};
const READY: OwnWordsState = { state: "ready", longest: 60 };

const list = (own_words: OwnWordsState, jobs = [maps]) =>
  rs.mocked(synths.listSynthJobs).mockResolvedValue({ jobs, own_words });
async function show(locale: "en-US" | "zh-CN" = "en-US") {
  let view!: ReturnType<typeof renderSynth>;
  await act(async () => {
    view = renderSynth(<CreateSynthPage />, locale);
  });
  await screen.findByRole("heading", { level: 1 });
  return view;
}
const field = (name: string) =>
  screen.getByRole<HTMLTextAreaElement>("textbox", { name });
const box = () => field(own.question);
const button = (name: string | RegExp) =>
  screen.getByRole<HTMLButtonElement>("button", { name });
// A result can return focus on the frame after its description appears.
const afterPaint = () =>
  new Promise<void>((resolve) =>
    requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
  );
const press = async (name: string | RegExp) => {
  await act(async () => {
    fireEvent.click(button(name));
  });
  await afterPaint();
};
const type = (target: HTMLElement, value: string) =>
  fireEvent.change(target, { target: { value } });
const say = async (words: string) => {
  type(box(), words);
  await press(own.goOn);
};
const asked = () =>
  rs.mocked(synths.writeInstructions).mock.calls.map(([body]) => body);
const answers = (...all: OwnWordsAnswer[]) =>
  all.forEach((one) =>
    rs.mocked(synths.writeInstructions).mockResolvedValueOnce(one),
  );
/** An answer that comes when it is told to, whatever has become of the request. */
function later() {
  let give!: (answer: OwnWordsAnswer | Error) => Promise<void>;
  rs.mocked(synths.writeInstructions).mockImplementationOnce(
    () =>
      new Promise((resolve, reject) => {
        give = (answer) =>
          act(async () =>
            answer instanceof Error ? reject(answer) : resolve(answer),
          );
      }),
  );
  return (answer: OwnWordsAnswer | Error) => give(answer);
}
const fails = (reason?: string, status = 503) =>
  rs
    .mocked(synths.writeInstructions)
    .mockRejectedValueOnce(
      new api.InstanceApiError(status, "private diagnostic", reason),
    );
/** What a screen reader says of the part that has the focus. */
const described = () =>
  (document.activeElement?.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");
const live = () =>
  [...document.querySelectorAll("[role=alert], [role=status], [aria-live]")]
    .map((part) => part.textContent)
    .join("");

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  state.visited.splice(0, Infinity, FIRST);
  Object.values(state.router).forEach((spy) => spy.mockClear());
  rs.mocked(synths.listSynthJobs).mockReset();
  list(READY);
  rs.mocked(synths.writeInstructions)
    .mockReset()
    .mockRejectedValue(new Error("not told what to answer"));
  rs.mocked(synths.createSynth).mockReset().mockResolvedValue(synthView());
  rs.mocked(api.createInstanceConversation)
    .mockReset()
    .mockResolvedValue({ thread_id: "thread" });
});
afterEach(cleanSynth);

for (const [locale, copy, description, name, label, submit] of [
  [
    "en-US",
    synthStartEn.own,
    "For example: turn my notes into a short summary",
    "For example: Notes helper",
    "Name",
    "Create synth",
  ],
  [
    "zh-CN",
    synthStartZh.own,
    "例如：把我的笔记整理成简短的摘要",
    "例如：笔记助手",
    "名称",
    "创建 Synth",
  ],
] as const) {
  for (const fromJob of [false, true]) {
    test(`${locale} examples stay out of the fields when starting from ${fromJob ? "a job" : "a description"}`, async () => {
      list(READY, fromJob ? [maps] : []);
      await show(locale);
      const words = field(copy.question);
      expect(words.placeholder).toBe(description);
      expect(words.value).toBe("");
      if (fromJob) {
        await press(/Read old maps/);
      } else {
        answers(written);
        type(words, WORDS);
        await press(copy.goOn);
        expect(asked()).toEqual([{ text: WORDS, asked: false }]);
      }
      const input = field(label);
      expect(input.value).toBe(fromJob ? "Map reader" : "Seed keeper");
      type(input, "");
      expect(input.placeholder).toBe(name);
      await press(submit);
      expect(synths.createSynth).not.toHaveBeenCalled();
      type(input, "Nova");
      await press(submit);
      expect(rs.mocked(synths.createSynth).mock.calls[0]![0]).toMatchObject({
        name: "Nova",
        brief: fromJob ? maps.instructions.en : written.instructions,
      });
    });
  }
}

test("own words become instructions, a name and needs, to read and to create", async () => {
  answers(written);
  await show();
  expect(box().placeholder).toBe(own.placeholder);
  expect(screen.getByText(own.help)).toBeDefined();
  expect(screen.getByRole("heading", { name: start.orJobs })).toBeDefined();
  await say(`  ${WORDS} `);
  expect(asked()).toEqual([{ text: WORDS, asked: false }]);
  expect(address()).toBe(SECOND);
  expect(document.activeElement?.textContent).toBe("New synth");
  expect(screen.getByText(start.sentence.quoted(WORDS))).toBeDefined();
  expect(screen.getByText(own.fromWords)).toBeDefined();
  expect(field(start.instructions).value).toBe(
    "Sort by year.\nAsk for a missing year.",
  );
  expect(field("Name").value).toBe("Seed keeper");
  expect(
    screen.getByText(/works best with: a map and Sample Mail\./),
  ).toBeDefined();
  await press(enUS.synths.create.submit);
  expect(rs.mocked(synths.createSynth).mock.calls[0]![0]).toEqual({
    creation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    name: "Seed keeper",
    sharing: "private",
    brief: "Sort by year.\nAsk for a missing year.",
    needs: written.needs,
  });
});

test("the sentence for colleagues stands in front of what was written", async () => {
  answers(written);
  await show();
  await say(WORDS);
  fireEvent.click(screen.getByRole("radio", { name: "Me and colleagues" }));
  expect(field(start.instructions).value).toBe(
    `${ADDED_SENTENCE["en-US"]}\n\nSort by year.\nAsk for a missing year.`,
  );
});

test("while it is written nothing can be changed, and Stop ends it for good", async () => {
  const give = later();
  await show();
  await say(WORDS);
  expect(box().disabled).toBe(true);
  expect(button(/Read old maps/).disabled).toBe(true);
  expect(button(start.byHand).disabled).toBe(true);
  // Not Stop: a second Enter must have nothing to press.
  expect(document.activeElement).toBe(screen.getByText(own.writing));
  expect(live()).not.toContain(own.writing);
  const signal = rs.mocked(synths.writeInstructions).mock.calls[0]![1]!;
  await press(own.stop);
  expect(signal.aborted).toBe(true);
  expect(box().disabled).toBe(false);
  expect(box().value).toBe(WORDS);
  expect(document.activeElement).toBe(box());
  await give(written);
  expect(address()).toBe(FIRST);
  expect(screen.queryByText(own.failed)).toBeNull();
  // Nothing of the late answer was kept either.
  answers(written);
  await press(own.goOn);
  expect(asked()).toHaveLength(2);
});

test("an answer after the page was left is thrown away", async () => {
  const give = later();
  const view = await show();
  await say(WORDS);
  const signal = rs.mocked(synths.writeInstructions).mock.calls[0]![1]!;
  view.unmount();
  expect(signal.aborted).toBe(true);
  await give(written);
  expect(state.router.push).not.toHaveBeenCalled();
});

test("unchanged words are sent once", async () => {
  answers(written);
  await show();
  await say(WORDS);
  type(field(start.instructions), "Sort by colour.");
  await press(start.change);
  expect(box().value).toBe(WORDS);
  await press(own.goOn);
  expect(field(start.instructions).value).toBe("Sort by colour.");
  await press(start.change);
  await press(start.byHand);
  await press(start.change);
  await press(own.goOn);
  await press(start.replace.replace);
  expect(field(start.instructions).value).toBe(
    "Sort by year.\nAsk for a missing year.",
  );
  expect(asked()).toHaveLength(1);
});

test("other words ask before they replace changed instructions", async () => {
  answers(written);
  await show();
  await say(WORDS);
  type(field(start.instructions), "Sort by colour.");
  await press(start.change);
  await say("I read maps.");
  const question = screen.getByRole("dialog");
  expect(within(question).getByText(start.replace.title)).toBeDefined();
  expect(asked()).toHaveLength(1);
  await press(start.replace.keep);
  expect(address()).toBe(SECOND);
  expect(field(start.instructions).value).toBe("Sort by colour.");
  expect(screen.getByText(start.sentence.quoted(WORDS))).toBeDefined();

  await press(start.change);
  answers({ ...written, name: "Map reader", instructions: "Read.\nAsk." });
  await press(own.goOn);
  await press(start.replace.replace);
  await waitFor(() => expect(address()).toBe(SECOND));
  expect(asked().at(-1)).toEqual({ text: "I read maps.", asked: false });
  expect(field(start.instructions).value).toBe("Read.\nAsk.");
  expect(field("Name").value).toBe("Map reader");
});

/** What can come of a writing that brings nothing. */
const inVain = {
  failure: async () => {
    fails("not-written");
    await press(start.replace.replace);
    await waitFor(() => expect(described()).toContain(own.failed));
  },
  question: async () => {
    answers({ kind: "question", text: "Old ones?" });
    await press(start.replace.replace);
    await waitFor(() => expect(described()).toContain("Old ones?"));
  },
  stop: async () => {
    later();
    await press(start.replace.replace);
    await waitFor(() => button(own.stop));
    await press(own.stop);
  },
};
/** On the first page after a yes to replacing changed instructions, and a writing that brought nothing. */
async function agreedInVain(ending: keyof typeof inVain) {
  answers(written);
  await show();
  await say(WORDS);
  type(field(start.instructions), "Sort by colour.");
  await press(start.change);
  await say("I read maps.");
  await inVain[ending]();
  expect(asked()).toHaveLength(2);
}

test("a yes to replacing them lasts for the same words, until they are written", async () => {
  await agreedInVain("failure");
  answers(
    { kind: "question", text: "Which maps do you mean?" },
    { ...written, instructions: "Read.\nAsk." },
  );
  await press(own.again);
  expect(described()).toContain("Which maps do you mean?");
  await press(own.goOn);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(address()).toBe(SECOND);
  expect(field(start.instructions).value).toBe("Read.\nAsk.");

  type(field(start.instructions), "Sort by colour.");
  await press(start.change);
  await say("Something else.");
  expect(screen.getByRole("dialog")).toBeDefined();
  expect(asked()).toHaveLength(4);
});

const change = () => press(start.change);
const again = () => press(new RegExp(`^(${own.goOn}|${own.again})$`));
const instead = async (words: string) => {
  type(box(), words);
  await again();
};
const asTheyAre = () => press(own.asTheyAre);
const byHand = () => press(start.byHand);
const edit = async (text: string) => type(field(start.instructions), text);
const job = () => press(/Read old maps/);
const keep = () => press(start.replace.keep);
const dismiss = () =>
  act(async () => {
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  });
const ways: [string, (() => Promise<unknown>)[], string?][] = [
  ["a job", [job]],
  ["other words", [() => instead("I read letters.")]],
  ["the same words after a kept job", [job, keep, change, again]],
  ["the same words after a dismissed job", [job, dismiss, again]],
  [
    "the same words after others were asked about",
    [() => instead("I read letters."), dismiss, () => instead("I read maps.")],
  ],
  ["the same words after a look at the old", [byHand, change, again]],
  [
    "the same words after the old were edited",
    [byHand, () => edit("Sort by size."), change, again],
    "Sort by size.",
  ],
  [
    "the same words after the old were edited and put back",
    [
      byHand,
      () => edit("Sort by size."),
      () => edit("Sort by colour."),
      change,
      again,
    ],
  ],
];
const plain: typeof ways = [
  ["the words as they are", [asTheyAre]],
  [
    "the same words after their plain use was asked about",
    [asTheyAre, keep, change, again],
  ],
];
test.each([
  ...[...ways, ...plain].map((way) => ["failure", ...way] as const),
  ...[...ways, ...plain].map((way) => ["question", ...way] as const),
  // After Stop the words can't be used as they are.
  ...ways.map((way) => ["stop", ...way] as const),
])(
  "after a %s, a yes does not count for %s",
  async (ending, _name, way, kept = "Sort by colour.") => {
    await agreedInVain(ending);
    for (const step of way) await step();
    expect(screen.getByRole("dialog")).toBeDefined();
    expect(asked()).toHaveLength(2);
    await keep();
    expect(address()).toBe(SECOND);
    expect(field(start.instructions).value).toBe(kept);
  },
);

test("a question back is asked beside the box, and only once in a row", async () => {
  answers({ kind: "question", text: "Which seeds do you mean?" }, written);
  await show();
  await say("Something about seeds");
  expect(address()).toBe(FIRST);
  expect(document.activeElement).toBe(box());
  expect(described()).toContain("Which seeds do you mean?");
  expect(live()).not.toContain("Which seeds do you mean?");
  expect(box().getAttribute("aria-invalid")).not.toBe("true");
  await say(WORDS);
  expect(asked()).toEqual([
    { text: "Something about seeds", asked: false },
    { text: WORDS, asked: true },
  ]);
  await press(start.change);
  answers({ kind: "question", text: "Sorted by what?" });
  await say("Something about seeds more");
  expect(asked().at(-1)).toEqual({
    text: "Something about seeds more",
    asked: false,
  });
});

test("a question that was asked counts, even with a job in between", async () => {
  answers({ kind: "question", text: "Which seeds do you mean?" }, written);
  await show();
  await say("Something about seeds");
  await press(/Read old maps/);
  await press(start.change);
  expect(box().value).toBe("Something about seeds");
  await press(own.goOn);
  expect(asked().at(-1)).toEqual({
    text: "Something about seeds",
    asked: true,
  });
});

test("words as they are need no request, no name and no needs", async () => {
  answers({ kind: "question", text: "Which seeds do you mean?" });
  await show();
  await say(WORDS);
  await press(own.asTheyAre);
  expect(address()).toBe(SECOND);
  expect(asked()).toHaveLength(1);
  expect(field(start.instructions).value).toBe(WORDS);
  expect(field("Name").value).toBe("");
  expect(screen.getByText(own.yourWords)).toBeDefined();
  type(field("Name"), "Nova");
  await press(enUS.synths.create.submit);
  expect(rs.mocked(synths.createSynth).mock.calls[0]![0]).toEqual({
    creation_id: expect.any(String),
    name: "Nova",
    sharing: "private",
    brief: WORDS,
  });
});

test("what it can't do is said, and more words may follow", async () => {
  answers({ kind: "cannot", text: "It can't water a garden." }, written);
  await show();
  await say("Water the garden");
  expect(document.activeElement).toBe(box());
  expect(described()).toContain("It can't water a garden.");
  expect(screen.queryByRole("button", { name: own.asTheyAre })).toBeNull();
  await say(WORDS);
  expect(asked().at(-1)).toEqual({ text: WORDS, asked: false });
});

test("a failure leaves the box filled, and one press asks again", async () => {
  fails("not-written");
  answers(written);
  await show();
  await say(WORDS);
  expect(box().value).toBe(WORDS);
  expect(button(own.asTheyAre)).toBeDefined();
  expect(document.activeElement).toBe(button(own.again));
  expect(described()).toContain(own.failed);
  expect(live()).not.toContain(own.failed);
  expect(document.body.textContent).not.toContain("private diagnostic");
  await press(own.again);
  expect(address()).toBe(SECOND);
});

test.each([
  ["a lost connection", undefined, 0, own.failed],
  ["an allowance used up", "no-answer", 503, own.unanswered],
  ["no model any more", "no-model", 409, enUS.chatModels.noModel],
  ["a right taken away", "not-allowed", 403, own.notAllowed(true)],
  ["synths switched off", undefined, 403, own.failed],
])("says why after %s", async (_name, reason, status, sentence) => {
  if (status) fails(reason, status);
  else
    rs.mocked(synths.writeInstructions).mockRejectedValueOnce(new Error("off"));
  await show();
  await say(WORDS);
  expect(described()).toContain(sentence);
  expect(button(own.asTheyAre)).toBeDefined();
});

test.each([
  ["switched off", "off", 404, own.off(true)],
  ["not allowed", "not-allowed", 403, own.notAllowed(true)],
])(
  "%s meanwhile, no try is offered that can't help",
  async (_name, reason, status, sentence) => {
    fails(reason, status);
    await show();
    await say(WORDS);
    expect(described()).toContain(sentence);
    expect(document.activeElement).toBe(button(own.asTheyAre));
    expect(screen.queryByRole("button", { name: own.again })).toBeNull();
    expect(screen.queryByRole("button", { name: own.goOn })).toBeNull();
    await press(start.byHand);
    expect(address()).toBe(SECOND);
  },
);

test("a limit that was lowered meanwhile is named, and shorter words go on", async () => {
  rs.mocked(synths.writeInstructions).mockRejectedValueOnce(
    api.InstanceApiError.fromResponse(400, {
      detail: "private diagnostic",
      reason: "too-long",
      longest: 20,
    }),
  );
  answers(written);
  await show();
  await say(WORDS);
  expect(document.activeElement).toBe(box());
  expect(described()).toContain(own.tooLong(20));
  expect(screen.queryByRole("button", { name: own.again })).toBeNull();
  await say("Sort seeds.");
  expect(address()).toBe(SECOND);
});

test("nothing, or too much, is said at the box", async () => {
  await show();
  await press(own.goOn);
  expect(document.activeElement).toBe(box());
  expect(described()).toContain(own.empty);
  expect(box().getAttribute("aria-invalid")).toBe("true");
  type(box(), "a");
  expect(screen.queryByText(own.empty)).toBeNull();
  await say("种".repeat(61));
  expect(document.activeElement).toBe(box());
  expect(described()).toContain(own.tooLong(60));
  expect(asked()).toEqual([]);
});

test("without jobs the box is there alone", async () => {
  list(READY, []);
  answers(written);
  await show();
  expect(box()).toBeDefined();
  expect(screen.queryByRole("heading", { level: 2 })).toBeNull();
  expect(button(start.byHand)).toBeDefined();
  await say(WORDS);
  expect(address()).toBe(SECOND);
  expect(button(start.change)).toBeDefined();
});

test.each([
  ["no-model", own.noModel],
  ["not-allowed", own.notAllowed],
] as const)("%s is said where the box would be", async (reason, sentence) => {
  list({ state: reason });
  await show();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByText(sentence(true))).toBeDefined();
  expect(screen.getByRole("heading", { name: start.jobs })).toBeDefined();
  await press(start.byHand);
  expect(screen.queryByText(sentence(true))).toBeNull();
  cleanSynth();
  state.visited.splice(0, Infinity, FIRST);
  list({ state: reason }, []);
  await show();
  expect(screen.getByText(sentence(false))).toBeDefined();
  expect(field(start.instructions)).toBeDefined();
});

test("switched off, nothing is said", async () => {
  list({ state: "off" });
  await show();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("heading", { name: start.jobs })).toBeDefined();
  expect(document.body.textContent).not.toContain("AI model");
});

test("typed words ask before the page is left", async () => {
  await show();
  type(box(), WORDS);
  fireEvent.click(screen.getByRole("link", { name: enUS.synths.list.title }));
  expect(
    within(screen.getByRole("dialog")).getByText(enUS.synths.create.leaveTitle),
  ).toBeDefined();
});

test("says it in Chinese", async () => {
  answers({ kind: "question", text: "是哪一种种子？" });
  await show("zh-CN");
  const zh = synthStartZh.own;
  type(field(zh.question), "整理种子");
  await press(zh.goOn);
  expect(described()).toContain("是哪一种种子？");
  expect(button(zh.asTheyAre)).toBeDefined();
});

test("the wait has one name even when its text wraps", async () => {
  later();
  await show();
  await say(WORDS);
  expect(document.activeElement).toBe(
    screen.getByRole("group", { name: own.writing }),
  );
});

test("the answer is described before focus returns from the wait", async () => {
  const give = later();
  await show();
  await say(WORDS);
  await give({ kind: "question", text: "Which plots?" });
  expect(screen.getByText("Which plots?")).toBeDefined();
  expect(document.activeElement).not.toBe(box());
  await waitFor(() => expect(document.activeElement).toBe(box()));
  expect(described()).toContain("Which plots?");
});

test("a person who moved to a different control keeps focus", async () => {
  const give = later();
  await show();
  await say(WORDS);
  await give({ kind: "question", text: "Which plots?" });
  const other = button(own.asTheyAre);
  other.focus();
  await afterPaint();
  expect(document.activeElement).toBe(other);
});

test("the wait takes focus after the retry button gives it up", async () => {
  fails("not-written");
  later();
  await show();
  await say(WORDS);
  const retry = button(own.again);
  expect(document.activeElement).toBe(retry);
  fireEvent.click(retry);
  const waiting = screen.getByText(own.writing);
  expect(document.activeElement).not.toBe(waiting);
  await afterPaint();
  expect(document.activeElement).toBe(waiting);
});

for (const response of ["question", "cannot", "failure"] as const) {
  test(`Back keeps focus when the response arrives (${response})`, async () => {
    const give = later();
    await show();
    await say(WORDS);
    const back = screen.getByRole("link", { name: enUS.synths.list.title });
    back.focus();
    expect(document.activeElement).toBe(back);
    await give(
      response === "failure"
        ? new Error("unavailable")
        : { kind: response, text: "Answer" },
    );
    await afterPaint();
    expect(document.activeElement).toBe(back);
  });
}

for (const retry of [false, true]) {
  test(`the wait takes focus before removing ${retry ? own.again : own.goOn}`, async () => {
    if (retry) fails("not-written");
    later();
    await show();
    if (retry) await say(WORDS);
    else type(box(), WORDS);
    const opener = button(retry ? own.again : own.goOn);
    opener.focus();
    fireEvent.click(opener);
    expect(opener.disabled).toBe(true);
    // Browsers can blur a disabled button on the next frame. Happy DOM
    // only moves focus if the button is enabled when blur() runs.
    opener.disabled = false;
    opener.blur();
    opener.disabled = true;
    expect(document.activeElement).toBe(document.body);
    const waiting = screen.getByText(own.writing);
    await afterPaint();
    expect(document.activeElement).toBe(waiting);
    expect(opener.isConnected).toBe(true);
    expect(opener.disabled).toBe(true);
    await act(afterPaint);
    expect(opener.isConnected).toBe(false);
    expect(document.activeElement).toBe(waiting);
  });
}
